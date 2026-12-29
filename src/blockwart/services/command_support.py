"""Shared authority, concurrency, idempotency, audit and command contracts."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from blockwart.domain.auth import (
    Permission,
    PrincipalContext,
)
from blockwart.domain.catalog_data import load_catalog_data, same_json_value
from blockwart.domain.decisions import (
    decision_reference_paths,
    iter_decision_references,
    project_authorized_decision_data,
)
from blockwart.domain.knowledge_links import knowledge_references
from blockwart.domain.projects import (
    iter_project_references,
    project_authorized_data,
    project_reference_paths,
)
from blockwart.domain.references import TypedReference
from blockwart.domain.relationships import (
    iter_typed_reference_strings,
    validate_relationship_metadata,
)
from blockwart.domain.runbooks import (
    authorized_runbook_data,
    iter_runbook_references,
    runbook_reference_paths,
)
from blockwart.domain.security import REDACTED_SECRET_VALUE, redact_secret_values
from blockwart.models import (
    CatalogObject,
    IdempotencyRecord,
    Principal,
)
from blockwart.schemas.catalog import (
    CatalogObjectIn,
    CatalogObjectOut,
)
from blockwart.services.access import (
    lock_grant_command_state,
)
from blockwart.services.audit import add_audit_event
from blockwart.services.identity import principal_context, record_security_event
from blockwart.services.ownership import InitialOwnerError, assign_initial_owner
from blockwart.services.policy import PolicySnapshot, policy_for_principal
from blockwart.services.read_access import ReadAccess

_ETAG_PATTERN = re.compile(r'^"rev-([1-9][0-9]*)"$')
_IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[\x21-\x7e]{16,128}$")
_WRITE_CHANNELS = frozenset({"ui", "api", "mcp"})
CREDENTIAL_REFERENCE_KIND = "credential_reference"
CREDENTIAL_REFERENCE_SERVICE_KIND = "service"
SERVICE_CREDENTIAL_REFERENCE_ACTION = "create_service_credential_reference"
CREDENTIAL_REFERENCE_LINK_ACTION = "credential_reference_link"

# Stable machine reasons exposed through REST and MCP.
CREATE_CREDENTIAL_REFERENCE_REQUIRED = "create_credential_reference_required"
CREDENTIAL_REFERENCE_REQUIRES_SERVICE = "credential_reference_requires_service"
CREDENTIAL_REFERENCE_KIND_REQUIRED = "credential_reference_kind_required"
ACCESS_METHOD_NOT_FOUND = "access_method_not_found"
CREDENTIAL_REFERENCE_ID_UNAVAILABLE = "credential_reference_id_unavailable"
SERVICE_RECORD_INVALID = "service_record_invalid"


class CommandError(RuntimeError):
    """Stable base error for authorized write commands.

    ``code`` is an optional stable machine reason. REST and MCP publish it as
    the error envelope ``code`` and the UI localizes it, so a caller can tell,
    for example, a healthy object's Owner-source requirement from the ownerless
    recovery path instead of retrying a generic denial.
    """

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class CommandNotFound(CommandError):
    """A resource is absent or intentionally concealed."""


class CommandAuthorizationDenied(CommandError):
    """The principal lacks the required object permission."""

    def __init__(
        self,
        *,
        object_id: str,
        permission: Permission,
        code: str | None = None,
        message: str = "object permission denied",
    ) -> None:
        super().__init__(message, code=code)
        self.object_id = object_id
        self.permission = permission


class CommandConflict(CommandError):
    """The requested mutation conflicts with current catalog state."""


class CommandPreconditionRequired(CommandError):
    """The write omitted its required optimistic concurrency precondition."""


class CommandPreconditionFailed(CommandError):
    """The supplied optimistic concurrency precondition is stale."""


class CommandValidationFailed(CommandError):
    """A projected field value was rejected by its canonical domain contract."""

    def __init__(self, message: str = "", *, details: list | None = None) -> None:
        super().__init__(message)
        self.details = details

    @classmethod
    def from_validation(cls, message: str, error: ValidationError):
        from blockwart.domain.validation_errors import (
            detail_from_validation_error,
            order_public_details,
        )

        details = order_public_details(
            detail_from_validation_error({**entry, "loc": ("body", *entry["loc"])})
            for entry in error.errors(include_input=False, include_url=False)
        )
        return cls(message, details=details)


class IdempotencyConflict(CommandConflict):
    """An idempotency key was reused with a different operation or payload."""


@dataclass(frozen=True, slots=True)
class WriteContext:
    principal: PrincipalContext
    policy: PolicySnapshot
    channel: str
    request_id: str | None = None

    @classmethod
    def from_read_access(
        cls,
        access: ReadAccess,
        *,
        channel: str,
        request_id: str | None = None,
    ) -> WriteContext:
        if channel not in _WRITE_CHANNELS:
            raise ValueError("unsupported write channel")
        return cls(
            principal=access.principal,
            policy=access.policy,
            channel=channel,
            request_id=request_id,
        )


@dataclass(frozen=True, slots=True)
class ObjectCommandResult:
    catalog_object: CatalogObjectOut
    etag: str
    changed: bool
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class ServiceCredentialReferenceResult:
    """The created reference, its only link, and the explicit new ownership."""

    credential_reference: CatalogObjectOut
    etag: str
    service_id: str
    service_revision: int
    service_etag: str
    access_method_index: int
    link_path: str
    owner_principal_id: str
    changed: bool
    replayed: bool = False


@dataclass(frozen=True, slots=True)
class DeleteCommandResult:
    object_id: str
    deleted_revision: int
    changed: bool = True


@dataclass(frozen=True, slots=True)
class RelationshipCommandResult:
    from_ref: str
    relation_type: str
    to_ref: str
    object_id: str
    revision: int
    etag: str
    changed: bool
    metadata: dict[str, object]


def revision_etag(revision: int) -> str:
    if revision < 1:
        raise ValueError("revision must be positive")
    return f'"rev-{revision}"'


def parse_if_match(value: str | None) -> int:
    if value is None:
        raise CommandPreconditionRequired("If-Match is required")
    match = _ETAG_PATTERN.fullmatch(value.strip())
    if match is None:
        raise CommandPreconditionFailed("If-Match must contain one current strong ETag")
    return int(match.group(1))


def _authorized_created_object(
    session: Session,
    context: WriteContext,
    object_id: str,
) -> CatalogObjectOut:
    from blockwart.services.catalog import get_object
    from blockwart.services.queries import project_catalog_objects

    obj = get_object(session, object_id)
    if obj is None:
        raise CommandNotFound("catalog object not found")
    ids = {object_id, *(node.id for node in obj.parent_path)}
    ids.update(ref.partition(":")[2] for ref in iter_typed_reference_strings(obj.data))
    policy = policy_for_principal(session, context.principal.id, object_ids=ids)
    current = replace(context, policy=policy)
    _require_permission(session, current, object_id=object_id, permission=Permission.READ)
    (result,) = project_catalog_objects([obj], ReadAccess(current.principal, policy))
    if not isinstance(result, CatalogObjectOut):
        raise CommandNotFound("catalog object not found")
    return result.model_copy(update={
        "capabilities": sorted(result.capabilities, key=lambda permission: permission.value),
    })


def _replay_created_object(
    session: Session,
    context: WriteContext,
    response: Mapping[str, object],
    *,
    field: str = "catalog_object",
) -> CatalogObjectOut:
    original = CatalogObjectOut.model_validate(response[field])
    current = _authorized_created_object(session, context, original.id)
    row = session.get(CatalogObject, original.id)
    instance_id = response.get("object_instance_id")
    # Newly recorded responses bind the immutable instance ID. Older responses
    # still bind their creation timestamp; neither may disclose a replacement.
    if row is None:
        raise CommandNotFound("catalog object not found")
    same_instance = (
        row.instance_id == instance_id if instance_id is not None
        else current.created_at == original.created_at
    )
    if not same_instance:
        raise CommandNotFound("catalog object not found")
    return current


def refresh_write_context(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    policy_object_ids: set[str] | None = None,
) -> WriteContext:
    """Serialize authorization with revocation, deactivation and placement.

    Take the same principal -> Owner grant -> placement -> command-grant locks
    as grant mutations, before any object/idempotency write. A reloaded policy
    is required even for successful replays. Locks remain held until commit.
    """
    principals = lock_grant_command_state(
        session,
        actor_principal_id=context.principal.id,
        object_id=object_id,
    )
    actor = principals.get(context.principal.id)
    if actor is None or not actor.active:
        if object_id == "<catalog-root>":
            raise CommandAuthorizationDenied(
                object_id=object_id, permission=Permission.CREATE_CHILD,
            )
        raise CommandNotFound("catalog object not found")
    return replace(
        context,
        principal=principal_context(
            actor, service_token_audience=context.principal.service_token_audience,
        ),
        policy=policy_for_principal(session, actor.id, object_ids=policy_object_ids),
    )


def record_command_denial(
    session: Session,
    context: WriteContext,
    error: CommandAuthorizationDenied,
) -> None:
    principal_id = (
        context.principal.id
        if session.get(Principal, context.principal.id) is not None
        else None
    )
    record_security_event(
        session,
        event_type="object_command_authorization",
        outcome="denied",
        channel=context.channel,
        principal_id=principal_id,
        request_id=context.request_id,
        details={
            "object_id": error.object_id,
            "permission": error.permission,
            "principal_id": context.principal.id,
            **({"reason": error.code} if error.code is not None else {}),
        },
    )


def authorize_object_command(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    permission: Permission,
) -> None:
    """Fail closed before a UI parses object-specific mutation fields."""
    _require_permission(
        session,
        context,
        object_id=object_id,
        permission=permission,
    )


def _require_permission(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    permission: Permission,
    expected_instance_id: str | None = None,
) -> CatalogObject:
    # Creation can bind a selected parent. Re-read even a cached row and keep it
    # stable through the relationship write, after the authorization locks.
    if expected_instance_id is not None:
        row = session.get(CatalogObject, object_id, populate_existing=True, with_for_update=True)
    else:
        row = session.get(CatalogObject, object_id)
    if row is None or not context.policy.can(Permission.DISCOVER, object_id):
        raise CommandNotFound("catalog object not found")
    if not context.policy.can(permission, object_id):
        raise CommandAuthorizationDenied(
            object_id=object_id,
            permission=permission,
        )
    if expected_instance_id is not None and row.instance_id != expected_instance_id:
        raise CommandPreconditionFailed("placement parent replaced")
    return row


def _assign_creator_owner(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
) -> None:
    """Give the authenticated creator the atomic first ``Owner/self`` grant.

    The shared ownership primitive re-reads the creator inside this
    transaction, so a creator deactivated after authentication aborts the
    whole create instead of committing an ownerless object.
    """
    try:
        assign_initial_owner(
            session,
            object_id=object_id,
            owner_principal_id=context.principal.id,
            created_by_principal_id=context.principal.id,
        )
    except InitialOwnerError as exc:
        raise CommandConflict(str(exc), code=exc.code) from exc


def _resolve_expected_revision(value: int | str | None) -> int:
    if isinstance(value, int):
        if value < 1:
            raise CommandPreconditionFailed("object revision must be positive")
        return value
    return parse_if_match(value)


def _claim_object_revision(
    session: Session,
    *,
    object_id: str,
    expected_revision: int,
) -> int:
    result = session.execute(
        update(CatalogObject)
        .where(
            CatalogObject.id == object_id,
            CatalogObject.revision == expected_revision,
        )
        .values(
            revision=CatalogObject.revision + 1,
            updated_at=_now(),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise CommandPreconditionFailed("object revision changed")
    return expected_revision + 1


def _bump_object_revision(session: Session, object_id: str) -> int:
    row = session.get(CatalogObject, object_id)
    session.execute(
        update(CatalogObject)
        .where(CatalogObject.id == object_id)
        .values(
            revision=CatalogObject.revision + 1,
            updated_at=_now(),
        )
        .execution_options(synchronize_session=False)
    )
    if row is not None:
        session.expire(row, attribute_names=["revision", "updated_at"])
    revision = session.scalar(
        select(CatalogObject.revision).where(CatalogObject.id == object_id)
    )
    if revision is None:
        raise CommandNotFound("catalog object not found")
    return int(revision)


def reserve_idempotency_record(
    session: Session,
    context: WriteContext,
    *,
    key: str,
    operation_context: str,
    request_payload: dict[str, object],
    ttl_seconds: int,
    now: datetime,
) -> tuple[IdempotencyRecord, dict[str, object] | None]:
    if not _IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise CommandConflict(
            "Idempotency-Key must contain 16 to 128 visible ASCII characters"
        )
    if ttl_seconds < 300 or ttl_seconds > 604800:
        raise ValueError("idempotency TTL is outside the supported range")
    key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()
    request_hash = hashlib.sha256(
        _canonical_json(request_payload).encode("utf-8")
    ).hexdigest()
    existing = session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.principal_id == context.principal.id,
            IdempotencyRecord.key_hash == key_hash,
        )
    )
    if existing is not None and existing.expires_at <= now:
        session.delete(existing)
        session.flush()
        existing = None
    if existing is None:
        inserted = session.execute(
            pg_insert(IdempotencyRecord)
            .values(
                principal_id=context.principal.id,
                key_hash=key_hash,
                operation_context=operation_context,
                request_hash=request_hash,
                created_at=now,
                expires_at=now + timedelta(seconds=ttl_seconds),
            )
            .on_conflict_do_nothing(
                index_elements=["principal_id", "key_hash"],
            )
        )
        existing = session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.principal_id == context.principal.id,
                IdempotencyRecord.key_hash == key_hash,
            )
        )
        if existing is None:
            raise CommandConflict("idempotency key is currently in use")
        if inserted.rowcount == 1:
            return existing, None
    assert existing is not None
    return existing, _stored_idempotency_response(existing, operation_context, request_hash)


def _stored_idempotency_response(existing, operation_context, request_hash):
    if (
        existing.operation_context != operation_context
        or existing.request_hash != request_hash
    ):
        raise IdempotencyConflict(
            "Idempotency-Key was already used for a different request"
        )
    if existing.response_json is None:
        raise CommandConflict("idempotent request is still being processed")
    try:
        response = json.loads(existing.response_json)
    except json.JSONDecodeError as exc:
        raise CommandConflict("stored idempotency response is invalid") from exc
    if not isinstance(response, dict):
        raise CommandConflict("stored idempotency response is invalid")
    return response


def lookup_idempotency_response(
    session: Session,
    context: WriteContext,
    *,
    key: str,
    operation_context: str,
    request_payload: dict[str, object],
    ttl_seconds: int,
    now: datetime,
) -> dict[str, object] | None:
    """Read-only preflight; never reserve a key before external acquisition."""
    if not _IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise CommandConflict(
            "Idempotency-Key must contain 16 to 128 visible ASCII characters"
        )
    if ttl_seconds < 300 or ttl_seconds > 604800:
        raise ValueError("idempotency TTL is outside the supported range")
    existing = session.scalar(select(IdempotencyRecord).where(
        IdempotencyRecord.principal_id == context.principal.id,
        IdempotencyRecord.key_hash == hashlib.sha256(key.encode("utf-8")).hexdigest(),
    ))
    if existing is None or existing.expires_at <= now:
        return None
    request_hash = hashlib.sha256(_canonical_json(request_payload).encode("utf-8")).hexdigest()
    return _stored_idempotency_response(existing, operation_context, request_hash)


def _write_command_audit(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    action: str,
    old_revision: int,
    new_revision: int,
    before: dict[str, object] | None,
    after: dict[str, object] | None,
    changes: list[dict[str, object]],
    extra: dict[str, object] | None = None,
) -> None:
    add_audit_event(
        session,
        object_id=object_id,
        action=action,
        actor=context.principal.id,
        details={
            "principal_id": context.principal.id,
            "principal_login": context.principal.login,
            "channel": context.channel,
            "request_id": context.request_id,
            "old_revision": old_revision,
            "new_revision": new_revision,
            "before": before,
            "after": after,
            "changes": changes,
            **dict(extra or {}),
        },
    )
    session.flush()


def _object_snapshot(
    row: CatalogObject,
    *,
    redaction_replacement: object = REDACTED_SECRET_VALUE,
) -> dict[str, object]:
    snapshot = _raw_object_snapshot(row)
    redacted = redact_secret_values(
        snapshot,
        replacement=redaction_replacement,
    )
    return redacted if isinstance(redacted, dict) else {}


def _raw_object_snapshot(row: CatalogObject) -> dict[str, object]:
    """Load one stored object snapshot without applying rendering policy."""
    record = load_catalog_data(row.id, row.data_json)
    data = record.data if record.record_state == "valid" else {"record_state": "corrupt"}
    return {
        "id": row.id,
        "kind": row.kind,
        "label": row.label,
        "status": row.status,
        "lifecycle": row.lifecycle,
        "health": row.health,
        "summary": row.summary,
        "data": data,
    }


def _structured_changes(
    before: dict[str, object],
    after: dict[str, object],
) -> list[dict[str, object]]:
    changes: list[dict[str, object]] = []
    for field in sorted(set(before) | set(after)):
        old_value = before.get(field)
        new_value = after.get(field)
        if same_json_value(old_value, new_value):
            continue
        if field == "data" and isinstance(old_value, dict) and isinstance(new_value, dict):
            changes.extend(_nested_changes(old_value, new_value))
            continue
        changes.append(_change(field, old_value, new_value))
    return changes


def _nested_changes(
    before: dict[str, object],
    after: dict[str, object],
    path: str = "",
) -> list[dict[str, object]]:
    changes: list[dict[str, object]] = []
    for key in sorted(set(before) | set(after)):
        field = f"{path}.{key}" if path else key
        old_value = before.get(key)
        new_value = after.get(key)
        if same_json_value(old_value, new_value):
            continue
        if isinstance(old_value, dict) and (
            isinstance(new_value, dict) or new_value is None
        ):
            changes.extend(
                _nested_changes(
                    old_value,
                    new_value if isinstance(new_value, dict) else {},
                    field,
                )
            )
        elif old_value is None and isinstance(new_value, dict):
            changes.extend(_nested_changes({}, new_value, field))
        else:
            changes.append(_change(field, old_value, new_value))
    return changes


def _change(
    field: str,
    before: object,
    after: object,
) -> dict[str, object]:
    scalar = (
        before is None or isinstance(before, str | int | float | bool)
    ) and (
        after is None or isinstance(after, str | int | float | bool)
    )
    return {
        "field": field,
        "before": before,
        "after": after,
        "old": "" if before is None else str(before) if scalar else "",
        "new": "" if after is None else str(after) if scalar else "",
        "value_change": scalar,
    }


def _canonical_json(value: object) -> str:
    return json.dumps(
        value,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _canonical_relationship_metadata(
    relation_type: str,
    metadata: Mapping[str, object] | None,
) -> dict[str, object]:
    """Validate and return canonical dict for relationship metadata.

    Accepts ``None``/``{}`` and returns an empty dict so the command layer never
    stores ``null`` metadata on a relationship row.
    """
    if metadata is None:
        return {}
    return validate_relationship_metadata(relation_type, metadata)


def _changed_typed_reference_strings(
    proposed: object,
    stored: object,
    *,
    revalidate_reference_content: bool = False,
    force: bool = False,
    root: bool = True,
) -> Iterable[str]:
    """Yield proposed references not preserved at their exact stored location."""
    if isinstance(proposed, Mapping):
        previous = stored if isinstance(stored, Mapping) else {}
        for key, value in proposed.items():
            yield from _changed_typed_reference_strings(
                value, previous.get(key), root=False,
                force=force or (root and key == "reference" and revalidate_reference_content),
            )
    elif isinstance(proposed, list | tuple):
        previous = stored if isinstance(stored, list | tuple) else ()
        for index, value in enumerate(proposed):
            yield from _changed_typed_reference_strings(
                value, previous[index] if index < len(previous) else None,
                root=False, force=force,
            )
    elif force or not isinstance(stored, str) or proposed != stored:
        yield from iter_typed_reference_strings(proposed)


_KNOWLEDGE_LINKS = {
    "decision": (decision_reference_paths, project_authorized_decision_data),
    "project": (project_reference_paths, project_authorized_data),
    "runbook": (runbook_reference_paths, authorized_runbook_data),
}


def visible_knowledge_data(kind: str, data: dict, policy: PolicySnapshot) -> dict:
    """Use the same link projection as the catalog read for forms and write results."""
    if kind not in _KNOWLEDGE_LINKS:
        return data
    _, project = _KNOWLEDGE_LINKS[kind]
    return project(data, can_discover=lambda target: policy.can(Permission.DISCOVER, target))


def _knowledge_links(kind: str, data: Mapping) -> list[tuple[str, str]]:
    """Count every declared typed link, including nested legacy values."""
    if kind not in _KNOWLEDGE_LINKS:
        return []
    return [
        (path, str(ref))
        for path in _KNOWLEDGE_LINKS[kind][0]()
        for ref in knowledge_references(data.get(path.removesuffix("[]")))
    ]


def visible_links_tag(kind: str, data: Mapping) -> str | None:
    """Bind removals to the reader's visible links, never to hidden data."""
    if kind not in _KNOWLEDGE_LINKS:
        return None
    document = json.dumps([kind, _knowledge_links(kind, data)], ensure_ascii=True)
    return hashlib.sha256(document.encode("ascii")).hexdigest()


