from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from sqlalchemy import String, and_, any_, bindparam, case, cast, func, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Session, aliased

from blockwart.db.graph_history import EDGE_ACTIONS, GRAPH_AUDIT, graph_installed
from blockwart.domain.auth import Permission
from blockwart.domain.network_routes import PATH_RELATION_TYPES
from blockwart.domain.relationships import iter_typed_reference_strings
from blockwart.models import AuditEvent, CatalogObject, SafeOperation
from blockwart.services.policy import PolicySnapshot

AUDIT_DETAILS_VERSION = 1
UNKNOWN_AUDIT_SUMMARY = "Recorded audit event"


def path_endpoint_instances(session: Session, refs: set[str]) -> dict[str, str]:
    """Resolve typed references in one query; IDs can outlive their objects."""
    if not refs:
        return {}
    rows = session.execute(
        select(CatalogObject.kind, CatalogObject.id, CatalogObject.instance_id).where(
            CatalogObject.id.in_({ref.partition(":")[2] for ref in refs})
        )
    )
    return {f"{kind}:{key}": instance for kind, key, instance in rows}


def add_audit_event(
    session: Session,
    *,
    object_id: str | None,
    action: str,
    actor: str,
    details: Mapping[str, Any] | None = None,
    binding_changes: list[dict[str, object]] | None = None,
) -> int | None:
    """Return the inserted graph audit ID; offline ORM inserts remain pending."""
    payload = {
        "event": action,
        "version": AUDIT_DETAILS_VERSION,
        **dict(details or {}),
    }
    graph = graph_installed(session)
    if graph:
        anchor, peers = _bind_participants(session, object_id, action, payload, binding_changes)
    elif payload.get("relation_type") in PATH_RELATION_TYPES:
        refs = {str(payload.get(key)) for key in ("from_ref", "to_ref")}
        payload["path_instances"] = path_endpoint_instances(session, refs)
    fields = {
        "object_id": object_id,
        "action": action,
        "actor": actor,
        "summary": action,
        "details_json": json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ),
    }
    if graph:
        result = session.connection().execute(
            GRAPH_AUDIT.insert(),
            dict(fields, object_instance_id=anchor, peer_instance_ids=peers),
        )
        return result.inserted_primary_key[0]
    session.add(AuditEvent(**fields))
    return None


def _bind_participants(
    session: Session, object_id: str | None, action: str, payload: dict[str, Any],
    binding_changes: list[dict[str, object]] | None,
) -> tuple[str | None, list[str] | None]:
    """Resolve the command's anchor and all published endpoints together.

    A null peer list marks incomplete evidence, never a peer-free event.
    Preserve both endpoints even for seed edges with no public attribution.
    """
    refs = {
        payload[key]
        for key in ("from_ref", "to_ref", "parent_ref", "service_ref", "credential_reference_ref")
        if isinstance(payload.get(key), str)
    }
    if action == "project_credential_reference_create":
        refs.add(f"project:{payload['project_id']}")
    for key in ("before", "after"):
        snapshot = payload.get(key)
        if isinstance(snapshot, Mapping):
            refs.update(iter_typed_reference_strings(snapshot.get("data")))
    for change in binding_changes or payload.get("changes") or ():
        if isinstance(change, Mapping) and change.get("field") not in {"label", "summary"}:
            refs.update(iter_typed_reference_strings(change))
    ids = {ref.partition(":")[2] for ref in refs}
    if object_id is not None:
        ids.add(object_id)
    conn = session.connection()
    instances = {}
    anchor = None
    if ids:
        rows = conn.execute(
            select(CatalogObject.kind, CatalogObject.id, CatalogObject.instance_id).where(
                CatalogObject.id.in_(ids)
            )
        )
        for kind, key, instance in rows:
            instances[f"{kind}:{key}"] = instance
            if key == object_id:
                anchor = instance
    if action == "delete":
        # The command writer runs after the low-level deletion has flushed.
        deleted = session.info.pop("graph_deleted_object", None)
        if anchor is None and deleted and deleted[:2] == (session.get_transaction(), object_id):
            anchor = deleted[2]
    if action.startswith("credential_safe_") and object_id and payload.get("operation_id"):
        # A completion receipt can arrive after deletion or ID reuse.
        operation = next(
            (
                row for row in session.new
                if isinstance(row, SafeOperation) and row.id == payload["operation_id"]
            ),
            None,
        ) or session.get(SafeOperation, payload["operation_id"])
        if operation is not None and operation.object_id == object_id:
            anchor = operation.instance_id
    if action in EDGE_ACTIONS:
        endpoints = {payload.get("from_ref"), payload.get("to_ref")}
        if len(endpoints) != 2 or not endpoints <= instances.keys():
            return anchor, None
        if object_id and not any(ref.partition(":")[2] == object_id for ref in endpoints):
            return anchor, None
        if payload.get("relation_type") in PATH_RELATION_TYPES:
            payload["path_instances"] = {ref: instances[ref] for ref in endpoints}
    if not refs <= instances.keys():
        return anchor, None
    return anchor, sorted({instances[ref] for ref in refs} - {anchor})


