"""Instance-scoped, authorized project records with lossless explicit history."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from blockwart.domain.auth import ObjectVisibility, Permission
from blockwart.domain.project_research import read_page
from blockwart.domain.projects import project_authorized_data, project_record_overdue
from blockwart.domain.references import TypedReference
from blockwart.domain.search import normalize_search_text
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.models import CatalogObject, ObjectComment, ProjectRecord, ProjectRecordVersion
from blockwart.schemas.project_workspace import (
    RECORD_ADAPTER,
    ItemStatus,
    ItemType,
    LegacyOriginIn,
    ProjectAccessIn,
    ProjectActionIn,
    ProjectHistoryPageOut,
    ProjectRecordCommandOut,
    ProjectRecordIn,
    ProjectRecordOut,
    ProjectRecordPageOut,
    ProjectRecordVersionOut,
    ProjectSearchHitOut,
    ProjectSearchPageOut,
    RecordKind,
)
from blockwart.services import commands
from blockwart.services.access import lock_principal_rows
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import typed_reference_holders, upsert_object
from blockwart.services.commands import (
    CommandAuthorizationDenied,
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    CommandValidationFailed,
    WriteContext,
    _assign_creator_owner,
    _require_knowledge_reference_access,
    authorize_object_command,
    parse_if_match,
    refresh_write_context,
    revision_etag,
)
from blockwart.services.pagination import InvalidCursor, decode_page_cursor, paginate_items
from blockwart.services.policy import policy_for_principal
from blockwart.services.project_experiments import review_filter, review_search
from blockwart.services.project_research import search_text
from blockwart.services.project_snapshot import ProjectSnapshot
from blockwart.services.read_access import ReadAccess

# Full PUT always replaces these fields. Other fields can survive omission,
# including item_type on PM items and body on structured research pages.
_PUT_REPLACED_FIELDS = {
    "kind",
    "title",
    "description",
    "status",
    "assignee",
    "due_at",
    "parent_id",
    "issue_url",
    "related_objects",
    "review_after",
    "url",
    "purpose",
    "account",
    "credential_reference",
    "new_credential_reference",
}


def read_project(session: Session, access: ReadAccess, object_id: str) -> CatalogObject:
    row = session.get(CatalogObject, object_id)
    if (
        row is None
        or row.kind != "project"
        or access.policy.visibility_for(object_id) != ObjectVisibility.DETAIL
    ):
        raise CommandNotFound("Project not found")
    return row


def _record(session, project, record_id, snapshot=None):
    if snapshot is not None:
        snapshot.check(project.instance_id)
        row = snapshot.by_id.get(record_id) or snapshot.by_code.get(record_id)
        if row is None:
            raise CommandNotFound("Project record not found")
        return row
    row = session.scalar(
        select(ProjectRecord)
        .where(
            ProjectRecord.project_instance_id == project.instance_id,
            or_(ProjectRecord.id == record_id, ProjectRecord.short_code == record_id),
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise CommandNotFound("Project record not found")
    return row


def _projected_data(session, access, raw, snapshot=None):
    data = json.loads(raw)
    refs = data.get("related_objects", [])
    if refs:
        data["related_objects"] = [
            ref for ref in refs if _visible_ref(session, access, ref, snapshot)
        ]
    ref = data.get("credential_reference")
    if ref and not _visible_ref(session, access, ref, snapshot):
        data.pop("credential_reference", None)
    return data


def _visible_ref(session, access, value, snapshot=None):
    try:
        ref = TypedReference.parse(value)
    except ValueError:
        return False
    if snapshot is not None:
        return (
            snapshot.reference_kinds.get(ref.object_id) == ref.kind
            and access.policy.visibility_for(ref.object_id) == ObjectVisibility.DETAIL
        )
    target = session.get(CatalogObject, ref.object_id)
    return (
        target is not None
        and target.kind == ref.kind
        and access.policy.visibility_for(target.id) == ObjectVisibility.DETAIL
    )


def record_out(session, access, row, snapshot=None):
    data = _projected_data(session, access, row.data_json, snapshot)
    due = data.get("due_at")
    from blockwart.services.project_management import record_context

    derived = record_context(session, row, snapshot)
    effective = derived["external"]["effective_status"]
    return ProjectRecordOut(
        context=derived,
        effective_status=effective,
        id=row.id,
        kind=row.kind,
        data=data,
        version=row.version,
        created_at=format_rfc3339_utc(row.created_at),
        updated_at=format_rfc3339_utc(row.updated_at),
        completed_at=format_rfc3339_utc(row.completed_at),
        short_code=row.short_code or row.id,
        record_etag=record_etag(row),
        requirement_revision=row.requirement_revision,
        overdue=project_record_overdue(due, effective, now=datetime.now(UTC)),
    )


def list_records(
    session: Session,
    access: ReadAccess,
    *,
    object_id: str,
    kind: RecordKind,
    status: ItemStatus | None = None,
    item_type: ItemType | None = None,
    overdue: bool = False,
    priority: str | None = None,
    archived: bool | None = None,
    depends_on: str | None = None,
    blocked: bool | None = None,
    limit: int = 50,
    cursor: str | None = None,
    snapshot: ProjectSnapshot | None = None,
) -> ProjectRecordPageOut:
    project = read_project(session, access, object_id)
    snapshot = snapshot or ProjectSnapshot(session, project.instance_id)
    snapshot.check(project.instance_id)
    rows = [row for row in snapshot.rows if row.kind == kind]
    if depends_on is not None:
        dependency = _record(session, project, depends_on, snapshot)
        if dependency.kind != "item":
            raise CommandNotFound(depends_on)
        depends_on = dependency.id
    items = [record_out(session, access, row, snapshot) for row in rows]
    items = [
        item
        for item in items
        if (status is None or item.effective_status == status)
        and (item_type is None or item.data.get("item_type") == item_type)
        and (not overdue or item.overdue)
        and (priority is None or item.data.get("priority", "normal") == priority)
        and (archived is None or item.data.get("archived", False) == archived)
        and (
            depends_on is None
            or any(
                edge["relation"] == "depends_on" and edge["target_id"] == depends_on
                for edge in item.data.get("relations", [])
            )
        )
        and (
            blocked is None
            or bool(
                item.context.get("blockers")
                or item.effective_status == "blocked"
                or item.data.get("blocked_reason")
            )
            == blocked
        )
    ]
    page = paginate_items(
        items,
        key=lambda item: (item.created_at, item.id),
        limit=limit,
        resource=f"projects/{object_id}/workspace/{kind}",
        sort="created_at",
        direction="asc",
        query={
            "access": access.cursor_scope,
            "instance": project.instance_id,
            "status": status,
            "item_type": item_type,
            "overdue": overdue,
            "priority": priority,
            "archived": archived,
            "depends_on": depends_on,
            "blocked": blocked,
        },
        cursor=cursor,
        include_total=True,
    )
    return ProjectRecordPageOut(items=page.items, next_cursor=page.next_cursor, total=page.total)


def _record_window(session, model, filtered, ordered, limit):
    """Count all matches and fetch a keyset window in one READ COMMITTED snapshot."""
    totals = filtered.with_only_columns(
        func.count().label("total"), maintain_column_froms=True
    ).subquery()
    window = aliased(model, ordered.limit(limit + 1).subquery())
    # Preserve the count even for an exhausted cursor. paginate_items orders
    # these bounded rows (the outer join does not guarantee their order).
    pairs = session.execute(
        select(window, totals.c.total).select_from(totals).outerjoin(window, true())
    ).all()
    return [row for row, _ in pairs if row is not None], pairs[0].total


def record_history(
    session: Session,
    access: ReadAccess,
    *,
    object_id: str,
    record_id: str,
    limit: int = 50,
    cursor: str | None = None,
    snapshot: ProjectSnapshot | None = None,
    version_number: int | None = None,
) -> ProjectHistoryPageOut:
    project = read_project(session, access, object_id)
    row = _record(session, project, record_id, snapshot)
    query = select(ProjectRecordVersion).where(ProjectRecordVersion.entry_id == row.id)
    if version_number is not None:
        query = query.where(ProjectRecordVersion.version == version_number)
    scope = {
        "resource": f"projects/{object_id}/workspace/history/{record_id}",
        "sort": "version",
        "direction": "desc",
        "query": {"access": access.cursor_scope, "instance": project.instance_id},
    }
    position = decode_page_cursor(cursor, **scope)
    ordered = query.order_by(ProjectRecordVersion.version.desc())
    if position is not None:
        try:
            version = int(position[0])
        except ValueError as exc:
            raise InvalidCursor("Invalid version cursor") from exc
        if not 1 <= version <= 2147483647 or position != (f"{version:020d}", ""):
            raise InvalidCursor("Invalid version cursor")
        ordered = ordered.where(ProjectRecordVersion.version < version)
    versions, total = _record_window(session, ProjectRecordVersion, query, ordered, limit)
    page = paginate_items(
        versions,
        key=lambda item: (f"{item.version:020d}", ""),
        limit=limit,
        cursor=None,
        include_total=False,
        **scope,
    )
    items = [
        ProjectRecordVersionOut(
            version=version.version,
            data=_projected_data(session, access, version.data_json),
            author_id=version.author_id,
            author_label=version.author_label,
            origin=version.origin,
            created_at=format_rfc3339_utc(version.created_at),
            completed_at=format_rfc3339_utc(version.completed_at),
        )
        for version in page.items
    ]
    return ProjectHistoryPageOut(items=items, next_cursor=page.next_cursor, total=total)


def _validate_refs(session, context, data):
    values = list(data.get("related_objects", []))
    if data.get("credential_reference"):
        if not data["credential_reference"].startswith("credential_reference:"):
            raise CommandValidationFailed("A credential_reference kind:id is required")
        values.append(data["credential_reference"])
    for value in values:
        if not _visible_ref(session, ReadAccess(context.principal, context.policy), value):
            raise CommandNotFound("Referenced object not found")


def _validate_parent(session, project, record_id, data):
    parent_id = data.get("parent_id")
    if parent_id:
        parent_id = _record(session, project, parent_id).id
        data["parent_id"] = parent_id
    visited = {record_id}
    while parent_id:
        if parent_id in visited:
            raise CommandConflict("Item hierarchy cannot contain cycles")
        visited.add(parent_id)
        parent = _record(session, project, parent_id)
        if parent.kind != "item":
            raise CommandValidationFailed("The parent must be an item in the same project")
        parent_id = json.loads(parent.data_json).get("parent_id")


def _record_request(payload, record_id, revision):
    """Fingerprint the submitted intent, independent of today's mutable record or list."""
    request = {"record_id": record_id, "revision": revision, "command": None}
    data = payload.model_dump(mode="json")
    if isinstance(payload, ProjectActionIn):
        return {**request, "command": data}
    if isinstance(payload, LegacyOriginIn):
        return {**request, "command": {"import": data}}
    new_ref = payload.new_credential_reference if isinstance(payload, ProjectAccessIn) else None
    request["data"] = data
    request["new_reference"] = new_ref.model_dump(mode="json") if new_ref else None
    if record_id is not None:
        # Non-default values already distinguish themselves in the full dump.
        # Keep older clients' omission-only fingerprints unchanged.
        resets = (
            payload.model_fields_set
            - _PUT_REPLACED_FIELDS
            - payload.model_dump(exclude_defaults=True).keys()
        )
        if resets:
            request["explicit_defaults"] = sorted(resets)
    return request