def form_links_tag(kind: str, data: Mapping) -> str | None:
    """Only confirm links the structured editor can represent losslessly."""
    if kind not in _KNOWLEDGE_LINKS:
        return None
    for path in _KNOWLEDGE_LINKS[kind][0]():
        value = data.get(path.removesuffix("[]"))
        if value is None:
            continue
        if path.endswith("[]") and not isinstance(value, list):
            return None
        for item in value if path.endswith("[]") else [value]:
            if not isinstance(item, str) or item != item.strip() or len(item.splitlines()) != 1:
                return None
    return visible_links_tag(kind, data)


def _preserve_knowledge_links(
    session: Session,
    context: WriteContext,
    row: CatalogObject,
    stored: object,
    payload: CatalogObjectIn,
    if_links_match: str | None,
) -> tuple[CatalogObjectIn, tuple[str, ...]]:
    """Restore only server-owned omissions after authorizing the submitted document."""
    repairs: list[str] = []
    if row.kind not in _KNOWLEDGE_LINKS:
        return payload, tuple(repairs)
    message = f"{row.kind} reference target not found"
    if not isinstance(stored, dict):
        raise CommandNotFound(message)
    paths, _ = _KNOWLEDGE_LINKS[row.kind]
    visible = visible_knowledge_data(row.kind, stored, context.policy)
    restore = {}
    for path in paths():
        key = path.removesuffix("[]")
        if key not in stored:
            continue
        raw = stored[key]
        is_list = path.endswith("[]")
        # Legacy containers and individual list items can both be malformed.
        # Only allow correction if it cannot discard a concealed target.
        values = raw if is_list and isinstance(raw, list) else [raw]
        if (is_list and not isinstance(raw, list)) or any(
            not isinstance(value, str) for value in values
        ):
            for ref in knowledge_references(raw):
                if not context.policy.can(Permission.DISCOVER, ref.object_id):
                    raise CommandNotFound(message)
        if raw == visible.get(key):
            continue
        if not isinstance(raw, list if is_list else str):
            raise CommandNotFound(message)
        # Structured forms omit empty lists. A partially visible list must
        # round-trip exactly; never infer where an edit belongs among hidden links.
        submitted = payload.data.get(key, [] if is_list else None)
        if payload.kind != row.kind:
            raise CommandNotFound(message)
        # Reads omit invalid legacy strings as well as concealed links. A
        # confirmed API replacement may repair just that text, even when the submitted
        # list matches the projection. UI confirmations are automatic and do
        # not express an intent to drop data the form could not display.
        if not any(
            not context.policy.can(Permission.DISCOVER, ref.object_id)
            for ref in knowledge_references(raw)
        ):
            if key not in payload.data or context.channel == "ui":
                raise CommandNotFound(message)
            if not is_list and not isinstance(submitted, str):
                raise CommandNotFound(message)
            repairs.append(key)
            continue
        if submitted != visible.get(key):
            raise CommandNotFound(message)
        for value in raw if is_list else [raw]:
            try:
                ref = TypedReference.parse(value)
            except (TypeError, ValueError):
                raise CommandNotFound(message) from None
            if not context.policy.can(Permission.DISCOVER, ref.object_id):
                target = session.get(CatalogObject, ref.object_id)
                if target is None or target.kind != ref.kind:
                    raise CommandNotFound(message)
        restore[key] = deepcopy(raw)
    # Revision alone does not capture changes to target discoverability.
    # Older clients may still add links or round-trip all visible ones.
    current = visible_links_tag(row.kind, visible)
    if repairs and if_links_match != current:
        raise CommandPreconditionFailed(
            "reload the object and confirm visible links and removal of invalid text"
        )
    if if_links_match != current and (
        if_links_match is not None
        or Counter(_knowledge_links(row.kind, visible))
        - Counter(_knowledge_links(payload.kind, payload.data))
    ):
        raise CommandPreconditionFailed("reload the object and confirm visible links")
    if not restore:
        return payload, tuple(repairs)
    try:
        # Reinsert only the concealed data. Materializing omitted header
        # defaults here would turn a spelling fix into a provenance reset.
        restored = CatalogObjectIn.model_validate({
            **payload.model_dump(exclude_unset=True), "data": {**payload.data, **restore},
        })
    except ValidationError:
        raise CommandNotFound(message) from None
    if any(restored.data.get(key) != value for key, value in restore.items()):
        raise CommandNotFound(message)
    return restored, tuple(repairs)