def graph_history_filter(policy: PolicySnapshot | None):
    """For an audit_events → catalog_objects join; reject one missing or unreadable peer.

    Match each participating instance by its unique index, including on global reads.
    As for other low-level catalog reads, no policy means internal use only.
    """
    scoped = policy is not None and not any(
        Permission.READ in authority.permissions for authority in policy.global_authorities
    )
    anchor = "AND audit_events.object_id = ANY(:history_readable)" if scoped else ""
    guard = "AND peer.id = ANY(:history_readable)" if scoped else ""
    predicate = text(f"""
        audit_events.object_instance_id = catalog_objects.instance_id {anchor}
        AND audit_events.peer_instance_ids IS NOT NULL
        AND (
            cardinality(audit_events.peer_instance_ids) = 0 OR NOT EXISTS (
                SELECT 1 FROM unnest(audit_events.peer_instance_ids) AS participant(instance_id)
                WHERE NOT EXISTS (
                    SELECT 1 FROM catalog_objects AS peer
                    WHERE peer.instance_id = participant.instance_id {guard}
                )
            )
        )
    """)
    if scoped:
        predicate = predicate.bindparams(
            bindparam(
                "history_readable",
                list(policy.authorized_ids(Permission.READ)),
                type_=ARRAY(String()),
            )
        )
    return predicate


def _history_document():
    # The envelope is legacy text, not a JSON column. Invalid JSON is a
    # legacy event, not a reason to fail the whole page.
    return case((
        func.pg_input_is_valid(AuditEvent.details_json, "jsonb"),
        cast(AuditEvent.details_json, JSONB),
    ))


def _recognized_history(details, *, graph: bool):
    """Match load_audit_details before testing fields of a structured event."""
    version = func.jsonb_extract_path(details, "version")
    # JSON numeric equality matches Python's 1 == 1.0; a string "1" is
    # legacy. The original decoder also accepts JSON true for version 1.
    recognized = or_(
        version == cast(AUDIT_DETAILS_VERSION, JSONB),
        version == cast(True, JSONB),
    )
    if graph:
        recognized = or_(recognized, and_(
            AuditEvent.action == "project_record_save",
            details["event"].astext == "project_record_save",
            func.jsonb_typeof(version) == "number",
            details["version"].astext.op("~")("^[1-9][0-9]*$"),
        ))
    return and_(
        func.jsonb_typeof(func.jsonb_extract_path(details, "event")) == "string",
        recognized,
    )


def audit_page_visibility(policy: PolicySnapshot, *, graph: bool):
    """SQL counterpart to the detail view's additional path-instance check."""
    details = _history_document()
    readable = bindparam(
        "path_readable", list(policy.authorized_ids(Permission.READ)), type_=ARRAY(String())
    )

    def current_endpoint(key):
        endpoint = aliased(CatalogObject)
        ref = details[key].astext
        return select(1).where(
            endpoint.instance_id == func.jsonb_extract_path_text(details, "path_instances", ref),
            endpoint.kind + ":" + endpoint.id == ref,
            endpoint.id == any_(readable),
        ).exists()

    path = and_(
        details["relation_type"].astext.in_(PATH_RELATION_TYPES),
        _recognized_history(details, graph=graph),
    )
    return case((path, and_(current_endpoint("from_ref"), current_endpoint("to_ref"))), else_=True)


