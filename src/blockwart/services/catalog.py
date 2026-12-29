import json
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import batched

from sqlalchemy import Column, MetaData, String, inspect, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from blockwart.db.graph_history import graph_installed
from blockwart.domain.asset_state import (
    AssetHealth,
    AssetLifecycle,
    AssetState,
    operating_environment,
    resolve_asset_state,
    state_from_record,
)
from blockwart.domain.catalog_data import load_catalog_data, same_json_value
from blockwart.domain.decisions import DecisionIntegrityError, validate_decision_integrity
from blockwart.domain.placement import (
    CANONICAL_PLACEMENT_RELATION_TYPE,
    PlacementGraph,
    PlacementParentConflict,
    is_explicitly_unassigned,
    placement_state,
)
from blockwart.domain.provenance import (
    CatalogProvenance,
    dump_provenance,
    load_provenance,
    manual_provenance,
    provenance_for_read,
)
from blockwart.domain.relationships import (
    EndpointDescriptor,
    RelationshipDiagnostic,
    RelationshipIntegrityError,
    canonical_relationship_metadata_json,
    diagnose_relationship_integrity,
    endpoint_descriptor_map,
    iter_typed_reference_strings,
    validate_data_references,
    validate_relationship,
    validate_relationship_collection,
)
from blockwart.domain.runbooks import RunbookIntegrityError, validate_runbook_integrity
from blockwart.domain.security import redact_secret_values
from blockwart.domain.supersession import Kind as SupersessionKind
from blockwart.domain.supersession import validate_projected_supersession
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.models import AuditEvent, CatalogObject, ProjectRecord, Relationship
from blockwart.schemas.catalog import (
    CatalogAssetNode,
    CatalogObjectIn,
    CatalogObjectOut,
    CatalogRecordDiagnostic,
)
from blockwart.services.access import (
    ensure_owner_coverage_preserved,
    owner_grant_covered_object_ids,
)
from blockwart.services.audit import (
    add_audit_event,
    graph_history_filter,
    load_audit_details,
    render_audit_summary_english,
)
from blockwart.services.catalog_page import _load_neighborhood
from blockwart.services.grant_reach import AUTHORITY_RELATION_TYPES
from blockwart.services.policy import PolicySnapshot
from blockwart.services.record_integrity import read_catalog_record_data


def _to_schema(
    row: CatalogObject,
    placement_graph: PlacementGraph | None = None,
) -> CatalogObjectOut:
    asset_state = state_from_record(
        kind=row.kind,
        status=row.status,
        lifecycle=row.lifecycle,
        health=row.health,
    )
    updated_at = format_rfc3339_utc(row.updated_at)
    record = read_catalog_record_data(row)
    provenance, _ = load_provenance(row.provenance_json)
    data = record.data
    parent_path = []
    parent_ref = None
    if placement_graph is not None:
        parent_ref = placement_graph.parent_ref(_object_ref(row))
        parent_path = [
            _placement_node(placement_graph, parent_ref)
            for parent_ref in placement_graph.parent_path_refs(_object_ref(row))
        ]
    return CatalogObjectOut(
        id=row.id,
        kind=row.kind,  # type: ignore[arg-type]
        label=redact_secret_values(row.label),
        status=asset_state.status if asset_state is not None else _normalize_status(row.status),
        lifecycle=asset_state.lifecycle if asset_state is not None else None,
        health=asset_state.health if asset_state is not None else None,
        summary=redact_secret_values(row.summary),
        data=data,
        environment=operating_environment(row.kind, data),
        provenance=provenance_for_read(provenance),
        revision=row.revision,
        created_at=format_rfc3339_utc(row.created_at),
        updated_at=updated_at,
        last_changed=updated_at,
        parent_path=parent_path,
        placement_state=placement_state(
            kind=row.kind,
            parent_ref=parent_ref,
            data=data,
        ),
        record_state=record.record_state,
        diagnostics=[
            CatalogRecordDiagnostic(
                code=diagnostic.code,
                object_id=diagnostic.object_id,
                message=diagnostic.message,
            )
            for diagnostic in record.diagnostics
        ],
    )


def _placement_node(
    placement_graph: PlacementGraph,
    object_ref: str,
) -> CatalogAssetNode:
    row = placement_graph.object_by_ref[object_ref]
    return CatalogAssetNode(
        ref=object_ref,
        id=row.id,
        kind=row.kind,  # type: ignore[arg-type]
        label=redact_secret_values(row.label),
        status=row.status,
    )


def _object_ref(row: CatalogObject) -> str:
    return f"{row.kind}:{row.id}"


def _schemas_with_placement(
    session: Session,
    rows: list[CatalogObject],
    *,
    all_objects: list[CatalogObject],
) -> list[CatalogObjectOut]:
    relationships = list(
        session.scalars(
            select(Relationship).order_by(
                Relationship.relation_type,
                Relationship.from_ref,
                Relationship.to_ref,
            )
        ).all()
    )
    return catalog_objects_from_snapshot(
        rows,
        all_objects=all_objects,
        relationships=relationships,
    )


def catalog_objects_from_snapshot(
    rows: list[CatalogObject],
    *,
    all_objects: list[CatalogObject],
    relationships: list[Relationship],
) -> list[CatalogObjectOut]:
    """Build the canonical catalog read model from one already loaded snapshot.

    Application read models that need catalog rows and relationships for more
    than one canonical projection can reuse the same bounded scans without
    changing placement semantics.
    """
    placement_graph = PlacementGraph(all_objects, relationships)
    return [_to_schema(row, placement_graph) for row in rows]