def _require_knowledge_reference_access(
    session: Session,
    context: WriteContext,
    payload: CatalogObjectIn,
    *,
    all_typed_references: bool = False,
    preserved_data: object = None,
    revalidate_reference_content: bool = False,
) -> None:
    """Fail closed when a projected write names an unreadable typed target.

    Missing, kind-mismatched, and concealed targets intentionally share the
    same public command error. The projected object may name itself here so the
    canonical supersession graph validator can report the self-link rule.

    Existing create commands and declared knowledge fields retain their
    reviewed knowledge-reference contract. The full-object update planner opts
    into all other typed references. Only unchanged values at the exact same
    location are preserved without target reauthorization. Explicitly supplied
    blind content is never exempted based on hidden stored values. Thus neither
    a hidden equality guess nor relocation can borrow another field's exemption,
    while an unrelated edit can preserve inaccessible stored targets.
    """
    if payload.kind == "runbook":
        knowledge_references = iter_runbook_references(payload.data)
        message = "runbook reference target not found"
    elif payload.kind == "decision":
        knowledge_references = iter_decision_references(payload.data)
        message = "decision reference target not found"
    elif payload.kind == "project":
        knowledge_references = iter_project_references(payload.data)
        message = "project reference target not found"
    else:
        knowledge_references = ()
        message = "reference target not found"
    knowledge_reference_values = {
        reference.value for reference in knowledge_references
    }
    if all_typed_references:
        reference_values = knowledge_reference_values | set(_changed_typed_reference_strings(
            payload.data, preserved_data,
            revalidate_reference_content=revalidate_reference_content,
        ))
    else:
        reference_values = knowledge_reference_values
    references: set[TypedReference] = set()
    for reference_value in sorted(reference_values):
        try:
            references.add(TypedReference.parse(reference_value))
        except ValueError:
            # The canonical validator publishes the stable malformed
            # reference error after this authorization projection.
            continue
    for reference in sorted(
        references,
        key=lambda item: (item.kind, item.object_id),
    ):
        if reference.object_id == payload.id:
            continue
        target = session.get(CatalogObject, reference.object_id)
        if (
            target is None
            or target.kind != reference.kind
            or not context.policy.can(Permission.READ, reference.object_id)
        ):
            raise CommandNotFound(message)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)
