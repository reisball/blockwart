"""Plan against the pre-change policy and validate one final graph before mutation."""

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.auth import Permission
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE, is_explicitly_unassigned
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    canonical_relationship_metadata_json,
    relationship_metadata,
    validate_relationship_collection,
)
from blockwart.models import CatalogObject, Relationship
from blockwart.schemas.relationship_batch import (
    MAX_RESULT_BYTES,
    Outcome,
    RelationshipBatchIn,
    RelationshipBatchOut,
    Revision,
)
from blockwart.services.catalog import (
    _clear_explicit_unassigned_state,
    has_legacy_pin,
    relationship_endpoint_descriptors,
    touch_objects_for_refs,
)
from blockwart.services.command_support import (
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    WriteContext,
    _change,
    _now,
    _write_command_audit,
    refresh_write_context,
    revision_etag,
)
from blockwart.services.grant_reach import AUTHORITY_RELATION_TYPES
from blockwart.services.relationship_commands import (
    _relationship_command_objects,
    _require_authority_relationship,
)


def relationship_batch(
    session: Session, context: WriteContext, payload: RelationshipBatchIn
) -> RelationshipBatchOut:
    refs = {r for o in payload.operations for r in (o.from_ref, o.to_ref)}
    ids = {r.partition(":")[2] for r in refs}
    if any(
        o.object_id not in {o.from_ref.partition(":")[2], o.to_ref.partition(":")[2]}
        for o in payload.operations
    ):
        raise CommandConflict("Each edit must target an endpoint")
    # Same principal, owner, placement and actor-grant locks as a single command;
    # then all endpoints in one order regardless of the caller's operation order.
    context = refresh_write_context(session, context, object_id=min(ids))
    rows = {
        r.id: r
        for r in session.scalars(
            select(CatalogObject)
            .where(CatalogObject.id.in_(ids))
            .order_by(CatalogObject.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    # The complete preview exposes both ETags and prior metadata. Never expose
    # either through a discover-only peer, including in an error or digest.
    if refs != {f"{r.kind}:{r.id}" for r in rows.values()} or not all(
        context.policy.can(Permission.READ, key) for key in ids
    ):
        raise CommandNotFound("relationship endpoint not found")
    for op in payload.operations:
        _relationship_command_objects(
            session,
            context,
            object_id=op.object_id,
            expected_revision=rows[op.object_id].revision,
            from_ref=op.from_ref,
            relation_type=op.relation_type,
            to_ref=op.to_ref,
        )
        if op.relation_type in AUTHORITY_RELATION_TYPES:
            _require_authority_relationship(
                session,
                context,
                from_ref=op.from_ref,
                relation_type=op.relation_type,
                to_ref=op.to_ref,
                attaching=True,
            )
    try:
        return _plan_and_apply(session, context, payload, rows, refs)
    except RelationshipIntegrityError as exc:
        # Graph diagnostics may refer to other, invisible edges.
        raise CommandConflict("Invalid resulting relationship graph") from exc


def _plan_and_apply(
    session: Session,
    context: WriteContext,
    payload: RelationshipBatchIn,
    rows: dict[str, CatalogObject],
    refs: set[str],
) -> RelationshipBatchOut:
    edges = list(
        session.scalars(
            select(Relationship).order_by(Relationship.id).execution_options(populate_existing=True)
        )
    )
    existing = {(e.from_ref, e.relation_type, e.to_ref): e for e in edges}
    replacements = {}
    outcomes = []
    touched = set()
    for op in payload.operations:
        key = (op.from_ref, op.relation_type, op.to_ref)
        old = existing.get(key)
        previous = (
            None if old is None else relationship_metadata(old, relation_type=op.relation_type)
        )
        encoded = canonical_relationship_metadata_json(op.relation_type, op.metadata)
        changed = previous is None or encoded != canonical_relationship_metadata_json(
            op.relation_type, previous
        )
        clear = False
        if changed:
            touched.update((op.from_ref, op.to_ref))
            replacements[key] = {
                "from_ref": op.from_ref,
                "relation_type": op.relation_type,
                "to_ref": op.to_ref,
                "metadata_json": encoded,
            }
            if old is None and op.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE:
                child = rows[op.to_ref.partition(":")[2]]
                clear = is_explicitly_unassigned(json.loads(child.data_json))
                if clear and has_legacy_pin(session, child):
                    raise CommandConflict("Normalize legacy interfaces before placement")
        outcomes.append(
            Outcome(
                operation=op,
                previous_metadata=previous,
                clears_unassigned=clear,
                outcome="add" if old is None else "replace" if changed else "noop",
            )
        )

    final = [e for e in edges if (e.from_ref, e.relation_type, e.to_ref) not in replacements]
    final.extend(replacements.values())
    validate_relationship_collection(
        final, relationship_endpoint_descriptors(session, final, validate_catalog_schema_for=refs)
    )
    revisions = {
        k: Revision(
            before=revision_etag(v.revision),
            after=revision_etag(v.revision + int(f"{v.kind}:{k}" in touched)),
        )
        for k, v in rows.items()
    }
    plan = {
        "version": 1,
        "actor": context.principal.id,
        "instances": {k: r.instance_id for k, r in rows.items()},
        "revisions": {k: v.model_dump() for k, v in revisions.items()},
        "outcomes": [o.model_dump() for o in outcomes],
    }
    digest = hashlib.sha256(
        json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    if payload.action == "apply" and payload.preview_digest != digest:
        raise CommandPreconditionFailed("Relationship preview changed; read and preview again")
    result = RelationshipBatchOut(
        action=payload.action, preview_digest=digest, outcomes=outcomes, revisions=revisions
    )
    if len(json.dumps(result.model_dump(), separators=(",", ":")).encode()) > MAX_RESULT_BYTES:
        raise CommandConflict("Relationship result too large; preview fewer or smaller edits")
    if payload.action == "preview" or not touched:
        return result

    # Stage everything before flushing, including child placement and revision
    # in the same UPDATE. One revision per changed endpoint, not per edge.
    now = _now()
    before = {k: r.revision for k, r in rows.items()}
    with session.no_autoflush:
        for key, fields in replacements.items():
            if key in existing:
                existing[key].metadata_json = fields["metadata_json"]
            else:
                session.add(Relationship(**fields))
        for item in outcomes:
            if item.clears_unassigned:
                _clear_explicit_unassigned_state(
                    session, child_ref=item.operation.to_ref, changed_at=now, write_audit=False
                )
        touch_objects_for_refs(session, sorted(touched), now)
    session.flush()
    for index, item in enumerate(outcomes):
        if item.outcome == "noop":
            continue
        op = item.operation
        target = rows[op.object_id]
        peer = rows[
            (op.to_ref if op.from_ref == f"{target.kind}:{target.id}" else op.from_ref).partition(
                ":"
            )[2]
        ]
        edge = op.model_dump(exclude={"object_id"})
        _write_command_audit(
            session,
            context,
            object_id=target.id,
            action="relationship_create"
            if item.outcome == "add"
            else "relationship_metadata_replace",
            old_revision=before[target.id],
            new_revision=target.revision,
            before=None
            if item.previous_metadata is None
            else {**edge, "metadata": item.previous_metadata},
            after=edge,
            changes=[_change("placement.state", "unassigned", "assigned")]
            if item.clears_unassigned
            else [],
            extra={
                **edge,
                "affected_revisions": {peer.id: peer.revision},
                "batch_digest": digest,
                "operation_index": index,
            },
        )
    return result