def _normalize_status(status: str | None) -> str:
    if status in {"active", "inactive", "deleted"}:
        return status
    if status in {"partial", "unknown", "", None}:
        return "inactive"
    return "inactive"


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _write_audit(
    session: Session,
    object_id: str | None,
    action: str,
    details: Mapping[str, object] | None = None,
    *,
    actor: str = "system",
) -> None:
    add_audit_event(
        session,
        object_id=object_id,
        action=action,
        actor=actor,
        details=details,
    )


def audit_events_statement(object_id: str, *, policy: PolicySnapshot | None, graph: bool):
    statement = select(AuditEvent).where(AuditEvent.object_id == object_id)
    if graph:
        statement = statement.join(CatalogObject, CatalogObject.id == AuditEvent.object_id).where(
            graph_history_filter(policy)
        )
    return statement


def audit_event_from_row(row: AuditEvent, *, graph: bool) -> dict[str, object]:
    details = load_audit_details(row, graph=graph)
    return {
        "id": row.id,
        "action": row.action,
        "actor": row.actor,
        "summary": render_audit_summary_english(row.action, details, legacy_summary=row.summary),
        "details": details,
        "created_at": _format_log_timestamp(row.created_at),
    }


def list_audit_events_for_object(
    session: Session,
    object_id: str,
    *,
    policy: PolicySnapshot | None = None,
) -> list[dict[str, object]]:
    graph = graph_installed(session)
    statement = audit_events_statement(object_id, policy=policy, graph=graph).order_by(
        AuditEvent.created_at.desc(), AuditEvent.id.desc()
    )
    return [audit_event_from_row(row, graph=graph) for row in session.scalars(statement)]


def _ordered_object_rows(session: Session) -> list[CatalogObject]:
    statement = select(CatalogObject).order_by(CatalogObject.kind, CatalogObject.label)
    return list(session.scalars(statement).all())


def list_objects_with_instances(
    session: Session,
) -> tuple[list[CatalogObjectOut], dict[str, str]]:
    """Pair the browse projection with identities from the same rows, not a second read."""
    rows = _ordered_object_rows(session)
    return _schemas_with_placement(session, rows, all_objects=rows), {
        row.id: row.instance_id for row in rows
    }


def list_objects(
    session: Session,
    *,
    lifecycle: AssetLifecycle | None = None,
    health: AssetHealth | None = None,
) -> list[CatalogObjectOut]:
    rows = _ordered_object_rows(session)
    filtered = _filter_asset_state(rows, lifecycle=lifecycle, health=health)
    return _schemas_with_placement(session, filtered, all_objects=rows)


def _filter_asset_state(
    rows: list[CatalogObject],
    *,
    lifecycle: AssetLifecycle | None,
    health: AssetHealth | None,
) -> list[CatalogObject]:
    if lifecycle is None and health is None:
        return rows
    matches: list[CatalogObject] = []
    for row in rows:
        state = state_from_record(
            kind=row.kind,
            status=row.status,
            lifecycle=row.lifecycle,
            health=row.health,
        )
        if state is None:
            continue
        if lifecycle is not None and state.lifecycle != lifecycle:
            continue
        if health is not None and state.health != health:
            continue
        matches.append(row)
    return matches


def get_object(session: Session, object_id: str) -> CatalogObjectOut | None:
    objects, edges = _load_neighborhood(session, {object_id}, context=False)
    row = next((candidate for candidate in objects if candidate.id == object_id), None)
    if row is None:
        return None
    return catalog_objects_from_snapshot([row], all_objects=objects, relationships=edges)[0]


def list_relationships_for_object(
    session: Session,
    catalog_object: CatalogObjectOut,
) -> list[dict[str, str]]:
    object_ref = f"{catalog_object.kind}:{catalog_object.id}"
    statement = (
        select(Relationship)
        .where((Relationship.from_ref == object_ref) | (Relationship.to_ref == object_ref))
        .order_by(Relationship.relation_type, Relationship.from_ref, Relationship.to_ref)
    )
    rows = session.scalars(statement).all()
    return [
        {
            "from_ref": row.from_ref,
            "relation_type": row.relation_type,
            "to_ref": row.to_ref,
        }
        for row in rows
    ]


def create_relationship(
    session: Session,
    *,
    from_ref: str,
    relation_type: str,
    to_ref: str,
    metadata: Mapping[str, object] | None = None,
    audit_action: str = "relationship_create",
    audit_actor: str = "system",
    write_audit: bool = True,
    touch_revisions: bool = True,
) -> dict[str, str]:
    metadata_json = canonical_relationship_metadata_json(relation_type, metadata)
    existing = session.scalar(
        select(Relationship).where(
            Relationship.from_ref == from_ref,
            Relationship.relation_type == relation_type,
            Relationship.to_ref == to_ref,
        )
    )
    relationship_rows: list[Relationship | dict[str, object]] = list(
        session.scalars(
            select(Relationship).order_by(
                Relationship.id,
                Relationship.from_ref,
                Relationship.relation_type,
                Relationship.to_ref,
            )
        ).all()
    )
    if existing is None:
        relationship_rows.append(
            {
                "from_ref": from_ref,
                "relation_type": relation_type,
                "to_ref": to_ref,
                "metadata_json": metadata_json,
            }
        )
    endpoints = relationship_endpoint_descriptors(
        session,
        relationship_rows,
        validate_catalog_schema_for=(from_ref, to_ref),
    )
    validate_relationship(
        from_ref=from_ref,
        relation_type=relation_type,
        to_ref=to_ref,
        endpoints=endpoints,
    )
    if existing is not None and existing.metadata_json != metadata_json:
        raise RelationshipIntegrityError(
            "relationship_metadata_conflict",
            "relationship already exists with different metadata",
        )
    if relation_type == CANONICAL_PLACEMENT_RELATION_TYPE:
        _validate_placement_relationship(
            session,
            parent_ref=from_ref,
            child_ref=to_ref,
        )
    validate_relationship_collection(relationship_rows, endpoints)
    changed_at = _now()
    cleared_unassigned = False
    if relation_type == CANONICAL_PLACEMENT_RELATION_TYPE:
        cleared_unassigned = _clear_explicit_unassigned_state(
            session,
            child_ref=to_ref,
            changed_at=changed_at,
            write_audit=write_audit,
        )
    if existing is not None:
        if cleared_unassigned:
            touch_objects_for_refs(session, [to_ref], changed_at)
        session.flush()
        return {"from_ref": from_ref, "relation_type": relation_type, "to_ref": to_ref}
    session.add(
        Relationship(
            from_ref=from_ref,
            relation_type=relation_type,
            to_ref=to_ref,
            metadata_json=metadata_json,
        )
    )
    if write_audit:
        _write_audit(
            session,
            None,
            audit_action,
            {
                "from_ref": from_ref,
                "relation_type": relation_type,
                "to_ref": to_ref,
            },
            actor=audit_actor,
        )
    if touch_revisions:
        touch_objects_for_refs(session, [from_ref, to_ref], changed_at)
    session.flush()
    return {"from_ref": from_ref, "relation_type": relation_type, "to_ref": to_ref}


