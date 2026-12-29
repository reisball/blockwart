"""Catalog object creation, preview, update, rename and deletion."""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from blockwart.domain.auth import (
    CatalogRole,
    GrantScope,
    Permission,
    Role,
    catalog_role_creates_root_kind,
    permissions_for_role,
)
from blockwart.domain.catalog_data import load_catalog_data, same_json_value
from blockwart.domain.placement import is_explicitly_unassigned
from blockwart.domain.provenance import dump_provenance, is_stale, load_provenance
from blockwart.domain.references import TypedReference
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    iter_typed_reference_strings,
)
from blockwart.domain.security import redact_secret_values
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.domain.update_preview import (
    PREVIEW_CONTRACT_VERSION,
    REDACTED_PREVIEW_VALUE,
    PreviewDiffEntry,
    PreviewValue,
    preview_diff,
    preview_digest,
    preview_value,
)
from blockwart.models import (
    CatalogObject,
    ObjectGrant,
    Principal,
)
from blockwart.schemas.catalog import (
    CatalogObjectIn,
    ObjectRenameCandidate,
)
from blockwart.services.access import (
    lock_grant_command_state,
)
from blockwart.services.catalog import (
    ObjectUpsertPlan,
    RevisionConflict,
    apply_object_upsert,
    create_relationship,
    delete_object,
    get_object,
    plan_object_upsert,
    upsert_object,
)
from blockwart.services.command_support import (
    CREDENTIAL_REFERENCE_KIND,
    CommandAuthorizationDenied,
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    CommandValidationFailed,
    DeleteCommandResult,
    ObjectCommandResult,
    WriteContext,
    _assign_creator_owner,
    _authorized_created_object,
    _bump_object_revision,
    _canonical_json,
    _canonical_relationship_metadata,
    _change,
    _claim_object_revision,
    _now,
    _object_snapshot,
    _preserve_knowledge_links,
    _raw_object_snapshot,
    _replay_created_object,
    _require_knowledge_reference_access,
    _require_permission,
    _resolve_expected_revision,
    _structured_changes,
    _write_command_audit,
    refresh_write_context,
    reserve_idempotency_record,
    revision_etag,
    visible_knowledge_data,
)
from blockwart.services.policy import policy_for_principal
from blockwart.services.record_integrity import read_catalog_record_data
from blockwart.services.reference_content import authorized_reference_data


@dataclass(frozen=True, slots=True)
class ObjectUpdatePlan:
    """The shared read-only decision behind both update and update preview."""

    row: CatalogObject
    payload: CatalogObjectIn
    expected_revision: int
    upsert: ObjectUpsertPlan
    context: WriteContext
    repaired_link_fields: tuple[str, ...] = ()
    blind_reference_replacement: bool = False

    @property
    def changed(self) -> bool:
        return not self.upsert.unchanged


@dataclass(frozen=True, slots=True)
class ObjectUpdatePreviewResult:
    object_id: str
    object_kind: str
    changed: bool
    base_revision: int
    base_etag: str
    expected_result_revision: int
    expected_result_etag: str
    diff: list[PreviewDiffEntry]
    diff_truncated: bool
    diff_digest: str
    contract_version: str
    preview_digest: str


def plan_object_update(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    payload: CatalogObjectIn,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
    if_links_match: str | None = None,
    allow_corrupt_repair: bool = False,
) -> ObjectUpdatePlan:
    """Resolve one full-object update completely, without mutating anything.

    This is the single shared gate for the real update and its read-only
    preview: object authorization and concealment, the current strong ETag
    precondition, the exact resource identity, knowledge-reference readability,
    and the canonical schema, normalization, reference, relationship,
    lifecycle, placement, monitoring, component, provenance, kind, and no-op
    rules of :func:`plan_object_upsert`. Nothing here writes, flushes, reserves
    an ID, advances a sequence, or touches idempotency state.
    """
    current_context = (
        WriteContext(
            principal=context.principal,
            policy=policy_for_principal(session, context.principal.id),
            channel=context.channel,
            request_id=context.request_id,
        )
        if refresh_policy
        else context
    )
    content_only = (
        not current_context.policy.can(Permission.WRITE, object_id)
        and current_context.policy.can(Permission.WRITE_REFERENCE_CONTENT, object_id)
    )
    row = _require_permission(
        session,
        current_context,
        object_id=object_id,
        permission=Permission.WRITE_REFERENCE_CONTENT if content_only else Permission.WRITE,
    )
    if content_only and row.kind != CREDENTIAL_REFERENCE_KIND:
        raise CommandAuthorizationDenied(object_id=object_id, permission=Permission.WRITE)
    resolved_revision = _resolve_expected_revision(expected_revision)
    if payload.id != object_id:
        raise CommandConflict("payload object id does not match the resource")
    if row.revision != resolved_revision:
        raise CommandPreconditionFailed("object revision changed")
    replaces_reference = "reference" in payload.data
    # Section forms must use the same integrity check as their read projection.
    # A full replacement still needs any decodable data for locator preservation.
    stored = (
        load_catalog_data(row.id, row.data_json)
        if allow_corrupt_repair
        else read_catalog_record_data(row)
    )
    if stored.record_state == "corrupt" and not allow_corrupt_repair:
        raise CommandConflict("unreadable data requires a full object replacement")
    if row.kind == CREDENTIAL_REFERENCE_KIND and stored.record_state == "corrupt":
        # Neither metadata preservation nor locator preservation is provable.
        if content_only:
            raise CommandAuthorizationDenied(object_id=object_id, permission=Permission.WRITE)
        if not current_context.policy.can(Permission.WRITE_REFERENCE_CONTENT, object_id):
            raise CommandAuthorizationDenied(
                object_id=object_id, permission=Permission.WRITE_REFERENCE_CONTENT,
            )
        if not replaces_reference:
            raise CommandConflict(
                "unreadable credential data requires explicit reference replacement",
            )
    # An unreadable root has no links to project. Only a confirmed, same-kind
    # full repair can use its empty read projection. Decodable data, even if
    # invalid against the schema, still goes through link preservation intact.
    stored_data = stored.data
    if stored.record_state == "corrupt" and (
        not allow_corrupt_repair or payload.kind != row.kind or if_links_match is None
    ):
        stored_data = None
    if CREDENTIAL_REFERENCE_KIND in {row.kind, payload.kind}:
        if row.kind != payload.kind:
            if not current_context.policy.can(Permission.WRITE_REFERENCE_CONTENT, object_id):
                raise CommandAuthorizationDenied(
                    object_id=object_id, permission=Permission.WRITE_REFERENCE_CONTENT,
                )
            if payload.kind != CREDENTIAL_REFERENCE_KIND and "reference" in payload.data:
                raise CommandConflict(
                    "reference content cannot be retained when changing to another kind",
                    code="reference_content_requires_reference_kind",
                )
        if payload.kind == CREDENTIAL_REFERENCE_KIND:
            payload = _reference_update_payload(row, payload, current_context, stored.data)
    _require_knowledge_reference_access(
        session,
        current_context,
        payload,
        all_typed_references=True,
        preserved_data=stored.data,
        revalidate_reference_content=(
            replaces_reference
            and CREDENTIAL_REFERENCE_KIND in {row.kind, payload.kind}
            and not current_context.policy.can(Permission.READ_REFERENCE_CONTENT, object_id)
        ),
    )
    payload, repaired_link_fields = _preserve_knowledge_links(
        session, current_context, row, stored_data, payload, if_links_match,
    )
    try:
        upsert_plan = plan_object_upsert(
            session,
            payload,
            expected_revision=resolved_revision,
            allow_corrupt_repair=allow_corrupt_repair,
            object_edit=not content_only,
        )
    except RevisionConflict as exc:
        raise CommandPreconditionFailed("object revision changed") from exc
    if content_only:
        before_metadata = _current_snapshot(row)
        after_metadata = _proposed_snapshot(upsert_plan)
        for snapshot in (before_metadata, after_metadata):
            if isinstance(snapshot.get("data"), dict):
                snapshot["data"].pop("reference", None)
        if _canonical_json(before_metadata) != _canonical_json(after_metadata):
            raise CommandAuthorizationDenied(object_id=object_id, permission=Permission.WRITE)
    blind_reference_replacement = (
        CREDENTIAL_REFERENCE_KIND in {row.kind, payload.kind}
        and (replaces_reference or row.kind != payload.kind)
        and not current_context.policy.can(Permission.READ_REFERENCE_CONTENT, object_id)
        and current_context.policy.can(Permission.WRITE_REFERENCE_CONTENT, object_id)
    )
    if blind_reference_replacement:
        # A blind replacement is always a write, even if its bytes match.
        # No-op answers/revisions would otherwise validate hidden locator guesses.
        upsert_plan = replace(upsert_plan, unchanged=False)
    return ObjectUpdatePlan(
        row=row,
        payload=upsert_plan.payload,
        expected_revision=resolved_revision,
        upsert=upsert_plan,
        context=current_context,
        repaired_link_fields=repaired_link_fields,
        blind_reference_replacement=blind_reference_replacement,
    )


