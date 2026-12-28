import json
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.asset_state import resolve_asset_state, state_from_record
from blockwart.domain.decisions import DecisionIntegrityError
from blockwart.domain.provenance import (
    CatalogProvenance,
    dump_provenance,
    load_provenance,
    seed_timestamp,
)
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    canonical_relationship_metadata_json,
    dependency_relationships_from_data,
    endpoint_descriptor_map,
    object_kind_map,
    parse_reference,
    validate_data_references,
    validate_relationship,
    validate_relationship_collection,
)
from blockwart.domain.runbooks import RunbookIntegrityError
from blockwart.domain.supersession import validate_projected_supersession
from blockwart.models import CatalogObject, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import (
    convert_graph_object,
    create_relationship,
    ensure_kind_change_allowed,
    ensure_projected_relationship_endpoints_valid,
)
from blockwart.services.ownership import (
    assign_initial_owner,
    ensure_objects_directly_owned,
    resolve_owner_principal,
)
from blockwart.services.record_integrity import read_catalog_record_data


@dataclass(frozen=True)
class SeedImportResult:
    objects_imported: int
    relationships_imported: int


def import_seed_file(
    session: Session,
    path: str | Path,
    *,
    owner_principal_id: str | None,
) -> SeedImportResult:
    seed_path = Path(path)
    payload = yaml.safe_load(seed_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Seed file must contain a mapping")
    return import_seed_payload(
        session,
        payload,
        source_ref=str(seed_path),
        owner_principal_id=owner_principal_id,
    )


def import_seed_payload(
    session: Session,
    payload: dict[str, Any],
    *,
    owner_principal_id: str | None,
    source_ref: str | None = None,
) -> SeedImportResult:
    """Import one seed payload; every object it creates is owned by the named owner.

    The owner is an explicit, existing, active principal. It is resolved before
    any write, and each created object receives its direct ``Owner/self``
    grant in this same transaction, so a seed can never commit an ownerless
    object. The seed's own ``owner`` field is descriptive provenance only and
    is never trusted as an authorization identity.
    """
    owner = resolve_owner_principal(
        session,
        owner_principal_id,
        include_owner_coverage_locks=True,
    )
    if payload.get("schema_version") != 1:
        raise ValueError("Unsupported seed schema_version")

    raw_objects = payload.get("objects")
    if not isinstance(raw_objects, list):
        raise ValueError("Seed payload must contain an objects list")

    normalized_objects, dependency_relationships = _normalize_legacy_dependencies(raw_objects)
    provenance = _seed_provenance(payload, source_ref=source_ref)
    objects = [
        _validate_object(raw_object, provenance=provenance)
        for raw_object in normalized_objects
    ]
    object_ids = [obj.id for obj in objects]
    if len(object_ids) != len(set(object_ids)):
        raise ValueError("Seed object ids must be globally unique across kinds")
    raw_relationships = payload.get("relationships", [])
    if not isinstance(raw_relationships, list):
        raise ValueError("Seed relationships must be a list")

    # A late relationship conflict must roll back this batch even when the
    # caller catches the error and continues its surrounding transaction.
    with session.begin_nested():
        return _apply_seed(
            session,
            objects,
            [*raw_relationships, *_deduplicate_relationships(dependency_relationships)],
            owner_id=owner.id,
        )


def _apply_seed(
    session: Session,
    objects: list[CatalogObjectIn],
    raw_relationships: list[Any],
    *,
    owner_id: str,
) -> SeedImportResult:
    requested = {obj.id: obj for obj in objects}
    existing = {
        row.id: row
        for row in session.scalars(
            select(CatalogObject)
            .where(CatalogObject.id.in_(requested))
            .execution_options(populate_existing=True)
        )
    }
    preserved = {key: row for key, row in existing.items() if _preserve_row(row)}
    writes = {key: obj for key, obj in requested.items() if key not in preserved}
    effective = writes | preserved
    kinds = object_kind_map(effective.values())
    for obj in writes.values():
        validate_data_references(obj.data, kinds, object_id=obj.id)
    _validate_supersession(session, writes)
    if raw_relationships:
        # Preserved legacy objects outside these edges need not meet today's
        # write schema. Validate the effective rows for both ends of each edge.
        endpoint_ids = {
            parse_reference(ref, location=field).object_id
            for item in raw_relationships
            if isinstance(item, dict)
            for field in ("from_ref", "to_ref")
            if isinstance(ref := item.get(field), str) and ref
        }
        endpoints = endpoint_descriptor_map(
            effective[key] for key in sorted(endpoint_ids) if key in effective
        )
        relationships = [_validate_relationship(item, endpoints) for item in raw_relationships]
        validate_relationship_collection(relationships, endpoints)
    else:
        relationships = []

    # YAML extension values (e.g. unquoted dates) can pass schema validation
    # but not JSON encoding. Prepare every row before writing the first one.
    try:
        data_by_id = {
            obj.id: json.dumps(obj.data, sort_keys=True, allow_nan=False) for obj in objects
        }
    except TypeError as exc:
        raise ValueError("Seed object data must be JSON serializable") from exc

    imported_objects = 0
    created_ids: list[str] = []
    for obj in objects:
        row = existing.get(obj.id)
        data_json = data_by_id[obj.id]
        provenance_json = dump_provenance(obj.provenance)
        if row is not None:
            if obj.id in preserved:
                _write_seed_audit(
                    session,
                    obj.id,
                    "seed_skip_manual_override",
                    {"object_ref": f"{row.kind}:{row.id}"},
                )
                continue
            if read_catalog_record_data(row).record_state == "corrupt":
                raise RelationshipIntegrityError(
                    "corrupt_record", "unreadable data requires an authorized object update",
                )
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
            kind=obj.kind,
            status=obj.status,
            lifecycle=obj.lifecycle,
            health=obj.health,
            current=current_state,
        )
        target_status = target_state.status if target_state is not None else obj.status
        if row is None:
            session.add(
                CatalogObject(
                    id=obj.id,
                    kind=obj.kind,
                    label=obj.label,
                    status=target_status,
                    lifecycle=target_state.lifecycle if target_state is not None else None,
                    health=target_state.health if target_state is not None else None,
                    summary=obj.summary,
                    data_json=data_json,
                    provenance_json=provenance_json,
                )
            )
            session.flush()
            assign_initial_owner(
                session,
                object_id=obj.id,
                owner_principal_id=owner_id,
                created_by_principal_id=owner_id,
            )
            _write_seed_audit(
                session,
                obj.id,
                "seed_create",
                {
                    "object_ref": f"{obj.kind}:{obj.id}",
                    "initial_owner_principal_id": owner_id,
                },
            )
            created_ids.append(obj.id)
            imported_objects += 1
            continue

        ensure_kind_change_allowed(session, row, obj.kind)
        target_values = (
            obj.kind,
            obj.label,
            target_status,
            target_state.lifecycle if target_state is not None else None,
            target_state.health if target_state is not None else None,
            obj.summary,
            data_json,
            provenance_json,
        )
        current_values = (
            row.kind,
            row.label,
            row.status,
            row.lifecycle,
            row.health,
            row.summary,
            row.data_json,
            row.provenance_json,
        )
        if current_values != target_values:
            ensure_projected_relationship_endpoints_valid(session, row, obj)
            changed_at = datetime.now(UTC).replace(tzinfo=None)
            if not convert_graph_object(
                session, row, obj, data_json=data_json, provenance_json=provenance_json,
                status=target_status, state=target_state, changed_at=changed_at,
            ):
                (
                    row.kind,
                    row.label,
                    row.status,
                    row.lifecycle,
                    row.health,
                    row.summary,
                    row.data_json,
                    row.provenance_json,
                ) = target_values
                row.revision += 1
                row.updated_at = changed_at
        _write_seed_audit(
            session,
            obj.id,
            "seed_update",
            {"object_ref": f"{obj.kind}:{obj.id}"},
        )
        imported_objects += 1

    session.flush()
    inserted_relationships = 0
    for relationship in relationships:
        exists = session.scalar(
            select(Relationship).where(
                Relationship.from_ref == relationship["from_ref"],
                Relationship.relation_type == relationship["relation_type"],
                Relationship.to_ref == relationship["to_ref"],
            )
        )
        # Reconcile the canonical metadata and placement even on replay.
        create_relationship(
            session,
            from_ref=relationship["from_ref"],
            relation_type=relationship["relation_type"],
            to_ref=relationship["to_ref"],
            metadata=relationship["metadata"],
            audit_action="seed_relationship_create",
            audit_actor="seed-import",
        )
        if exists is None:
            inserted_relationships += 1

    session.flush()
    ensure_objects_directly_owned(session, created_ids)
    return SeedImportResult(
        objects_imported=imported_objects,
        relationships_imported=inserted_relationships,
    )