def _clear_explicit_unassigned_state(
    session: Session,
    *,
    child_ref: str,
    changed_at: datetime,
    write_audit: bool = True,
) -> bool:
    _, child_id = child_ref.split(":", 1)
    row = session.get(CatalogObject, child_id)
    if row is None:
        return False
    data = json.loads(row.data_json)
    if not is_explicitly_unassigned(data):
        return False
    if has_legacy_pin(session, row):
        raise RelationshipIntegrityError(
            "interface_normalization_required",
            "Review and apply blockwart-db interfaces before assigning a placement",
        )
    data.pop("placement", None)
    row.data_json = json.dumps(data, sort_keys=True)
    row.updated_at = changed_at
    if write_audit:
        _write_audit(
            session,
            child_id,
            "placement_assign",
            {"child_ref": child_ref},
        )
    return True


def delete_relationship(
    session: Session,
    relationship_id: int,
    *,
    audit_action: str = "relationship_delete",
    audit_actor: str = "system",
    enforce_owner_coverage: bool = True,
    write_audit: bool = True,
    touch_revisions: bool = True,
) -> bool:
    row = session.get(Relationship, relationship_id)
    if row is None:
        return False
    previously_covered_ids = (
        owner_grant_covered_object_ids(session)
        if (
            enforce_owner_coverage
            and row.relation_type in AUTHORITY_RELATION_TYPES
        )
        else set()
    )
    from_ref = row.from_ref
    relation_type = row.relation_type
    to_ref = row.to_ref
    session.delete(row)
    if touch_revisions:
        touch_objects_for_refs(session, [from_ref, to_ref], _now())
    if write_audit:
        _write_audit(
            session,
            None,
            audit_action,
            {
                "from_ref": from_ref,
                "relation_type": relation_type,
                "to_ref": to_ref,
            },
            actor=audit_actor,
        )
    session.flush()
    if previously_covered_ids:
        ensure_owner_coverage_preserved(
            session,
            previously_covered_ids=previously_covered_ids,
        )
    return True


def _validate_placement_relationship(
    session: Session,
    *,
    parent_ref: str,
    child_ref: str,
) -> None:
    existing_parent = session.scalar(
        select(Relationship).where(
            Relationship.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE,
            Relationship.to_ref == child_ref,
            Relationship.from_ref != parent_ref,
        )
    )
    if existing_parent is not None:
        raise PlacementParentConflict(child_ref, existing_parent.from_ref)


@dataclass(frozen=True, slots=True)
class ObjectUpsertPlan:
    """The complete read-only decision of one canonical catalog object write.

    Planning resolves the existing row, every shared schema, reference,
    integrity, kind, placement, and lifecycle rule, the normalized target
    record, and the canonical no-op answer without touching the database.
    Applying the plan performs the only mutation. Preview uses planning alone;
    the real write plans and applies inside its own transaction.
    """

    payload: CatalogObjectIn
    row: CatalogObject | None
    data_json: str
    provenance_json: str
    target_state: AssetState | None
    target_status: str
    expected_revision: int | None
    unchanged: bool
    action: str
    audit_details: dict[str, object]


def _edited_provenance(
    row: CatalogObject,
    payload: CatalogObjectIn,
    target_state: AssetState | None,
    old_data: dict,
) -> CatalogProvenance:
    """Apply the same documentation policy to preview and write, never to imports."""
    previous, valid = load_provenance(row.provenance_json)
    if not valid:
        # A full repair supplies its own header; never reuse an invalid one.
        return payload.provenance
    before, after = old_data, payload.data
    if row.kind == payload.kind == "credential_reference":
        # Protected content is not metadata. Its equality must not be observable.
        before = {k: v for k, v in before.items() if k != "reference"}
        after = {k: v for k, v in after.items() if k != "reference"}
    material = (
        row.kind != payload.kind
        or (
            row.lifecycle != target_state.lifecycle
            if target_state is not None
            else row.status != payload.status
        )
        or json.dumps(before, sort_keys=True) != json.dumps(after, sort_keys=True)
    )
    edited = (
        material
        or row.label != payload.label
        or row.summary != payload.summary
        or (target_state is not None and row.health != target_state.health)
    )
    if "provenance" in payload.model_fields_set:
        header = payload.provenance
    elif row.kind != payload.kind or (material and previous.source_type == "discovery"):
        # A discovered inventory cannot attest to a manually replaced fact.
        header = manual_provenance()
    else:
        header = previous
    source_changed = (header.source_type, header.source_ref) != (
        previous.source_type, previous.source_ref,
    )
    if (material or source_changed) and header.verified_at == previous.verified_at:
        header = header.model_copy(update={"verified_at": None})
    if edited:
        header = header.model_copy(update={"manual_override": True})
    return header