def _reference_update_payload(
    row: CatalogObject,
    payload: CatalogObjectIn,
    context: WriteContext,
    stored_data: dict,
) -> CatalogObjectIn:
    """Keep omitted content and gate every explicit replacement independently.

    Metadata-only clients round-trip their projected document. Omission is
    preservation even for content writers; an explicit empty object clears the
    locator. Readers may echo unchanged content, but a caller unable to read it
    cannot use equality/no-op behavior as a locator-guessing oracle.
    """
    data = deepcopy(payload.data)
    if data.get("provider") != stored_data.get("provider") and "safe" in {
        data.get("provider"), stored_data.get("provider")
    } and not context.policy.can(Permission.WRITE_REFERENCE_CONTENT, row.id):
        raise CommandAuthorizationDenied(
            object_id=row.id, permission=Permission.WRITE_REFERENCE_CONTENT,
        )
    if data.get("provider") == "safe" and data.get("reference"):
        raise CommandConflict("Safe references cannot contain a backend locator")
    if "reference" in data:
        if not context.policy.can(Permission.WRITE_REFERENCE_CONTENT, row.id) and (
            not context.policy.can(Permission.READ_REFERENCE_CONTENT, row.id)
            or _canonical_json(data["reference"]) != _canonical_json(stored_data.get("reference"))
        ):
            raise CommandAuthorizationDenied(
                object_id=row.id, permission=Permission.WRITE_REFERENCE_CONTENT,
            )
    elif "reference" in stored_data:
        data["reference"] = deepcopy(stored_data["reference"])
    return payload.model_copy(update={"data": data})