def history_has_reference(
    session: Session, statement, kind: str, items, *, graph: bool,
) -> bool:
    """Check off-page evidence only for legacy/ambiguous snapshots on this page."""
    from blockwart.services.reference_content import (
        REFERENCE_KIND,
        reference_audit_details,
        reference_audit_requires_projection,
    )

    if kind == REFERENCE_KIND or any(
        reference_audit_requires_projection(kind, event["details"]) for event in items
    ):
        return True

    # A normal command update also has before/after snapshots. Only consult
    # older events if their classification could change this page's output.
    def depends_on_history(event):
        details = event["details"]
        if not reference_audit_requires_projection(kind, details, was_reference=True):
            return False
        projected = reference_audit_details(details)
        return projected != details or event["summary"] != render_audit_summary_english(
            event["action"], projected, legacy_summary="Credential reference changed",
        )

    if not any(depends_on_history(event) for event in items):
        return False
    details = _history_document()
    # Mirror the structural reference markers, not arbitrary mentions in text.
    marker = or_(
        details.op("@?")('$.**.reference'),
        details.op("@?")('$.**.kind ? (@ == "credential_reference")'),
        details["object_ref"].astext.startswith("credential_reference:", autoescape=True),
        details.op("@?")(
            '$.changes[*].field ? (@ like_regex "^/*(data[./])?reference([./]|$)")'
        ),
    )
    evidence = statement.where(_recognized_history(details, graph=graph), marker)
    return bool(session.scalar(select(evidence.exists())))


def load_audit_details(row: AuditEvent, *, graph: bool = False) -> dict[str, Any]:
    try:
        details = json.loads(row.details_json)
    except (TypeError, json.JSONDecodeError):
        details = None
    if (
        isinstance(details, dict)
        and (
            details.get("version") == AUDIT_DETAILS_VERSION
            or (
                graph
                and row.action == details.get("event") == "project_record_save"
                and type(details.get("version")) is int
                and details["version"] > 0
            )
        )
        and isinstance(details.get("event"), str)
    ):
        return details
    return {
        "event": "legacy",
        "legacy_summary": row.summary,
        "version": AUDIT_DETAILS_VERSION,
    }


_RELATIONSHIP_SUMMARIES = {
    "relationship_create": "Created relationship",
    "relationship_metadata_replace": "Updated relationship metadata for",
    "relationship_delete": "Removed relationship",
    "seed_relationship_create": "Created relationship from seed",
    "markdown_relationship_delete": "Removed relationship during Markdown import",
}

# These actions need no payload fields. In particular a safe operation may
# describe intent, denial or completion; the action alone never implies success.
_ACTION_SUMMARIES = {
    "comment_create": "Added object comment",
    "owner_adopt": "Assigned an owner to an ownerless object",
    "legacy_owner_adoption": "Assigned owners to legacy objects",
    "knowledge_apply": "Applied knowledge changes",
    "knowledge_rollback": "Rolled back knowledge changes",
    "project_record_save": "Saved project record",
    "project_credential_reference_create": "Created project credential reference",
    "project_research_link": "Linked project research",
    "credential_safe_read": "Credential safe read request",
    "credential_safe_history": "Credential safe history request",
    "credential_safe_write": "Credential safe write request",
    "credential_safe_restore": "Credential safe restore request",
    "credential_safe_delete": "Credential safe deletion request",
    "credential_safe_undelete": "Credential safe undeletion request",
    "credential_safe_reconcile": "Credential safe reconciliation request",
}