def save_record(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    payload: ProjectRecordIn | ProjectActionIn | LegacyOriginIn,
    record_id: str | None,
    expected_revision: str | None,
    idempotency_key: str,
    idempotency_ttl_seconds: int,
    record_expected: str | None = None,
    check_only: bool = False,
) -> ProjectRecordCommandOut | None:
    context = refresh_write_context(session, context, object_id=object_id)
    authorize_object_command(session, context, object_id=object_id, permission=Permission.WRITE)
    # History provenance follows the same audience binding as project chronology.
    # Check before idempotency replay as well as before any durable mutation.
    require_record_origin(context, object_id)
    access = ReadAccess(context.principal, context.policy)
    project = read_project(session, access, object_id)
    expected = parse_if_match(expected_revision) if record_expected is None else None
    legacy_import = isinstance(payload, LegacyOriginIn)
    if (isinstance(payload, ProjectAccessIn) and payload.new_credential_reference) or (
        isinstance(payload, ProjectActionIn)
        and payload.changes.get("new_credential_reference") is not None
    ):
        authorize_object_command(
            session, context, object_id=object_id, permission=Permission.CREATE_CREDENTIAL_REFERENCE
        )
    if check_only and (
        record_id is None
        or not isinstance(payload, ProjectActionIn)
        or payload.action != "sync_github"
    ):
        raise ValueError("Read-only preflight is restricted to existing-record GitHub sync")
    now = datetime.now(UTC).replace(tzinfo=None)
    request_data = _record_request(payload, record_id, record_expected or expected)
    arguments = dict(
        key=idempotency_key,
        operation_context=f"project_record:{project.instance_id}",
        request_payload=request_data,
        ttl_seconds=idempotency_ttl_seconds,
        now=now,
    )
    if check_only:
        idem = None
        replay = commands.lookup_idempotency_response(session, context, **arguments)
    else:
        idem, replay = commands.reserve_idempotency_record(session, context, **arguments)
    lock_principal_rows(session, (context.principal.id,))
    locked = session.scalar(
        select(CatalogObject)
        .where(
            CatalogObject.id == object_id,
            CatalogObject.instance_id == project.instance_id,
            *(
                [CatalogObject.revision == expected]
                if expected is not None and replay is None and not legacy_import
                else []
            ),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise CommandPreconditionFailed("Project revision changed")
    context = replace(context, policy=policy_for_principal(session, context.principal.id))
    access = ReadAccess(context.principal, context.policy)
    authorize_object_command(session, context, object_id=object_id, permission=Permission.WRITE)
    if replay is not None:
        result = ProjectRecordCommandOut.model_validate(replay)
        # References may have become concealed since the original response.
        result.record.data = _projected_data(session, access, json.dumps(result.record.data))
        result.replayed = True
        return result
    if legacy_import:
        from blockwart.services.project_management import _legacy_import_target

        # A previous adoption can also be found with a fresh key. Only a new
        # adoption requires the current project revision.
        target = _legacy_import_target(session, locked, payload, expected)
        if isinstance(target, ProjectRecord):
            result = ProjectRecordCommandOut(
                record=record_out(session, access, target),
                revision=locked.revision,
                etag=revision_etag(locked.revision),
                replayed=True,
            )
            idem.resource_id = object_id
            idem.response_json = result.model_dump_json()
            return result
        payload = target
    expected = locked.revision
    row = _record(session, project, record_id) if record_id else None
    if record_expected is not None and (row is None or record_etag(row) != record_expected):
        raise CommandPreconditionFailed("Record version changed")
    # A targeted action merges the stored record, not the editor's projection.
    # Only references supplied by the caller are candidates for replacement.
    changes = payload.changes if isinstance(payload, ProjectActionIn) else None
    if changes is not None:
        data = json.loads(row.data_json)
        data.update(changes)
        # Validate inline creation against the editor's visible reference. The
        # replacement check below still uses the original stored value.
        if (
            changes.get("new_credential_reference") is not None
            and "credential_reference" not in changes
            and data.get("credential_reference")
            and not _visible_ref(session, access, data["credential_reference"])
        ):
            data["credential_reference"] = None
        try:
            payload = RECORD_ADAPTER.validate_python(data)
        except ValidationError as exc:
            raise CommandValidationFailed.from_validation("Invalid record changes", exc) from exc
    new_ref = payload.new_credential_reference if isinstance(payload, ProjectAccessIn) else None
    data = payload.model_dump(mode="json")
    if row:
        prior = json.loads(row.data_json)
        omitted = (
            type(payload).model_fields.keys() - _PUT_REPLACED_FIELDS - payload.model_fields_set
        )
        if "body" in omitted and not read_page(prior):
            omitted.remove("body")
        if prior.get("item_type") not in {
            "requirement", "requirement_group", "use_case", "decision", "evidence"
        }:
            omitted.discard("item_type")
        for field in omitted:
            if field in prior:
                data[field] = prior[field]
    if row and row.kind != payload.kind:
        raise CommandValidationFailed("Record kind cannot be changed")
    submitted = data if changes is None else {k: v for k, v in data.items() if k in changes}
    _validate_refs(session, context, submitted)
    if row:
        # Keep concealed links out of the submitted set and preserve untouched
        # fields exactly, including their order, for unrelated actions.
        old_ref = prior.get("credential_reference")
        if old_ref and ("credential_reference" in submitted or new_ref):
            if not _visible_ref(session, access, old_ref):
                if submitted.get("credential_reference") or new_ref:
                    raise CommandNotFound("Referenced object not found")
                data["credential_reference"] = old_ref
        old_refs = prior.get("related_objects")
        if old_refs and "related_objects" in submitted:
            concealed = [ref for ref in old_refs if not _visible_ref(session, access, ref)]
            data["related_objects"] = list(dict.fromkeys([*data["related_objects"], *concealed]))
    # Apply the schema (including the link limit) to the final representation,
    # after restoring both omitted fields and concealed links.
    try:
        data = RECORD_ADAPTER.validate_python(data).model_dump(mode="json")
    except ValidationError as exc:
        raise CommandValidationFailed.from_validation("Invalid merged record", exc) from exc
    identity = row.id if row else str(uuid4())
    _validate_parent(session, project, identity, data)
    from blockwart.services.project_management import validate_record

    validate_record(session, context, project, identity, data, row, legacy_import=legacy_import)
    if check_only:
        return None
    claimed = session.execute(
        update(CatalogObject)
        .where(
            CatalogObject.id == object_id,
            CatalogObject.instance_id == project.instance_id,
            CatalogObject.revision == expected,
        )
        .values(revision=expected + 1, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        raise CommandPreconditionFailed("Project revision changed")
    if new_ref:
        authorize_object_command(
            session, context, object_id=object_id, permission=Permission.CREATE_CREDENTIAL_REFERENCE
        )
        if session.get(CatalogObject, new_ref.id) or typed_reference_holders(
            session, f"credential_reference:{new_ref.id}"
        ):
            raise CommandConflict("Credential reference id unavailable")
        _require_knowledge_reference_access(session, context, new_ref, all_typed_references=True)
        try:
            created = upsert_object(session, new_ref, write_audit=False)
        except IntegrityError as exc:
            raise CommandConflict("Credential reference id unavailable") from exc
        _assign_creator_owner(session, context, object_id=created.id)
        data["credential_reference"] = f"credential_reference:{created.id}"
        add_audit_event(
            session,
            object_id=created.id,
            action="project_credential_reference_create",
            actor=context.principal.login,
            details={"project_id": object_id},
        )
        context = replace(context, policy=policy_for_principal(session, context.principal.id))
        access = ReadAccess(context.principal, context.policy)
    done = data.get("status") == "done"
    completed_at = (row.completed_at if row and row.completed_at else now) if done else None
    serialized = json.dumps(data, sort_keys=True, ensure_ascii=False)
    if row is None:
        row = ProjectRecord(
            id=identity,
            project_instance_id=project.instance_id,
            kind=payload.kind,
            data_json=serialized,
            version=1,
            short_code=_next_code(session, project, data),
            requirement_revision=1,
            created_at=now,
            updated_at=now,
            completed_at=completed_at,
        )
        session.add(row)
    else:
        old = json.loads(row.data_json)
        content_fields = ("title", "description", "criteria", "requirement")
        if data.get("item_type") == "requirement" and any(
            old.get(key) != data.get(key) for key in content_fields
        ):
            row.requirement_revision += 1
        row.data_json = serialized
        row.version += 1
        row.updated_at = now
        row.completed_at = completed_at
    session.add(
        ProjectRecordVersion(
            entry_id=row.id,
            version=row.version,
            data_json=serialized,
            author_id=context.principal.id,
            author_label=context.principal.display_name,
            origin=context.channel,
            created_at=now,
            completed_at=completed_at,
        )
    )
    add_audit_event(
        session,
        object_id=object_id,
        action="project_record_save",
        actor=context.principal.login,
        details={
            "record_id": row.id,
            "kind": row.kind,
            "version": row.version,
            "old_revision": expected,
            "new_revision": expected + 1,
        },
    )
    session.flush()
    result = ProjectRecordCommandOut(
        record=record_out(session, access, row),
        revision=expected + 1,
        etag=revision_etag(expected + 1),
    )
    idem.resource_id = object_id
    idem.response_json = result.model_dump_json()
    session.expire(project)
    return result


def search_workspace(
    session: Session,
    access: ReadAccess,
    *,
    object_id: str,
    q: str,
    limit: int = 50,
    cursor: str | None = None,
    snapshot: ProjectSnapshot | None = None,
) -> ProjectSearchPageOut:
    project = read_project(session, access, object_id)
    term = normalize_search_text(q)
    if review_filter(term):
        snapshot = snapshot or ProjectSnapshot(session, project.instance_id)
        snapshot.check(project.instance_id)
        hits = list(review_search(session, snapshot, term))
    else:
        hits = _text_hits(session, access, project, snapshot, term)
    return _search_page(hits, access, project, term, limit, cursor)


def item_search_text(data: dict) -> str:
    """Closed projection of current item prose for both workspace searches."""
    values = [
        data.get(key) for key in ("title", "description", "assignee", "blocked_reason", "issue_url")
    ]
    for key, fields in (
        ("requirement", ("original", "change_reason", "source_url")),
        ("evidence", ("subject", "scope", "limitations", "source_url")),
    ):
        nested = data.get(key)
        if isinstance(nested, dict):
            values.extend(nested.get(field) for field in fields)
    criteria = data.get("criteria", [])
    if isinstance(criteria, list):
        values.extend(row.get("description") for row in criteria if isinstance(row, dict))
    return "\n".join(value for value in values if isinstance(value, str))


def _field_hits(canonical, term):
    """Match individual declared values, grouping hits by top-level field."""
    from blockwart.domain.object_schema import BUILTIN_SCHEMAS

    matches = {}
    for field in BUILTIN_SCHEMAS["project"].fields:
        if field.forbidden_message or field.field_type in {"array", "object"}:
            continue
        parts = field.path.split(".")
        key = parts[0].removesuffix("[]")
        values = [canonical]
        for part in parts:
            name = part.removesuffix("[]")
            values = [v[name] for v in values if isinstance(v, dict) and name in v]
            if part.endswith("[]"):
                values = [item for v in values if isinstance(v, list) for item in v]
        for value in values:
            if field.field_type == "integer" and type(value) is int:
                value = str(value)
            if isinstance(value, str) and (
                not term or term in (normalize_search_text(value) or "")
            ):
                matches.setdefault(key, []).append(value)
    return [
        ProjectSearchHitOut(kind="field", id=key, title=key, text="\n".join(values))
        for key, values in matches.items()
    ]


def _text_hits(session, access, project, snapshot, term):
    object_id = project.id
    hits = []
    canonical = project_authorized_data(
        json.loads(project.data_json),
        can_discover=lambda key: access.policy.visibility_for(key) == ObjectVisibility.DETAIL,
    )
    if snapshot is not None:
        snapshot.check(project.instance_id)
        rows = snapshot.rows
    else:
        rows = session.scalars(
            select(ProjectRecord).where(ProjectRecord.project_instance_id == project.instance_id)
        ).all()
    for row in rows:
        data = _projected_data(session, access, row.data_json, snapshot)
        if row.kind == "item":
            hits.append(
                ProjectSearchHitOut(
                    kind=row.kind, id=row.id, title=data["title"], text=item_search_text(data)
                )
            )
            continue
        if row.kind == "page":
            data["body"] = search_text(data)
        # Secret locations and even visible credential IDs are not indexed as prose.
        text = "\n".join(
            value
            for key, value in data.items()
            if key
            in {
                "title",
                "description",
                "assignee",
                "body",
                "purpose",
                "account",
                "url",
                "issue_url",
            }
            and isinstance(value, str)
        )
        hits.append(ProjectSearchHitOut(kind=row.kind, id=row.id, title=data["title"], text=text))
    comments = session.scalars(
        select(ObjectComment).where(
            ObjectComment.object_id == object_id,
            ObjectComment.object_instance_id == project.instance_id,
            ObjectComment.object_created_at == project.created_at,
        )
    ).all()
    hits.extend(
        ProjectSearchHitOut(
            kind="chronology", id=row.id, title=row.project_chronology_kind or "note", text=row.body
        )
        for row in comments
    )
    return _field_hits(canonical, term) + [
        hit for hit in hits if not term or term in (normalize_search_text(hit.text) or "")
    ]


def _search_page(hits, access, project, term, limit, cursor):
    object_id = project.id
    page = paginate_items(
        hits,
        key=lambda hit: (hit.kind, hit.id),
        limit=limit,
        resource=f"projects/{object_id}/workspace/search",
        sort="identity",
        direction="asc",
        query={"access": access.cursor_scope, "instance": project.instance_id, "q": term},
        cursor=cursor,
        include_total=True,
    )
    return ProjectSearchPageOut(items=page.items, next_cursor=page.next_cursor, total=page.total)


def item_summary(
    session: Session, access: ReadAccess, object_id: str, *, project_data: dict
) -> dict:
    from blockwart.services.project_management import legacy_entries

    project = read_project(session, access, object_id)
    snapshot = ProjectSnapshot(session, project.instance_id)
    rows = [row for row in snapshot.rows if row.kind == "item"]
    items = [record_out(session, access, row, snapshot) for row in rows]
    pending = [
        item
        for item in items
        if item.effective_status != "done" and not item.data.get("archived", False)
    ]
    return {
        "open": len(pending),
        "overdue": sum(item.overdue for item in pending),
        "items": pending[:5],
        # Use the same validated projection as the rest of the project home.
        "legacy": legacy_entries(project_data, snapshot),
        # A closed or archived record still leads its adopted occurrence.
        "adopted": {item.id: item for item in items if item.data.get("legacy_origin")},
    }


def record_etag(row):
    return f'"record-{row.project_instance_id}-{row.id}-v{row.version}"'


def _next_code(session, project, data):
    prefixes = {
        "use_case": "UC",
        "requirement_group": "GRP",
        "requirement": "REQ",
        "decision": "DEC",
        "evidence": "EV",
        "task": "TASK",
    }
    prefix = prefixes.get(data.get("item_type"), data["kind"].upper())
    codes = session.scalars(
        select(ProjectRecord.short_code).where(
            ProjectRecord.project_instance_id == project.instance_id
        )
    ).all()
    sequence = (
        max(
            (int(c.rsplit("-", 1)[1]) for c in codes if c and c.rsplit("-", 1)[-1].isdigit()),
            default=0,
        )
        + 1
    )
    return f"{prefix}-{sequence:05d}"


def require_record_origin(context, object_id):
    trusted_origin = (
        context.principal.service_token_audience is None
        if context.channel == "ui"
        else context.channel in {"api", "mcp"}
        and context.principal.service_token_audience == context.channel
    )
    if not trusted_origin:
        raise CommandAuthorizationDenied(object_id=object_id, permission=Permission.WRITE)