def _write_seed_audit(
    session: Session,
    object_id: str | None,
    action: str,
    details: dict[str, str],
) -> None:
    add_audit_event(
        session,
        object_id=object_id,
        action=action,
        actor="seed-import",
        details=details,
    )


def _validate_object(
    raw_object: Any,
    *,
    provenance: CatalogProvenance,
) -> CatalogObjectIn:
    if not isinstance(raw_object, dict):
        raise ValueError("Seed object must be a mapping")
    return CatalogObjectIn.model_validate(
        {
            **raw_object,
            "provenance": provenance.model_dump(),
        }
    )


def _seed_provenance(
    payload: dict[str, Any],
    *,
    source_ref: str | None,
) -> CatalogProvenance:
    payload_source = payload.get("source")
    effective_source = (
        source_ref
        or (payload_source.strip() if isinstance(payload_source, str) else None)
        or "seed"
    )
    owner = payload.get("owner")
    return CatalogProvenance(
        source_type="import",
        source_ref=effective_source,
        managed_by=owner if isinstance(owner, str) else None,
        observed_at=seed_timestamp(payload.get("updated_at")),
        verified_at=seed_timestamp(payload.get("last_verified")),
        manual_override=False,
    )


def _validate_relationship(
    raw_relationship: Any,
    endpoints,
) -> dict[str, Any]:
    if not isinstance(raw_relationship, dict):
        raise ValueError("Seed relationship must be a mapping")

    from_ref = raw_relationship.get("from_ref")
    relation_type = raw_relationship.get("relation_type")
    to_ref = raw_relationship.get("to_ref")
    if not all(isinstance(value, str) and value for value in (from_ref, relation_type, to_ref)):
        raise ValueError("Seed relationship requires from_ref, relation_type, and to_ref")

    validate_relationship(
        from_ref=from_ref,
        relation_type=relation_type,
        to_ref=to_ref,
        endpoints=endpoints,
    )
    raw_metadata = raw_relationship.get("metadata", {})
    metadata_json = canonical_relationship_metadata_json(relation_type, raw_metadata)
    return {
        "from_ref": from_ref,
        "relation_type": relation_type,
        "to_ref": to_ref,
        "metadata": json.loads(metadata_json),
        "metadata_json": metadata_json,
    }