def render_audit_summary_english(
    action: str,
    details: Mapping[str, Any],
    *,
    legacy_summary: str,
) -> str:
    event = str(details.get("event") or action)
    if event == "legacy":
        original = details.get("legacy_summary")
        return original if isinstance(original, str) else legacy_summary
    if event in {"create", "delete", "seed_create", "seed_update"}:
        object_ref = _text(details.get("object_ref"))
        verbs = {
            "create": "Created",
            "delete": "Deleted",
            "seed_create": "Created from seed",
            "seed_update": "Updated from seed",
        }
        return f"{verbs[event]} {object_ref}".strip()
    if event == "update":
        changes = details.get("changes")
        if isinstance(changes, list):
            rendered = [
                _render_change(change)
                for change in changes
                if isinstance(change, Mapping)
            ]
            if rendered:
                return "; ".join(rendered)
        object_ref = _text(details.get("object_ref"))
        return f"Updated {object_ref}".strip()
    if event == "documentation_verified":
        return f"Documentation verified for {_text(details.get('object_ref'))}".strip()
    if event == "object_renamed":
        return (
            f"Renamed {_text(details.get('object_ref'))} from "
            f"{_display_value(details.get('old_label'))} to "
            f"{_display_value(details.get('new_label'))}"
        ).strip()
    if event == "create_root":
        return f"Created {_text(details.get('object_ref'))} as a disconnected catalog root"
    if event == "create_attached_device":
        return (
            f"Created {_text(details.get('object_ref'))} and attached it to "
            f"{_text(details.get('parent_ref'))}"
        )
    if event == "create_service_credential_reference":
        return (
            f"Created {_text(details.get('object_ref'))} for "
            f"{_text(details.get('service_ref'))} and linked it at "
            f"{_text(details.get('link_path'))}"
        ).strip()
    if event == "credential_reference_link":
        return (
            f"Linked {_text(details.get('credential_reference_ref'))} at "
            f"{_text(details.get('link_path'))}"
        ).strip()
    if event in {"grant_create", "grant_update", "grant_revoke"}:
        target = _text(
            details.get("target_principal_id")
            or details.get("principal_id")
        )
        verbs = {
            "grant_create": "Granted access to principal",
            "grant_update": "Changed access for principal",
            "grant_revoke": "Revoked access from principal",
        }
        return f"{verbs[event]} {target}".strip()
    if event in _RELATIONSHIP_SUMMARIES:
        prefix = _RELATIONSHIP_SUMMARIES[event]
        triplet = " ".join(
            value
            for value in (
                _text(details.get("from_ref")),
                _text(details.get("relation_type")),
                _text(details.get("to_ref")),
            )
            if value
        )
        return f"{prefix} {triplet}".strip()
    if event == "placement_move":
        return (
            f"Moved recorded placement of {_text(details.get('to_ref'))} "
            f"from {_text(details.get('parent_ref'))} to {_text(details.get('from_ref'))}"
        )
    if event == "placement_assign":
        return f"Assigned placement parent for {_text(details.get('child_ref'))}".strip()
    if event == "seed_skip_manual_override":
        return f"Preserved manual override for {_text(details.get('object_ref'))}".strip()
    if event == "interface_normalize":
        return (
            f"Normalized interface contract for {_text(details.get('object_ref'))} "
            f"({_text(details.get('diagnostic_count')) or '0'} diagnostics)"
        ).strip()
    if event == "decision_normalize":
        return f"Normalized Decision contract for {_text(details.get('object_ref'))}".strip()
    if event == "project_normalize":
        return f"Normalized Project contract for {_text(details.get('object_ref'))}".strip()
    if event == "runbook_normalize":
        return f"Normalized Runbook contract for {_text(details.get('object_ref'))}".strip()
    if event == "placement_state_normalize":
        operation = _text(details.get("operation"))
        verb = (
            "Marked unassigned"
            if operation == "mark_unassigned"
            else "Cleared unassigned state"
        )
        return f"{verb} for {_text(details.get('object_ref'))}".strip()
    return _ACTION_SUMMARIES.get(event, UNKNOWN_AUDIT_SUMMARY)


def _render_change(change: Mapping[str, Any]) -> str:
    field = _text(change.get("field")) or "data"
    if change.get("value_change") is True:
        return (
            f"Changed {field} from {_display_value(change.get('old'))} "
            f"to {_display_value(change.get('new'))}"
        )
    return f"Changed {field}"


def _display_value(value: Any) -> str:
    text = _text(value)
    return text if text else "empty"


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""