def plan_object_upsert(
    session: Session,
    payload: CatalogObjectIn,
    *,
    known_object_kinds: Mapping[str, str] | None = None,
    expected_revision: int | None = None,
    allow_corrupt_repair: bool = False,
    object_edit: bool = False,
) -> ObjectUpsertPlan:
    """Resolve one canonical object write without mutating any state.

    Every rejection raised here is raised at the same stage, with the same
    type and canonical path, as the applied write, because the applied write
    runs exactly this function first.
    """
    row = session.get(CatalogObject, payload.id)
    referenced = _typed_reference_object_ids(iter_typed_reference_strings(payload.data))
    object_kinds = dict(session.execute(
        select(CatalogObject.id, CatalogObject.kind).where(CatalogObject.id.in_(referenced))
    ).all()) if referenced else {}
    if known_object_kinds is not None:
        object_kinds.update(known_object_kinds)
    object_kinds[payload.id] = payload.kind
    validate_data_references(
        payload.data,
        object_kinds,
        object_id=payload.id,
    )
    if payload.kind == "decision":
        validate_decision_integrity(
            session.scalars(
                select(CatalogObject).where(CatalogObject.kind == "decision")
            ).all(),
            object_id=payload.id,
            data=payload.data,
        )
    if payload.kind == "runbook":
        validate_runbook_integrity(
            session.scalars(
                select(CatalogObject).where(CatalogObject.kind == "runbook")
            ).all(),
            object_id=payload.id,
            data=payload.data,
        )
    if row is not None and row.kind != payload.kind:
        ensure_kind_change_allowed(session, row, payload.kind)
    if row is not None:
        ensure_projected_relationship_endpoints_valid(session, row, payload)
    current_state = (
        state_from_record(
            kind=row.kind,
            status=row.status,
            lifecycle=row.lifecycle,
            health=row.health,
        )
        if row is not None
        else None
    )
    target_state = resolve_asset_state(
        kind=payload.kind,
        status=payload.status,
        lifecycle=payload.lifecycle,
        health=payload.health,
        current=current_state,
    )
    target_status = target_state.status if target_state is not None else payload.status
    stored = load_catalog_data(row.id, row.data_json) if row is not None else None
    if object_edit and row is not None and stored is not None and stored.record_state == "valid":
        header = _edited_provenance(row, payload, target_state, stored.data)
        payload = payload.model_copy(update={"provenance": header})
    data_json = json.dumps(payload.data, sort_keys=True)
    provenance_json = dump_provenance(payload.provenance)
    if row is not None and expected_revision is not None and row.revision != expected_revision:
        raise RevisionConflict("catalog object revision does not match")
    unchanged = row is not None and _object_matches_target(
        row,
        payload,
        data_json,
        provenance_json,
        target_state=target_state,
        target_status=target_status,
    )
    if row is None:
        action = "create"
        audit_details: dict[str, object] = {
            "object_ref": f"{payload.kind}:{payload.id}",
        }
    else:
        action = "update"
        assert stored is not None
        if stored.record_state == "corrupt":
            # Imports and other low-level upserts must not become an implicit
            # repair path. Only the ETag-bound object command authorizes this.
            if not allow_corrupt_repair or expected_revision is None:
                raise RelationshipIntegrityError(
                    "corrupt_record", "unreadable data requires an authorized object update",
                )
            audit_details = {
                "object_ref": f"{payload.kind}:{payload.id}",
                "repaired_corrupt_data": True,
                "changes": [{"field": "data", "value_change": False}],
            }
        else:
            audit_details = _update_audit_details(
                row,
                payload,
                data_json,
                provenance_json,
                old_data=stored.data,
                target_state=target_state,
                target_status=target_status,
            )
    return ObjectUpsertPlan(
        payload=payload,
        row=row,
        data_json=data_json,
        provenance_json=provenance_json,
        target_state=target_state,
        target_status=target_status,
        expected_revision=expected_revision,
        unchanged=unchanged,
        action=action,
        audit_details=audit_details,
    )


# The offline source mapping intentionally has no graph columns.
_GRAPH_OBJECT = CatalogObject.__table__.to_metadata(MetaData())
_GRAPH_OBJECT.append_column(Column("graph_type", String))


def has_legacy_pin(session: Session, row: CatalogObject) -> bool:
    if not graph_installed(session):
        return False
    table = _GRAPH_OBJECT
    pin = session.connection().scalar(
        select(table.c.graph_type).where(table.c.instance_id == row.instance_id)
    )
    return pin == f"legacy.v02.{row.kind}"


def validate_batch_supersession(
    session: Session, candidates: Mapping[str, CatalogObjectIn],
) -> None:
    """Check all reviewed Decision and Runbook nodes in the effective batch graph."""
    for kind, error in (("decision", DecisionIntegrityError), ("runbook", RunbookIntegrityError)):
        projected = {key: obj.data for key, obj in candidates.items() if obj.kind == kind}
        if not projected:
            continue
        # Include preserved and unlisted peers, not old versions of any
        # replaced rows (including objects changing away from this kind).
        peers = session.execute(
            select(CatalogObject.id, CatalogObject.kind, CatalogObject.data_json)
            .where(CatalogObject.kind == kind, CatalogObject.id.not_in(candidates))
        )
        validate_projected_supersession(peers, kind=kind, projected=projected, error=error)