def _preserve_row(row: CatalogObject) -> bool:
    provenance, valid = load_provenance(row.provenance_json)
    return not valid or provenance.manual_override or provenance.source_type != "import"


def _validate_supersession(session: Session, writes: dict[str, CatalogObjectIn]) -> None:
    for kind, error in (("decision", DecisionIntegrityError), ("runbook", RunbookIntegrityError)):
        projected = {key: obj.data for key, obj in writes.items() if obj.kind == kind}
        if not projected:
            continue
        # Include preserved and unlisted peers, not old versions of any
        # replaced rows (including objects changing away from this kind).
        peers = session.execute(
            select(CatalogObject.id, CatalogObject.kind, CatalogObject.data_json)
            .where(CatalogObject.kind == kind, CatalogObject.id.not_in(writes))
        )
        validate_projected_supersession(peers, kind=kind, projected=projected, error=error)


def _normalize_legacy_dependencies(
    raw_objects: list[Any],
) -> tuple[list[Any], list[dict[str, str]]]:
    normalized_objects: list[Any] = []
    relationships: list[dict[str, str]] = []
    for raw_object in raw_objects:
        if not isinstance(raw_object, dict):
            normalized_objects.append(raw_object)
            continue
        normalized = deepcopy(raw_object)
        data = normalized.get("data")
        object_id = normalized.get("id")
        kind = normalized.get("kind")
        if (
            isinstance(data, dict)
            and isinstance(object_id, str)
            and isinstance(kind, str)
            and "dependencies" in data
        ):
            relationships.extend(
                dependency_relationships_from_data(
                    owner_ref=f"{kind}:{object_id}",
                    data=data,
                )
            )
            data.pop("dependencies", None)
        normalized_objects.append(normalized)
    return normalized_objects, relationships


def _deduplicate_relationships(
    relationships: list[dict[str, str]],
) -> list[dict[str, str]]:
    unique: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for relationship in relationships:
        triplet = (
            relationship["from_ref"],
            relationship["relation_type"],
            relationship["to_ref"],
        )
        if triplet in seen:
            continue
        seen.add(triplet)
        unique.append(relationship)
    return unique