def verify_documentation(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    expected_revision: str | None,
) -> None:
    """Confirm this revision's documentation without resubmitting its contents."""
    context = refresh_write_context(session, context, object_id=object_id)
    row = _require_permission(session, context, object_id=object_id, permission=Permission.WRITE)
    revision = _resolve_expected_revision(expected_revision)
    if row.revision != revision:
        raise CommandPreconditionFailed("object revision changed")
    if read_catalog_record_data(row).record_state != "valid":
        raise CommandConflict("invalid records cannot be verified")
    previous, _ = load_provenance(row.provenance_json)
    now = datetime.now(UTC)
    confirmed = previous.model_copy(update={
        "verified_at": format_rfc3339_utc(now),
        "stale_after": None if is_stale(previous, now=now) else previous.stale_after,
        "manual_override": True,
    })
    result = session.execute(
        update(CatalogObject)
        .where(CatalogObject.id == object_id, CatalogObject.revision == revision)
        .values(
            provenance_json=dump_provenance(confirmed),
            revision=CatalogObject.revision + 1,
            updated_at=now.replace(tzinfo=None),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise CommandPreconditionFailed("object revision changed")
    # Bind the confirmation to the reviewed revision, not a copy of the
    # document, a source path, or any access-controlled reference contents.
    fields = {"verified_at", "stale_after", "manual_override"}
    before = previous.model_dump(include=fields)
    after = confirmed.model_dump(include=fields)
    _write_command_audit(
        session,
        context,
        object_id=object_id,
        action="documentation_verified",
        old_revision=revision,
        new_revision=revision + 1,
        before=before,
        after=after,
        changes=_structured_changes(before, after),
        extra={"object_ref": f"{row.kind}:{object_id}", "verified_at": confirmed.verified_at},
    )
    session.expire(row)


def update_catalog_object(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    payload: CatalogObjectIn,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
    if_links_match: str | None = None,
    allow_corrupt_repair: bool = False,
) -> ObjectCommandResult:
    """Plan and apply one authorized full-object update in this transaction.

    The plan is always resolved again here, inside the write transaction, so a
    concurrent write between an earlier preview and this call fails the normal
    precondition. A preview grants no lock, reservation, or later-apply
    guarantee.
    """
    context = refresh_write_context(session, context, object_id=object_id)
    plan = plan_object_update(
        session,
        context,
        object_id=object_id,
        payload=payload,
        expected_revision=expected_revision,
        refresh_policy=refresh_policy,
        if_links_match=if_links_match,
        allow_corrupt_repair=allow_corrupt_repair,
    )
    return _apply_object_update(session, plan)


def _apply_object_update(session: Session, plan: ObjectUpdatePlan) -> ObjectCommandResult:
    row = plan.row
    object_id = row.id
    context = plan.context
    expected_revision = plan.expected_revision
    before = _object_snapshot(row)
    _project_snapshot_links(before, context)
    for field in plan.repaired_link_fields:
        before["data"][field] = "[invalid link text]"
    try:
        apply_object_upsert(session, plan.upsert, write_audit=False)
    except RevisionConflict as exc:
        raise CommandPreconditionFailed("object revision changed") from exc
    session.flush()
    session.expire(row)
    session.refresh(row)
    changed = plan.changed
    result = get_object(session, object_id)
    if result is None:
        raise CommandNotFound("catalog object not found")
    result = result.model_copy(
        update={
            "data": visible_knowledge_data(
                result.kind,
                authorized_reference_data(result.kind, object_id, result.data, context.policy),
                context.policy,
            ),
            "capabilities": sorted(
                context.policy.permissions_for(object_id),
                key=lambda permission: permission.value,
            )
        }
    )
    if changed:
        after = _object_snapshot(row)
        _project_snapshot_links(after, context)
        extra = {}
        if plan.blind_reference_replacement:
            extra["reference_content_replaced"] = True
        if plan.upsert.audit_details.get("repaired_corrupt_data"):
            extra["repaired_corrupt_data"] = True
            if row.kind == CREDENTIAL_REFERENCE_KIND:
                extra["reference_content_replaced"] = True
                after["data"].pop("reference", None)
        _write_command_audit(
            session,
            context,
            object_id=object_id,
            action="update",
            old_revision=expected_revision,
            new_revision=row.revision,
            before=before,
            after=after,
            changes=_structured_changes(before, after),
            extra=extra,
        )
    return ObjectCommandResult(
        catalog_object=result,
        etag=revision_etag(result.revision),
        changed=changed,
    )


def _project_snapshot_links(snapshot: dict[str, object], context: WriteContext) -> None:
    data = snapshot.get("data")
    if isinstance(data, dict):
        snapshot["data"] = visible_knowledge_data(str(snapshot["kind"]), data, context.policy)


def preview_catalog_object_update(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    payload: CatalogObjectIn,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
    if_links_match: str | None = None,
    allow_corrupt_repair: bool = False,
) -> ObjectUpdatePreviewResult:
    """Resolve the same update read-only and publish its safe bounded preview.

    The proposed record is never written, flushed, or rolled back: it is only
    projected. The diff compares canonical snapshots before rendering, then
    publishes only their shared redacted projections. Stored protected values
    remain collapsed in digest material, while distinct caller-supplied safe
    proposals remain semantically distinct without exposing either raw object
    document in the response.
    """
    plan = plan_object_update(
        session,
        context,
        object_id=object_id,
        payload=payload,
        expected_revision=expected_revision,
        refresh_policy=refresh_policy,
        if_links_match=if_links_match,
        allow_corrupt_repair=allow_corrupt_repair,
    )
    return _preview_object_update(plan, payload)


def _preview_object_update(
    plan: ObjectUpdatePlan, payload: CatalogObjectIn,
) -> ObjectUpdatePreviewResult:
    object_id = plan.row.id
    before = _current_snapshot(plan.row)
    after = _proposed_snapshot(plan.upsert)
    _project_snapshot_links(before, plan.context)
    _project_snapshot_links(after, plan.context)
    rendered_before = _render_preview_snapshot(before, context=plan.context)
    rendered_after = _render_preview_snapshot(after, context=plan.context)
    digest_after = _render_preview_snapshot(after)
    # A confirmed repair may leave the visible projection identical. Mark
    # only the repaired fields, never the number, content or position of omissions.
    for field in plan.repaired_link_fields:
        before["data"][field] = REDACTED_PREVIEW_VALUE
        rendered_before["data"][field] = REDACTED_PREVIEW_VALUE
    if plan.payload.kind == CREDENTIAL_REFERENCE_KIND and not plan.context.policy.can(
        Permission.READ_REFERENCE_CONTENT, object_id,
    ):
        # The digest must collapse protected proposals as well as stored values.
        # Otherwise it would become an equality oracle over hidden locators.
        digest_after = rendered_after
    if (
        CREDENTIAL_REFERENCE_KIND in {plan.row.kind, plan.payload.kind}
        and not plan.context.policy.can(Permission.READ_REFERENCE_CONTENT, object_id)
    ):
        # Compare fixed opaque branch markers, not hidden originals. Explicit
        # blind replacements always publish the same redacted change; omission
        # preserves content and contributes no change. Neither equality nor
        # stored branch presence/shape may affect the safe preview contract.
        blind_replacement = "reference" in payload.data or plan.row.kind != plan.payload.kind
        for snapshot in (before, after, rendered_before, rendered_after, digest_after):
            if not isinstance(snapshot.get("data"), dict):
                # A malformed historical scalar has no classifiable fields.
                snapshot["data"] = {}
            snapshot["data"].pop("reference", None)
        if blind_replacement:
            before["data"]["reference"] = REDACTED_PREVIEW_VALUE
            after["data"]["reference"] = None
            for snapshot in (rendered_before, rendered_after, digest_after):
                snapshot["data"]["reference"] = REDACTED_PREVIEW_VALUE
    diff, diff_truncated, diff_digest = preview_diff(
        before,
        after,
        rendered_before=rendered_before,
        rendered_after=rendered_after,
        digest_before=rendered_before,
        digest_after=digest_after,
    )
    base_revision = plan.expected_revision
    result_revision = base_revision + 1 if plan.changed else base_revision
    body: dict[str, object] = {
        "base_etag": revision_etag(base_revision),
        "base_revision": base_revision,
        "changed": plan.changed,
        "preview_contract_version": PREVIEW_CONTRACT_VERSION,
        "diff": [entry.as_json() for entry in diff],
        "diff_digest": diff_digest,
        "diff_truncated": diff_truncated,
        "expected_result_etag": revision_etag(result_revision),
        "expected_result_revision": result_revision,
        "object_id": object_id,
        "object_kind": plan.payload.kind,
    }
    return ObjectUpdatePreviewResult(
        object_id=object_id,
        object_kind=plan.payload.kind,
        changed=plan.changed,
        base_revision=base_revision,
        base_etag=revision_etag(base_revision),
        expected_result_revision=result_revision,
        expected_result_etag=revision_etag(result_revision),
        diff=diff,
        diff_truncated=diff_truncated,
        diff_digest=diff_digest,
        contract_version=PREVIEW_CONTRACT_VERSION,
        preview_digest=preview_digest(body),
    )


@dataclass(frozen=True, slots=True)
class ServiceVersionResult:
    object_id: str
    revision: int
    etag: str
    can_write: bool
    running_version: PreviewValue
    changed: bool | None = None


def _service_information(data: dict) -> dict:
    information = data.get("service_information", {})
    if not isinstance(information, dict):
        raise CommandConflict("stored service information is not an object")
    return information


def _service_version_result(
    row: CatalogObject, context: WriteContext, *, changed: bool | None = None,
) -> ServiceVersionResult:
    if row.kind != "service":
        raise CommandConflict("running version requires a service")
    record = read_catalog_record_data(row)
    if record.record_state != "valid":
        raise CommandConflict("unreadable data requires a full object replacement")
    information = _service_information(record.data)
    version = preview_value()
    if "running_version" in information:
        rendered = _render_preview_snapshot(
            {"running_version": information["running_version"]}, context=context,
        )
        version = preview_value(rendered["running_version"])
    return ServiceVersionResult(
        object_id=row.id,
        revision=row.revision,
        etag=revision_etag(row.revision),
        can_write=context.policy.can(Permission.WRITE, row.id),
        running_version=version,
        changed=changed,
    )


def read_service_version(
    session: Session, context: WriteContext, *, object_id: str,
) -> ServiceVersionResult:
    row = _require_permission(session, context, object_id=object_id, permission=Permission.READ)
    return _service_version_result(row, context)


def _plan_service_version(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    running_version: str | None,
    expected_revision: str | None,
) -> ObjectUpdatePlan:
    # Gate the stored document before inspecting its kind or reconstructing it.
    row = _require_permission(session, context, object_id=object_id, permission=Permission.WRITE)
    revision = _resolve_expected_revision(expected_revision)
    if row.revision != revision:
        raise CommandPreconditionFailed("object revision changed")
    if row.kind != "service":
        raise CommandConflict("running version requires a service")

    # Use the stored manual health and unprojected data, not a read projection
    # (which may substitute observed health or omit unreadable references).
    candidate = _current_snapshot(row)
    data = candidate["data"]
    information = _service_information(data)
    previous = information.get("running_version")
    if isinstance(previous, dict | list) or any(iter_typed_reference_strings(previous)):
        raise CommandConflict("stored version requires a full object replacement")
    if any(iter_typed_reference_strings(running_version)):
        raise CommandValidationFailed("a running version cannot be a catalog reference")
    if running_version is None:
        version_changed = "running_version" in information
        information.pop("running_version", None)
    else:
        version_changed = previous != running_version
        information["running_version"] = running_version
        data["service_information"] = information

    try:
        payload = CatalogObjectIn.model_validate(deepcopy(candidate))
    except ValidationError as exc:
        raise CommandValidationFailed.from_validation(
            "invalid service version update", exc,
        ) from exc
    plan = plan_object_update(
        session, context, object_id=object_id, payload=payload, expected_revision=revision,
    )
    # A legacy document may normalize unrelated fields (e.g. endpoint
    # aliases). Such a migration needs an explicit full replacement.
    proposed = _proposed_snapshot(plan.upsert)
    # Migration 0006 omitted optional provenance fields. Fill only missing
    # defaults; keep every stored field so unrelated changes still conflict.
    candidate["provenance"] = {**payload.provenance.model_dump(), **candidate["provenance"]}
    for field in ("manual_override", "verified_at"):
        candidate["provenance"][field] = proposed["provenance"][field]
    if not same_json_value(candidate, proposed):
        raise CommandConflict("normalization requires a full object replacement")
    if not version_changed and plan.changed:
        # The full planner compares serialized headers. Don't expand a sparse
        # header on a no-op, even in the preview. Apply still checks the ETag.
        upsert = replace(plan.upsert, provenance_json=row.provenance_json, unchanged=True)
        return replace(plan, upsert=upsert)
    return plan


def preview_service_version(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    running_version: str | None,
    expected_revision: str | None,
) -> ObjectUpdatePreviewResult:
    context = replace(context, policy=policy_for_principal(session, context.principal.id))
    plan = _plan_service_version(
        session, context, object_id=object_id, running_version=running_version,
        expected_revision=expected_revision,
    )
    return _preview_object_update(plan, plan.payload)


def update_service_version(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    running_version: str | None,
    expected_revision: str | None,
) -> ServiceVersionResult:
    context = refresh_write_context(session, context, object_id=object_id)
    plan = _plan_service_version(
        session, context, object_id=object_id, running_version=running_version,
        expected_revision=expected_revision,
    )
    result = _apply_object_update(session, plan)
    return _service_version_result(plan.row, context, changed=result.changed)


@dataclass(frozen=True, slots=True)
class ObjectRenamePlan:
    """The shared read-only decision behind both rename preview and apply.

    Planning resolves object authorization under the dedicated `rename`
    capability, the current strong ETag precondition, and the kind-specific
    validation of the proposed label. It never mutates, flushes, or reserves
    anything, and it never consults or produces any field other than `label`.
    """

    row: CatalogObject
    object_id: str
    object_kind: str
    expected_revision: int
    current_label: str
    new_label: str
    context: WriteContext

    @property
    def changed(self) -> bool:
        return self.current_label != self.new_label


@dataclass(frozen=True, slots=True)
class ObjectRenamePreviewResult:
    object_id: str
    object_kind: str
    changed: bool
    base_revision: int
    base_etag: str
    expected_result_revision: int
    expected_result_etag: str
    diff: list[PreviewDiffEntry]
    diff_truncated: bool
    diff_digest: str
    contract_version: str
    preview_digest: str


@dataclass(frozen=True, slots=True)
class ObjectRenameResult:
    object_id: str
    object_kind: str
    old_label: str
    new_label: str
    revision: int
    etag: str
    changed: bool


def plan_object_rename(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    new_label: str,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
) -> ObjectRenamePlan:
    """Resolve one narrow object rename completely, without mutating anything.

    This is the single shared gate for the real rename and its read-only
    preview: object concealment, the dedicated `rename` capability on that
    exact object, the current strong ETag precondition, and the kind-specific
    label validation of :class:`ObjectRenameCandidate`. General `write` is
    deliberately not accepted as a substitute, and no other object field is
    read, projected, or proposed.
    """
    current_context = (
        WriteContext(
            principal=context.principal,
            policy=policy_for_principal(session, context.principal.id),
            channel=context.channel,
            request_id=context.request_id,
        )
        if refresh_policy
        else context
    )
    row = _require_permission(
        session,
        current_context,
        object_id=object_id,
        permission=Permission.RENAME,
    )
    resolved_revision = _resolve_expected_revision(expected_revision)
    if row.revision != resolved_revision:
        raise CommandPreconditionFailed("object revision changed")
    return ObjectRenamePlan(
        row=row,
        object_id=object_id,
        object_kind=row.kind,
        expected_revision=resolved_revision,
        current_label=row.label,
        new_label=_validated_rename_label(row, new_label),
        context=current_context,
    )


def preview_object_rename(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    new_label: str,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
) -> ObjectRenamePreviewResult:
    """Resolve the same rename read-only and publish its exact diff.

    The proposed record is the stored record with `label` replaced and nothing
    else, so the published diff is both the exact rename diff and the evidence
    that no other path changes. It shares the bounded, redacted, versioned
    preview contract of the full-object update preview, and it grants no lock,
    reservation, or later-apply guarantee.
    """
    plan = plan_object_rename(
        session,
        context,
        object_id=object_id,
        new_label=new_label,
        expected_revision=expected_revision,
        refresh_policy=refresh_policy,
    )
    before = _current_snapshot(plan.row)
    after = {**before, "label": plan.new_label}
    rendered_before = _render_preview_snapshot(before, context=plan.context)
    rendered_after = _render_preview_snapshot(after, context=plan.context)
    diff, diff_truncated, diff_digest = preview_diff(
        before,
        after,
        rendered_before=rendered_before,
        rendered_after=rendered_after,
        digest_before=rendered_before,
        digest_after=_render_preview_snapshot(after),
    )
    base_revision = plan.expected_revision
    result_revision = base_revision + 1 if plan.changed else base_revision
    body: dict[str, object] = {
        "base_etag": revision_etag(base_revision),
        "base_revision": base_revision,
        "changed": plan.changed,
        "preview_contract_version": PREVIEW_CONTRACT_VERSION,
        "diff": [entry.as_json() for entry in diff],
        "diff_digest": diff_digest,
        "diff_truncated": diff_truncated,
        "expected_result_etag": revision_etag(result_revision),
        "expected_result_revision": result_revision,
        "object_id": object_id,
        "object_kind": plan.object_kind,
    }
    return ObjectRenamePreviewResult(
        object_id=object_id,
        object_kind=plan.object_kind,
        changed=plan.changed,
        base_revision=base_revision,
        base_etag=revision_etag(base_revision),
        expected_result_revision=result_revision,
        expected_result_etag=revision_etag(result_revision),
        diff=diff,
        diff_truncated=diff_truncated,
        diff_digest=diff_digest,
        contract_version=PREVIEW_CONTRACT_VERSION,
        preview_digest=preview_digest(body),
    )


def rename_catalog_object(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    new_label: str,
    expected_revision: int | str | None,
    refresh_policy: bool = False,
) -> ObjectRenameResult:
    """Plan and apply one authorized narrow rename in this transaction.

    The plan is resolved again here, inside the write transaction, so a
    concurrent write between an earlier preview and this call fails the normal
    precondition. The applied statement names `label` and the optimistic
    concurrency columns only, so identity, kind, references, relationships,
    placement, status, lifecycle, health, summary, kind-specific data,
    provenance, and grants cannot change even in principle.

    A no-op rename is deterministic: it confirms the claimed revision under the
    same lock the shared upsert uses, then reports the unchanged revision
    without advancing it and without writing an audit event.
    """
    context = refresh_write_context(session, context, object_id=object_id)
    plan = plan_object_rename(
        session,
        context,
        object_id=object_id,
        new_label=new_label,
        expected_revision=expected_revision,
        refresh_policy=refresh_policy,
    )
    context = plan.context
    if not plan.changed:
        current_id = session.scalar(
            select(CatalogObject.id)
            .where(
                CatalogObject.id == object_id,
                CatalogObject.revision == plan.expected_revision,
            )
            .with_for_update()
        )
        if current_id is None:
            raise CommandPreconditionFailed("object revision changed")
        return ObjectRenameResult(
            object_id=object_id,
            object_kind=plan.object_kind,
            old_label=plan.current_label,
            new_label=plan.new_label,
            revision=plan.expected_revision,
            etag=revision_etag(plan.expected_revision),
            changed=False,
        )
    before = _object_snapshot(plan.row)
    result = session.execute(
        update(CatalogObject)
        .where(
            CatalogObject.id == object_id,
            CatalogObject.revision == plan.expected_revision,
        )
        .values(
            label=plan.new_label,
            revision=CatalogObject.revision + 1,
            updated_at=_now(),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise CommandPreconditionFailed("object revision changed")
    new_revision = plan.expected_revision + 1
    session.expire(plan.row)
    _write_command_audit(
        session,
        context,
        object_id=object_id,
        action="object_renamed",
        old_revision=plan.expected_revision,
        new_revision=new_revision,
        before=before,
        after={**before, "label": plan.new_label},
        changes=[_change("label", plan.current_label, plan.new_label)],
        extra={
            "object_ref": f"{plan.object_kind}:{object_id}",
            "object_kind": plan.object_kind,
            "old_label": plan.current_label,
            "new_label": plan.new_label,
        },
    )
    return ObjectRenameResult(
        object_id=object_id,
        object_kind=plan.object_kind,
        old_label=plan.current_label,
        new_label=plan.new_label,
        revision=new_revision,
        etag=revision_etag(new_revision),
        changed=True,
    )


def _validated_rename_label(row: CatalogObject, new_label: str) -> str:
    """Validate one proposed label under the stored record's own kind contract.

    The candidate carries the stored document verbatim, so the proposal differs
    from the record in the label alone. A record whose stored state already
    fails its own kind contract — a corrupt data document, for instance — is
    reported as a conflict rather than as a rejected label, because its rename
    is blocked by the record and not by the caller's input.
    """
    raw_data = _raw_object_snapshot(row)["data"]
    data = raw_data if isinstance(raw_data, dict) else {}
    try:
        return _rename_candidate(row, data, new_label).label
    except ValidationError as exc:
        try:
            _rename_candidate(row, data, row.label)
        except ValidationError as stored:
            raise CommandConflict("stored object cannot be renamed") from stored
        raise CommandValidationFailed("proposed label is not valid") from exc


def _rename_candidate(
    row: CatalogObject,
    data: dict[str, object],
    label: str,
) -> ObjectRenameCandidate:
    return ObjectRenameCandidate(
        id=row.id,
        kind=row.kind,
        label=label,
        status=row.status,
        lifecycle=row.lifecycle,
        health=row.health,
        summary=row.summary,
        data=data,
    )


def _current_snapshot(
    row: CatalogObject,
) -> dict[str, object]:
    """Build the canonical stored snapshot before lossy preview rendering.

    Provenance is part of the canonical no-op calculation, so the preview must
    diff it too. Including it here keeps a provenance-only proposal from
    reporting `changed` with an empty diff, without widening the existing
    object-audit snapshot contract.
    """
    snapshot = _raw_object_snapshot(row)
    snapshot["provenance"] = _json_document(row.provenance_json)
    return snapshot


def _proposed_snapshot(
    plan: ObjectUpsertPlan,
) -> dict[str, object]:
    """Build the normalized proposal before lossy preview rendering."""
    payload = plan.payload
    target_state = plan.target_state
    snapshot = {
        "id": payload.id,
        "kind": payload.kind,
        "label": payload.label,
        "status": plan.target_status,
        "lifecycle": target_state.lifecycle if target_state is not None else None,
        "health": target_state.health if target_state is not None else None,
        "summary": payload.summary,
        "data": json.loads(plan.data_json),
        "provenance": json.loads(plan.provenance_json),
    }
    return snapshot


def _render_preview_snapshot(
    snapshot: Mapping[str, object],
    *,
    context: WriteContext | None = None,
) -> dict[str, object]:
    """Return one safe rendering or digest projection of a canonical snapshot.

    Secret-shaped values always collapse. A response rendering also collapses
    typed identities the caller cannot read. The caller-supplied proposed
    digest projection omits only that second lossy step, allowing distinct
    proposals to remain distinct without placing their values in the response.
    """
    redacted = redact_secret_values(
        snapshot,
        replacement=REDACTED_PREVIEW_VALUE,
    )
    safe = redacted if isinstance(redacted, dict) else {}
    if context is None:
        return safe
    if snapshot.get("kind") == CREDENTIAL_REFERENCE_KIND and not context.policy.can(
        Permission.READ_REFERENCE_CONTENT, str(snapshot.get("id", "")),
    ):
        data = safe.get("data")
        if isinstance(data, dict) and "reference" in data:
            data["reference"] = REDACTED_PREVIEW_VALUE
    concealed = _redact_concealed_references(safe, context)
    return concealed if isinstance(concealed, dict) else {}


def _redact_concealed_references(
    value: object,
    context: WriteContext,
) -> object:
    """Remove typed identities the principal cannot read from preview material."""
    if isinstance(value, Mapping):
        return {
            str(key): _redact_concealed_references(item, context)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact_concealed_references(item, context) for item in value]
    if not isinstance(value, str):
        return value
    try:
        reference = TypedReference.parse(value)
    except ValueError:
        return value
    if context.policy.can(Permission.READ, reference.object_id):
        return value
    return REDACTED_PREVIEW_VALUE


def _json_document(raw_json: str | None) -> object:
    """Load one stored JSON document safely, never echoing the broken value."""
    try:
        document = json.loads(raw_json or "")
    except (TypeError, json.JSONDecodeError):
        return {"record_state": "corrupt"}
    return document


def create_child_object(
    session: Session,
    context: WriteContext,
    *,
    parent_id: str,
    expected_parent_instance_id: str | None = None,
    payload: CatalogObjectIn,
    idempotency_key: str,
    idempotency_ttl_seconds: int,
    now: datetime | None = None,
) -> ObjectCommandResult:
    context = refresh_write_context(session, context, object_id=parent_id)
    timestamp = now or _now()
    parent = _require_permission(
        session,
        context,
        object_id=parent_id,
        permission=Permission.CREATE_CHILD,
        expected_instance_id=expected_parent_instance_id,
    )
    request_payload = {
        "parent_id": parent_id,
        "payload": payload.model_dump(mode="json"),
    }
    if expected_parent_instance_id is not None:
        request_payload["parent_instance_id"] = expected_parent_instance_id
    record, replay = reserve_idempotency_record(
        session,
        context,
        key=idempotency_key,
        operation_context=f"create_child:{parent_id}",
        request_payload=request_payload,
        ttl_seconds=idempotency_ttl_seconds,
        now=timestamp,
    )
    if replay is not None:
        current = _replay_created_object(session, context, replay)
        return ObjectCommandResult(
            catalog_object=current,
            etag=revision_etag(current.revision),
            changed=bool(replay["changed"]),
            replayed=True,
        )
    if session.get(CatalogObject, payload.id) is not None:
        raise CommandConflict("catalog object id already exists")

    _require_knowledge_reference_access(session, context, payload)

    # The parent is part of this creation. Store the assigned child on INSERT,
    # not as an unassigned object followed by a trigger-visible second revision.
    if is_explicitly_unassigned(payload.data):
        data = dict(payload.data)
        del data["placement"]
        payload = payload.model_copy(update={"data": data})
    created = upsert_object(session, payload, write_audit=False)
    child_ref = f"{created.kind}:{created.id}"
    parent_ref = f"{parent.kind}:{parent.id}"
    create_relationship(
        session,
        from_ref=parent_ref,
        relation_type="hosts",
        to_ref=child_ref,
        write_audit=False,
        touch_revisions=False,
    )
    _assign_creator_owner(session, context, object_id=created.id)
    parent_revision = _bump_object_revision(session, parent.id)
    session.flush()
    result = _authorized_created_object(session, context, created.id)
    child_row = session.get(CatalogObject, created.id)
    if result is None or child_row is None:
        raise CommandConflict("created object could not be loaded")
    result = result.model_copy(
        update={
            "capabilities": sorted(
                permissions_for_role(Role.OWNER),
                key=lambda permission: permission.value,
            )
        }
    )
    _write_command_audit(
        session,
        context,
        object_id=created.id,
        action="create",
        old_revision=0,
        new_revision=child_row.revision,
        before=None,
        after=_object_snapshot(child_row),
        changes=[],
        extra={
            "object_ref": child_ref,
            "parent_ref": parent_ref,
            "creator_owner_grant": {
                "principal_id": context.principal.id,
                "role": Role.OWNER,
                "scope": GrantScope.SELF,
            },
            "affected_revisions": {
                parent.id: parent_revision,
            },
        },
    )
    response = {
        "object_instance_id": child_row.instance_id,
        "catalog_object": result.model_dump(mode="json"),
        "etag": revision_etag(result.revision),
        "changed": True,
    }
    record.resource_id = result.id
    record.response_json = _canonical_json(response)
    session.flush()
    return ObjectCommandResult(
        catalog_object=result,
        etag=revision_etag(result.revision),
        changed=True,
    )


def create_catalog_root(
    session: Session,
    context: WriteContext,
    *,
    payload: CatalogObjectIn,
    idempotency_key: str,
    idempotency_ttl_seconds: int,
    now: datetime | None = None,
) -> ObjectCommandResult:
    """Atomically create one disconnected top-level catalog root.

    Authorization is resolved from current database state inside the
    transaction: the actor must be active and hold a catalog role that covers
    the requested kind — ``catalog_owner`` for every kind, or the narrow
    ``project_creator`` for ``project`` only. Platform-admin alone is not
    sufficient, and neither catalog role needs a platform-admin role for this
    catalog operation. The root and exactly one real direct Owner/self grant
    for the creating principal commit together; no placement parent, synthetic
    relationship, subtree grant, wildcard, or sentinel grant is ever created.
    Catalog-role membership is never changed by this catalog write.
    """
    context = refresh_write_context(
        session, context, object_id="<catalog-root>",
        policy_object_ids={
            ref.partition(":")[2] for ref in iter_typed_reference_strings(payload.data)
        },
    )
    timestamp = now or _now()
    authority = _require_root_creation_authority(session, context, kind=payload.kind)
    request_payload = {"payload": payload.model_dump(mode="json")}
    record, replay = reserve_idempotency_record(
        session,
        context,
        key=idempotency_key,
        operation_context="create_root",
        request_payload=request_payload,
        ttl_seconds=idempotency_ttl_seconds,
        now=timestamp,
    )
    if replay is not None:
        current = _replay_created_object(session, context, replay)
        return ObjectCommandResult(
            catalog_object=current,
            etag=revision_etag(current.revision),
            changed=bool(replay["changed"]),
            replayed=True,
        )
    if session.get(CatalogObject, payload.id) is not None:
        raise CommandConflict("catalog object id already exists")

    _require_knowledge_reference_access(session, context, payload)

    created = upsert_object(session, payload, write_audit=False)
    object_ref = f"{created.kind}:{created.id}"
    _assign_creator_owner(session, context, object_id=created.id)
    session.flush()
    result = _authorized_created_object(session, context, created.id)
    root_row = session.get(CatalogObject, created.id)
    if result is None or root_row is None:
        raise CommandConflict("created object could not be loaded")
    result = result.model_copy(
        update={
            "capabilities": sorted(
                permissions_for_role(Role.OWNER),
                key=lambda permission: permission.value,
            )
        }
    )
    _write_command_audit(
        session,
        context,
        object_id=created.id,
        action="create_root",
        old_revision=0,
        new_revision=root_row.revision,
        before=None,
        after=_object_snapshot(root_row),
        changes=[],
        extra={
            "object_ref": object_ref,
            "parent_ref": None,
            # Which delegable catalog authority was actually used, so the audit
            # trail distinguishes a narrow project creator from a catalog owner.
            "catalog_authority": authority.value,
            "creator_owner_grant": {
                "principal_id": context.principal.id,
                "role": Role.OWNER,
                "scope": GrantScope.SELF,
            },
            "affected_revisions": {},
        },
    )
    response = {
        "object_instance_id": root_row.instance_id,
        "catalog_object": result.model_dump(mode="json"),
        "etag": revision_etag(result.revision),
        "changed": True,
    }
    record.resource_id = result.id
    record.response_json = _canonical_json(response)
    session.flush()
    return ObjectCommandResult(
        catalog_object=result,
        etag=revision_etag(result.revision),
        changed=True,
    )


def create_attached_device(
    session: Session,
    context: WriteContext,
    *,
    parent_id: str,
    expected_parent_instance_id: str | None = None,
    payload: CatalogObjectIn,
    metadata: Mapping[str, object] | None,
    idempotency_key: str,
    idempotency_ttl_seconds: int,
    now: datetime | None = None,
) -> ObjectCommandResult:
    """Atomically create a device, attach it to an existing upstream endpoint.

    Requires ``create_child`` on the upstream parent. The device is created
    with a direct Owner self-grant and an ``attached_to`` relationship in a
    single transaction. Relationship metadata is validated by the shared domain
    layer and covered by the idempotency record.
    """
    context = refresh_write_context(session, context, object_id=parent_id)
    timestamp = now or _now()
    parent = _require_permission(
        session,
        context,
        object_id=parent_id,
        permission=Permission.CREATE_CHILD,
        expected_instance_id=expected_parent_instance_id,
    )
    if payload.kind != "device":
        raise CommandConflict("attached device creation requires kind=device")
    canonical_metadata = _canonical_relationship_metadata("attached_to", metadata)
    request_payload = {
        "parent_id": parent_id,
        "payload": payload.model_dump(mode="json"),
        "metadata": canonical_metadata,
    }
    if expected_parent_instance_id is not None:
        request_payload["parent_instance_id"] = expected_parent_instance_id
    record, replay = reserve_idempotency_record(
        session,
        context,
        key=idempotency_key,
        operation_context=f"create_attached_device:{parent_id}",
        request_payload=request_payload,
        ttl_seconds=idempotency_ttl_seconds,
        now=timestamp,
    )
    if replay is not None:
        current = _replay_created_object(session, context, replay)
        return ObjectCommandResult(
            catalog_object=current,
            etag=revision_etag(current.revision),
            changed=bool(replay["changed"]),
            replayed=True,
        )
    if session.get(CatalogObject, payload.id) is not None:
        raise CommandConflict("catalog object id already exists")

    _require_knowledge_reference_access(session, context, payload)

    created = upsert_object(session, payload, write_audit=False)
    device_ref = f"{created.kind}:{created.id}"
    parent_ref = f"{parent.kind}:{parent.id}"
    try:
        create_relationship(
            session,
            from_ref=device_ref,
            relation_type="attached_to",
            to_ref=parent_ref,
            metadata=canonical_metadata,
            write_audit=False,
            touch_revisions=False,
        )
    except RelationshipIntegrityError as exc:
        raise CommandConflict(str(exc)) from exc
    _assign_creator_owner(session, context, object_id=created.id)
    parent_revision = _bump_object_revision(session, parent.id)
    session.flush()
    result = _authorized_created_object(session, context, created.id)
    child_row = session.get(CatalogObject, created.id)
    if result is None or child_row is None:
        raise CommandConflict("created object could not be loaded")
    result = result.model_copy(
        update={
            "capabilities": sorted(
                permissions_for_role(Role.OWNER),
                key=lambda permission: permission.value,
            )
        }
    )
    _write_command_audit(
        session,
        context,
        object_id=created.id,
        action="create_attached_device",
        old_revision=0,
        new_revision=child_row.revision,
        before=None,
        after=_object_snapshot(child_row),
        changes=[],
        extra={
            "object_ref": device_ref,
            "parent_ref": parent_ref,
            "relation_type": "attached_to",
            "metadata": canonical_metadata,
            "creator_owner_grant": {
                "principal_id": context.principal.id,
                "role": Role.OWNER,
                "scope": GrantScope.SELF,
            },
            "affected_revisions": {
                parent.id: parent_revision,
            },
        },
    )
    response = {
        "object_instance_id": child_row.instance_id,
        "catalog_object": result.model_dump(mode="json"),
        "etag": revision_etag(result.revision),
        "changed": True,
    }
    record.resource_id = result.id
    record.response_json = _canonical_json(response)
    session.flush()
    return ObjectCommandResult(
        catalog_object=result,
        etag=revision_etag(result.revision),
        changed=True,
    )


def delete_catalog_object(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    expected_revision: int | str | None,
) -> DeleteCommandResult:
    row = _require_permission(
        session,
        context,
        object_id=object_id,
        permission=Permission.DELETE,
    )
    expected_revision = _resolve_expected_revision(expected_revision)
    if row.revision != expected_revision:
        raise CommandPreconditionFailed("object revision changed")
    lock_grant_command_state(
        session,
        actor_principal_id=context.principal.id,
        object_id=object_id,
    )
    session.expire_all()
    context = WriteContext(
        principal=context.principal,
        policy=policy_for_principal(session, context.principal.id),
        channel=context.channel,
        request_id=context.request_id,
    )
    row = _require_permission(
        session,
        context,
        object_id=object_id,
        permission=Permission.DELETE,
    )
    if row.revision != expected_revision:
        raise CommandPreconditionFailed("object revision changed")
    before = _object_snapshot(row)
    claimed_revision = _claim_object_revision(
        session,
        object_id=object_id,
        expected_revision=expected_revision,
    )
    session.execute(delete(ObjectGrant).where(ObjectGrant.object_id == object_id))
    if not delete_object(session, object_id, write_audit=False):
        raise CommandNotFound("catalog object not found")
    _write_command_audit(
        session,
        context,
        object_id=object_id,
        action="delete",
        old_revision=expected_revision,
        new_revision=claimed_revision,
        before=before,
        after=None,
        changes=[],
        extra={"object_ref": f"{row.kind}:{row.id}"},
    )
    return DeleteCommandResult(
        object_id=object_id,
        deleted_revision=claimed_revision,
    )


def _require_root_creation_authority(
    session: Session,
    context: WriteContext,
    *,
    kind: str,
) -> CatalogRole:
    """Require a catalog role that authorizes creating a root of ``kind``.

    The check re-reads the principal row inside the command transaction so a
    stale access snapshot cannot satisfy the gate after a concurrent role or
    activation change. Platform-admin alone is denied; the catalog axis is
    independent. ``catalog_owner`` authorizes every kind, while the narrow
    ``project_creator`` role authorizes exactly ``project`` and nothing else —
    it is not consulted for any other command, so it confers no catalog-wide
    write, delete, or access-management authority anywhere. The trusted channel
    must also match the token audience: browser UI actors carry no
    service-token audience, while api/mcp channel actors must hold the matching
    audience. One indistinguishable denial is raised for every missing
    property, so a caller cannot probe which one it lacks.
    """
    if context.channel == "ui":
        trusted_origin = context.principal.service_token_audience is None
    else:
        trusted_origin = context.principal.service_token_audience == context.channel
    actor = session.get(Principal, context.principal.id)
    if (
        not trusted_origin
        or actor is None
        or not actor.active
        or not (
            catalog_role_creates_root_kind(actor.catalog_role, kind)
            or (actor.project_creator and kind == "project")
        )
    ):
        raise CommandAuthorizationDenied(
            object_id="<catalog-root>",
            permission=Permission.CREATE_CHILD,
        )
    if actor.catalog_role == CatalogRole.CATALOG_OWNER:
        return CatalogRole.CATALOG_OWNER
    return CatalogRole.PROJECT_CREATOR