def lock_normalization_batch(
    session: Session,
    proposed: Mapping[str, Mapping[str, object]],
    *,
    peer_kind: SupersessionKind | None = None,
) -> dict[str, CatalogObject]:
    """Refresh sources, typed references and supersession peers in one lock order."""
    ids = set(proposed) | _typed_reference_object_ids(iter_typed_reference_strings(proposed))
    targets = CatalogObject.id.in_(ids)
    if peer_kind is not None:
        # Either end can declare an edge, including peers not named by this batch.
        targets |= CatalogObject.kind == peer_kind
    rows = {
        row.id: row
        for row in session.scalars(
            select(CatalogObject)
            .where(targets)
            .order_by(CatalogObject.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    if peer_kind is not None:
        # FOR UPDATE can wait for a seed without seeing peers that seed inserted
        # after the statement snapshot. Recheck membership in a fresh statement.
        locked_ids = {key for key, row in rows.items() if row.kind == peer_kind}
        current_ids = session.scalars(
            select(CatalogObject.id).where(CatalogObject.kind == peer_kind)
        )
        if locked_ids != set(current_ids):
            raise RelationshipIntegrityError(
                "reference_check_incomplete", "supersession peers changed while acquiring locks",
            )
    kinds = {key: row.kind for key, row in rows.items()}
    for object_id, data in proposed.items():
        validate_data_references(data, kinds, object_id=object_id)
    return rows


def normalize_catalog_document(
    session: Session, row: CatalogObject, data_json: str, changed_at: datetime
) -> None:
    """Promote a validated legacy document without modifying unrelated fields."""
    if has_legacy_pin(session, row):
        _write_graph_conversion(
            session, row, kind=row.kind, data_json=data_json, changed_at=changed_at,
            revision=row.revision,
        )
    else:
        row.data_json = data_json
        row.revision += 1
        row.updated_at = changed_at


def convert_graph_object(
    session: Session,
    row: CatalogObject,
    payload: CatalogObjectIn,
    *,
    data_json: str,
    provenance_json: str,
    status: str,
    state: AssetState | None,
    changed_at: datetime,
    expected_revision: int | None = None,
) -> bool:
    """Apply a validated conversion in one revision- and instance-bound write."""
    if row.kind == payload.kind and row.data_json == data_json:
        return False
    if not graph_installed(session):
        return False
    if row.kind == payload.kind and not has_legacy_pin(session, row):
        return False
    _write_graph_conversion(
        session, row, kind=payload.kind, data_json=data_json, changed_at=changed_at,
        revision=row.revision if expected_revision is None else expected_revision,
        label=payload.label, status=status,
        lifecycle=state.lifecycle if state else None, health=state.health if state else None,
        summary=payload.summary, provenance_json=provenance_json,
    )
    return True


def _write_graph_conversion(
    session: Session, row: CatalogObject, *, kind: str, data_json: str,
    changed_at: datetime, revision: int, **attributes: object,
) -> None:
    from blockwart.db.graph_types import node_type_key

    table = _GRAPH_OBJECT
    key = node_type_key(kind, json.loads(data_json))
    if key != f"catalog.{kind}":
        raise ValueError("A conversion requires a current catalog document")
    result = session.execute(
        table.update()
        .where(
            table.c.id == row.id,
            table.c.instance_id == row.instance_id,
            table.c.revision == revision,
        )
        .values(
            kind=kind, graph_type=key, data_json=data_json, **attributes,
            revision=table.c.revision + 1, updated_at=changed_at,
        )
    )
    if result.rowcount != 1:
        raise RevisionConflict("catalog object revision does not match")
    session.expire(row)


def apply_object_upsert(
    session: Session,
    plan: ObjectUpsertPlan,
    *,
    write_audit: bool = True,
) -> CatalogObjectOut:
    """Perform the single mutation an already resolved plan describes."""
    payload = plan.payload
    row = plan.row
    target_state = plan.target_state
    if row is not None and plan.unchanged:
        if plan.expected_revision is not None:
            current_id = session.scalar(
                select(CatalogObject.id)
                .where(
                    CatalogObject.id == payload.id,
                    CatalogObject.revision == plan.expected_revision,
                )
                .with_for_update()
            )
            if current_id is None:
                raise RevisionConflict("catalog object revision does not match")
        return _to_schema(row)
    changed_at = _now()
    if row is None:
        row = CatalogObject(
            id=payload.id,
            kind=payload.kind,
            label=payload.label,
            status=plan.target_status,
            lifecycle=target_state.lifecycle if target_state is not None else None,
            health=target_state.health if target_state is not None else None,
            summary=payload.summary,
            data_json=plan.data_json,
            provenance_json=plan.provenance_json,
            created_at=changed_at,
            updated_at=changed_at,
        )
        session.add(row)
    elif convert_graph_object(
        session, row, payload, data_json=plan.data_json, provenance_json=plan.provenance_json,
        status=plan.target_status, state=target_state, changed_at=changed_at,
        expected_revision=plan.expected_revision,
    ):
        pass  # The conversion already applied the entire plan.
    elif plan.expected_revision is None:
        row.kind = payload.kind
        row.label = payload.label
        row.status = plan.target_status
        row.lifecycle = target_state.lifecycle if target_state is not None else None
        row.health = target_state.health if target_state is not None else None
        row.summary = payload.summary
        row.data_json = plan.data_json
        row.provenance_json = plan.provenance_json
        row.revision += 1
        row.updated_at = changed_at
    else:
        result = session.execute(
            update(CatalogObject)
            .where(
                CatalogObject.id == payload.id,
                CatalogObject.revision == plan.expected_revision,
            )
            .values(
                kind=payload.kind,
                label=payload.label,
                status=plan.target_status,
                lifecycle=target_state.lifecycle if target_state is not None else None,
                health=target_state.health if target_state is not None else None,
                summary=payload.summary,
                data_json=plan.data_json,
                provenance_json=plan.provenance_json,
                revision=CatalogObject.revision + 1,
                updated_at=changed_at,
            )
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise RevisionConflict("catalog object revision does not match")
        session.expire(row)

    if write_audit:
        if plan.action == "create" and graph_installed(session):
            # Assign the generated instance before auditing, even without autoflush.
            session.flush()
        # Bind full values, but persist only the existing bounded display form.
        details = plan.audit_details
        changes = details.get("changes")
        if changes:
            display = [
                {
                    **change,
                    "old": _audit_display_value(change["old"]),
                    "new": _audit_display_value(change["new"]),
                }
                if change.get("value_change") else change
                for change in changes
            ]
            details = {**details, "changes": display}
        add_audit_event(
            session, object_id=payload.id, action=plan.action, actor="system",
            details=details, binding_changes=changes,
        )
    session.flush()
    session.refresh(row)
    return _to_schema(row)


def upsert_object(
    session: Session,
    payload: CatalogObjectIn,
    *,
    known_object_kinds: Mapping[str, str] | None = None,
    expected_revision: int | None = None,
    write_audit: bool = True,
) -> CatalogObjectOut:
    plan = plan_object_upsert(
        session,
        payload,
        known_object_kinds=known_object_kinds,
        expected_revision=expected_revision,
    )
    return apply_object_upsert(session, plan, write_audit=write_audit)


def ensure_projected_relationship_endpoints_valid(
    session: Session,
    row: CatalogObject,
    payload: CatalogObjectIn,
) -> None:
    stored = load_catalog_data(row.id, row.data_json)
    if row.kind == payload.kind and stored.record_state == "valid" and stored.data == payload.data:
        return

    object_refs = tuple(sorted({f"{row.kind}:{row.id}", f"{payload.kind}:{payload.id}"}))
    # With autoflush disabled, the query still returns edges pending deletion.
    deleted = session.deleted
    relationship_rows = [
        relationship
        for relationship in session.scalars(
            select(Relationship)
            .where(
                Relationship.from_ref.in_(object_refs)
                | Relationship.to_ref.in_(object_refs)
            )
            .order_by(
                Relationship.id,
                Relationship.from_ref,
                Relationship.relation_type,
                Relationship.to_ref,
            )
        )
        if relationship not in deleted
    ]
    if not relationship_rows:
        return

    endpoint_ids = {
        reference.split(":", 1)[1]
        for relationship in relationship_rows
        for reference in (relationship.from_ref, relationship.to_ref)
    }
    endpoint_rows = list(
        session.scalars(
            select(CatalogObject)
            .where(CatalogObject.id.in_(sorted(endpoint_ids)))
            .order_by(CatalogObject.id)
        ).all()
    )
    projected_rows: list[CatalogObject | dict[str, object]] = [
        (
            {
                "id": payload.id,
                "kind": payload.kind,
                "data": payload.data,
            }
            if endpoint_row.id == payload.id
            else endpoint_row
        )
        for endpoint_row in endpoint_rows
    ]
    endpoints = _write_endpoint_descriptors(projected_rows)
    try:
        validate_relationship_collection(relationship_rows, endpoints)
    except RelationshipIntegrityError as exc:
        if exc.code != "invalid_relationship_endpoint":
            raise
        # The stored edge can include a peer the object editor cannot discover.
        raise RelationshipIntegrityError(
            exc.code, "object update conflicts with an existing relationship endpoint rule",
        ) from None


def _object_matches_target(
    row: CatalogObject,
    payload: CatalogObjectIn,
    data_json: str,
    provenance_json: str,
    *,
    target_state: AssetState | None,
    target_status: str,
) -> bool:
    return (
        row.kind == payload.kind
        and row.label == payload.label
        and row.status == target_status
        and row.lifecycle == (target_state.lifecycle if target_state is not None else None)
        and row.health == (target_state.health if target_state is not None else None)
        and row.summary == payload.summary
        and row.data_json == data_json
        and row.provenance_json == provenance_json
    )


def _update_audit_details(
    row: CatalogObject,
    payload: CatalogObjectIn,
    data_json: str,
    provenance_json: str,
    *,
    target_state: AssetState | None,
    target_status: str,
    old_data: dict,
) -> dict[str, object]:
    changes: list[dict[str, object]] = []
    current_state = state_from_record(
        kind=row.kind,
        status=row.status,
        lifecycle=row.lifecycle,
        health=row.health,
    )
    if row.kind != payload.kind:
        changes.append(_field_change("kind", row.kind, payload.kind))
    if row.label != payload.label:
        changes.append(_field_change("label", row.label, payload.label))
    if current_state is not None or target_state is not None:
        if (
            current_state is None
            or target_state is None
            or current_state.lifecycle != target_state.lifecycle
        ):
            changes.append(
                _field_change(
                    "lifecycle",
                    current_state.lifecycle if current_state is not None else "",
                    target_state.lifecycle if target_state is not None else "",
                )
            )
        if (
            current_state is None
            or target_state is None
            or current_state.health != target_state.health
        ):
            changes.append(
                _field_change(
                    "health",
                    current_state.health if current_state is not None else "",
                    target_state.health if target_state is not None else "",
                )
            )
    elif _normalize_status(row.status) != _normalize_status(target_status):
        changes.append(
            _field_change("status", _normalize_status(row.status), target_status)
        )
    if (row.summary or "") != (payload.summary or ""):
        changes.append(_field_change("summary", row.summary or "", payload.summary or ""))

    changes.extend(_data_changes(old_data, payload.data))
    if not changes and row.data_json != data_json:
        changes.append({"field": "data", "value_change": False})
    if row.provenance_json != provenance_json:
        changes.append({"field": "provenance", "value_change": False})
    return {
        "object_ref": f"{payload.kind}:{payload.id}",
        "changes": changes,
    }


def _format_log_timestamp(value: datetime | None) -> str:
    return format_rfc3339_utc(value) or ""


def _data_changes(old_data: dict, new_data: dict) -> list[dict[str, object]]:
    return _nested_data_changes(old_data, new_data)


def _nested_data_changes(
    old_value: object,
    new_value: object,
    path: str = "",
) -> list[dict[str, object]]:
    if same_json_value(old_value, new_value):
        return []
    if isinstance(old_value, dict) and new_value is None:
        return _nested_data_changes(old_value, {}, path)
    if old_value is None and isinstance(new_value, dict):
        return _nested_data_changes({}, new_value, path)
    if isinstance(old_value, dict) and isinstance(new_value, dict):
        changes: list[dict[str, object]] = []
        for key in sorted(set(old_value) | set(new_value)):
            child_path = f"{path}.{key}" if path else str(key)
            changes.extend(
                _nested_data_changes(
                    old_value.get(key),
                    new_value.get(key),
                    child_path,
                )
            )
        return changes
    if _is_scalar_audit_value(old_value) and _is_scalar_audit_value(new_value):
        return [
            _field_change(
                path or "data",
                _audit_scalar(old_value),
                _audit_scalar(new_value),
            )
        ]
    return [{"field": path or "data", "value_change": False}]


def _is_scalar_audit_value(value: object) -> bool:
    return value is None or isinstance(value, str | int | float | bool)


def _audit_scalar(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def _field_change(
    field: str,
    old_value: str | None,
    new_value: str | None,
) -> dict[str, object]:
    return {
        "field": field,
        "old": (old_value or "").strip(),
        "new": (new_value or "").strip(),
        "value_change": True,
    }


def _audit_display_value(value: str | None) -> str:
    text = (value or "").strip()
    if len(text) > 80:
        return f"{text[:77]}..."
    return text


def delete_object(
    session: Session,
    object_id: str,
    *,
    write_audit: bool = True,
) -> bool:
    row = session.get(CatalogObject, object_id)
    if row is None:
        return False

    kind = row.kind
    object_ref = f"{kind}:{object_id}"
    _ensure_unreferenced(
        session, object_ref, "delete_referenced_object", f"cannot delete {object_ref}",
    )
    if not write_audit and graph_installed(session):
        session.info["graph_deleted_object"] = session.get_transaction(), object_id, row.instance_id
    session.delete(row)
    if write_audit:
        _write_audit(session, object_id, "delete", {"object_ref": object_ref})
    session.flush()
    return True


def touch_objects_for_refs(session: Session, refs: list[str], changed_at: datetime) -> None:
    object_ids = {
        ref.split(":", 1)[1]
        for ref in refs
        if ":" in ref
    }
    for object_id in object_ids:
        row = session.get(CatalogObject, object_id)
        if row is not None:
            row.revision += 1
            row.updated_at = changed_at


class RevisionConflict(RuntimeError):
    """An optimistic catalog-object revision did not match."""


def relationship_diagnostics(session: Session) -> list[RelationshipDiagnostic]:
    objects = list(session.scalars(select(CatalogObject).order_by(CatalogObject.id)).all())
    relationships = list(
        session.scalars(
            select(Relationship).order_by(
                Relationship.id,
                Relationship.from_ref,
                Relationship.relation_type,
                Relationship.to_ref,
            )
        ).all()
    )
    return diagnose_relationship_integrity(objects, relationships)


def current_object_kinds(session: Session) -> dict[str, str]:
    rows = session.execute(select(CatalogObject.id, CatalogObject.kind)).all()
    return {str(object_id): str(kind) for object_id, kind in rows}


def _write_endpoint_descriptors(
    rows: Iterable[CatalogObject | Mapping[str, object]],
    *,
    validate_catalog_schema_for: Collection[str] | None = None,
) -> dict[str, EndpointDescriptor]:
    # The validated graph may include endpoints the writer cannot discover.
    try:
        return endpoint_descriptor_map(
            rows, validate_catalog_schema_for=validate_catalog_schema_for,
        )
    except RelationshipIntegrityError as exc:
        if exc.code != "invalid_endpoint_data":
            raise
    raise RelationshipIntegrityError(
        "invalid_endpoint_data", "relationship endpoint data is unreadable or invalid",
    )


def current_endpoint_descriptors(
    session: Session,
    *,
    object_ids: Collection[str] | None = None,
    validate_catalog_schema_for: Collection[str] | None = None,
) -> dict[str, EndpointDescriptor]:
    rows = session.scalars(_endpoint_descriptor_rows_statement(object_ids)).all()
    return _write_endpoint_descriptors(
        rows,
        validate_catalog_schema_for=validate_catalog_schema_for,
    )


def relationship_endpoint_descriptors(
    session: Session,
    relationships: Iterable[Relationship | Mapping[str, object]],
    *,
    validate_catalog_schema_for: Iterable[str],
) -> dict[str, EndpointDescriptor]:
    """Load only candidate-collection endpoints and schema-check direct refs."""
    relationship_rows = list(relationships)
    return current_endpoint_descriptors(
        session,
        object_ids=_relationship_endpoint_object_ids(relationship_rows),
        validate_catalog_schema_for=_typed_reference_object_ids(
            validate_catalog_schema_for
        ),
    )


def _endpoint_descriptor_rows_statement(
    object_ids: Collection[str] | None = None,
) -> Select[tuple[CatalogObject]]:
    statement = select(CatalogObject)
    if object_ids is not None:
        statement = statement.where(CatalogObject.id.in_(sorted(set(object_ids))))
    return statement.order_by(CatalogObject.id)


def _typed_reference_object_ids(references: Iterable[str]) -> set[str]:
    object_ids: set[str] = set()
    for reference in references:
        parts = reference.split(":", 1)
        if len(parts) == 2:
            object_ids.add(parts[1])
    return object_ids


def _relationship_endpoint_object_ids(
    relationships: Iterable[Relationship | Mapping[str, object]],
) -> set[str]:
    references = (
        str(
            relationship[field]
            if isinstance(relationship, Mapping)
            else getattr(relationship, field)
        )
        for relationship in relationships
        for field in ("from_ref", "to_ref")
    )
    return _typed_reference_object_ids(references)


def ensure_kind_change_allowed(
    session: Session,
    row: CatalogObject,
    new_kind: str,
) -> None:
    if row.kind == new_kind:
        return
    old_ref = f"{row.kind}:{row.id}"
    _ensure_unreferenced(
        session, old_ref, "kind_change_referenced", f"cannot change {old_ref} to {new_kind}",
    )


_INCOMPLETE_CHECK = "reference check incomplete: unreadable stored data"


def _ensure_unreferenced(session: Session, object_ref: str, code: str, message: str) -> None:
    holders, incomplete = _reference_blockers(session, object_ref)
    if holders:
        detail = f"{len(holders)} typed reference(s) still exist"
        if incomplete:
            detail += f"; {_INCOMPLETE_CHECK}"
        raise RelationshipIntegrityError(code, f"{message}: {detail}")
    if incomplete:
        raise RelationshipIntegrityError("reference_check_incomplete", _INCOMPLETE_CHECK)


def typed_reference_holders(session: Session, object_ref: str) -> list[str]:
    """Only allow binding a fresh ID when all existing references are known."""
    holders, incomplete = _reference_blockers(session, object_ref)
    if incomplete:
        raise RelationshipIntegrityError("reference_check_incomplete", _INCOMPLETE_CHECK)
    return holders


def _pending_reference_rows[T](session: Session, model: type[T]) -> tuple[set[str | int], list[T]]:
    """Match stored rows by their original primary key, not an edited attribute."""
    dirty = [row for row in session.dirty if isinstance(row, model)]
    shadowed = {
        inspect(row).identity[0]
        for row in (*dirty, *session.deleted)
        if isinstance(row, model)
    }
    return shadowed, dirty + [row for row in session.new if isinstance(row, model)]


def _reference_documents(session: Session) -> Iterable[tuple[str, str, str]]:
    """Stream stored documents, overlaying only the current unit of work."""
    replaced, objects = _pending_reference_rows(session, CatalogObject)
    changed_entries, entries = _pending_reference_rows(session, ProjectRecord)

    # Track only instances affected by pending rows, not the entire live catalog.
    pending_owners = {entry.project_instance_id for entry in entries}
    current = {row.instance_id for row in objects if row.instance_id is not None}
    live = current.copy()
    previous = set()
    documents = select(
        CatalogObject.id, CatalogObject.data_json, CatalogObject.instance_id,
    ).order_by(CatalogObject.id)
    for identity, raw, instance in session.execute(documents.execution_options(yield_per=256)):
        if identity in replaced:
            previous.add(instance)
            continue
        if instance in pending_owners:
            live.add(instance)
        yield "catalog_object", identity, raw
    for row in objects:
        yield "catalog_object", row.id, row.data_json

    records = select(ProjectRecord.id, ProjectRecord.data_json, ProjectRecord.project_instance_id)
    workspace = records.join(
        CatalogObject, CatalogObject.instance_id == ProjectRecord.project_instance_id,
    )
    for identity, raw, instance in session.execute(workspace.execution_options(yield_per=256)):
        if identity not in changed_entries and (instance not in previous or instance in live):
            yield "project_record", identity, raw

    # An explicitly assigned new instance can also make stored entries live.
    for batch in batched(current - previous, 256):
        added = records.where(ProjectRecord.project_instance_id.in_(batch))
        for identity, raw, _ in session.execute(added.execution_options(yield_per=256)):
            if identity not in changed_entries:
                yield "project_record", identity, raw
    for entry in entries:
        if entry.project_instance_id in live:
            yield "project_record", entry.id, entry.data_json


def _reference_blockers(session: Session, object_ref: str) -> tuple[list[str], bool]:
    """Separate confirmed holders from uncertainty without exposing broken rows."""
    with session.no_autoflush:
        replaced, relationships = _pending_reference_rows(session, Relationship)
        matches = select(Relationship.id).where(
            (Relationship.from_ref == object_ref) | (Relationship.to_ref == object_ref)
        ).order_by(Relationship.id)
        holders = [
            f"relationship:{identity}"
            for identity in session.scalars(matches.execution_options(yield_per=256))
            if identity not in replaced
        ]
        for row in relationships:
            if object_ref in (row.from_ref, row.to_ref):
                holders.append(f"relationship:{row.id if row.id is not None else 'pending'}")

        # A substring filter cannot prove absence in broken or escaped JSON.
        incomplete = False
        for source, identity, raw in _reference_documents(session):
            record = load_catalog_data(identity, raw)
            if record.record_state == "corrupt":
                incomplete = True
                continue
            if object_ref in iter_typed_reference_strings(record.data):
                holders.append(f"{source}:{identity}")
        return holders, incomplete
