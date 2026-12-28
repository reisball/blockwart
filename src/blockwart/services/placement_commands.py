"""Preview and replace a single recorded placement; no infrastructure operations."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.auth import GrantScope, Permission, Role
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE as HOSTS
from blockwart.domain.placement import SUPPORTED_PLACEMENT_PAIRS
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    validate_relationship_collection,
)
from blockwart.domain.update_preview import preview_digest
from blockwart.models import CatalogObject, ObjectGrant, Relationship
from blockwart.services.access import (
    LastOwnerError,
    ensure_owner_coverage_preserved,
    grant_scope_object_ids,
    owner_grant_covered_object_ids,
)
from blockwart.services.catalog import relationship_endpoint_descriptors
from blockwart.services.command_support import (
    CommandConflict,
    CommandNotFound,
    CommandPreconditionFailed,
    WriteContext,
    _claim_object_revision,
    _require_permission,
    _resolve_expected_revision,
    _write_command_audit,
    refresh_write_context,
    revision_etag,
)
from blockwart.services.grant_reach import grant_reach_cte
from blockwart.services.policy import active_grant_roots, policy_for_principal
from blockwart.services.relationship_commands import _require_placement_authority


class _Source(NamedTuple):
    object_id: str
    grant_id: int
    anchor: str
    principal: str
    role: str
    scope: str


@dataclass(frozen=True)
class PlacementMovePreview:
    child_ref: str
    current_parent: str
    proposed_parent: str
    etag: str
    removed: dict[tuple[str, str], int]
    added: dict[tuple[str, str], int]
    digest: str


@dataclass(frozen=True)
class _Move:
    preview: PlacementMovePreview
    edge: Relationship
    revisions: dict[str, int]


def _sources(
    session: Session, affected: set[str], *, proposal: tuple[int, str] | None = None,
) -> set[_Source]:
    # The same valid roots, placement and reverse Operations Runbook traversal
    # as policy. No global role substitutes for a real Owner grant.
    roots = active_grant_roots().add_columns(ObjectGrant.principal_id.label("principal_id"))
    reach = grant_reach_cte(roots, name="placement_sources", proposed_parent=proposal)
    rows = session.execute(select(
        reach.c.object_id, reach.c.grant_id, reach.c.anchor_object_id,
        reach.c.principal_id, reach.c.role, reach.c.scope,
    ).where(reach.c.object_id.in_(affected)))
    return {_Source(*row) for row in rows}


def _summary(
    context: WriteContext, object_id: str, changes: set[_Source],
) -> dict[tuple[str, str], int]:
    # Count sources once on the moved child, not once per descendant. Never
    # infer access to grants on either parent from ownership of the child.
    counts = Counter(
        (source.role, source.scope) for source in changes
        if source.object_id == object_id
        and context.policy.can(Permission.MANAGE_ACCESS, source.anchor)
    )
    return dict(sorted(counts.items()))


def _parent(session: Session, context: WriteContext, ref: str) -> CatalogObject:
    kind, _, key = ref.partition(":")
    if context.policy.can(Permission.READ, key):
        row = session.get(CatalogObject, key, populate_existing=True)
        if row is not None and row.kind == kind:
            return row
    raise CommandNotFound("placement parent not found")


def _plan(
    session: Session, context: WriteContext, *, object_id: str, parent_ref: str,
    expected_revision: int | str | None,
) -> _Move:
    child = _require_permission(session, context, object_id=object_id, permission=Permission.WRITE)
    session.refresh(child)
    if child.revision != _resolve_expected_revision(expected_revision):
        raise CommandPreconditionFailed("object revision changed")
    child_ref = f"{child.kind}:{child.id}"
    edge = session.scalar(select(Relationship).where(
        Relationship.relation_type == HOSTS, Relationship.to_ref == child_ref,
    ).execution_options(populate_existing=True))
    if edge is None:
        raise CommandNotFound("placement parent not found")
    old = _parent(session, context, edge.from_ref)
    new = _parent(session, context, parent_ref)
    for ref, attaching in ((edge.from_ref, False), (parent_ref, True)):
        _require_placement_authority(
            session, context, from_ref=ref, to_ref=child_ref, attaching=attaching,
        )
    if old.id == new.id or (old.kind, child.kind) not in SUPPORTED_PLACEMENT_PAIRS:
        raise CommandConflict("invalid placement change")

    # Validate the resulting graph, including concealed edges. The closed
    # host -> system -> service pairs also rule out ancestor cycles.
    candidate = [
        {"from_ref": parent_ref, "relation_type": HOSTS, "to_ref": child_ref,
         "metadata_json": "{}"} if row.id == edge.id else row
        for row in session.scalars(select(Relationship))
    ]
    try:
        validate_relationship_collection(candidate, relationship_endpoint_descriptors(
            session, candidate, validate_catalog_schema_for=(child_ref, parent_ref),
        ))
    except RelationshipIntegrityError as exc:
        raise CommandConflict("invalid placement change") from exc

    affected = grant_scope_object_ids(
        session, object_id=object_id, scope=GrantScope.RESPONSIBILITY,
    )
    before = _sources(session, affected)
    after = _sources(session, affected, proposal=(edge.id, parent_ref))
    if ({s.object_id for s in before if s.role == Role.OWNER}
            - {s.object_id for s in after if s.role == Role.OWNER}):
        raise CommandConflict("placement change would orphan object access")
    revisions = {row.id: row.revision for row in (child, old, new)}
    digest = preview_digest({
        "action": "placement_move", "actor": context.principal.id,
        "policy": context.policy.fingerprint(), "edge": edge.id,
        "child": child_ref, "instance": child.instance_id, "from": edge.from_ref, "to": parent_ref,
        "revisions": revisions, "affected": sorted(affected),
        "before": sorted(before), "after": sorted(after),
    })
    return _Move(
        PlacementMovePreview(
            child_ref, edge.from_ref, parent_ref, revision_etag(child.revision),
            _summary(context, object_id, before - after),
            _summary(context, object_id, after - before), digest,
        ),
        edge, revisions,
    )


def preview_placement_move(
    session: Session, context: WriteContext, *, object_id: str, parent_ref: str,
    expected_revision: int | str | None,
) -> PlacementMovePreview:
    current = replace(context, policy=policy_for_principal(session, context.principal.id))
    return _plan(
        session, current, object_id=object_id, parent_ref=parent_ref,
        expected_revision=expected_revision,
    ).preview


def move_placement(
    session: Session, context: WriteContext, *, object_id: str, parent_ref: str,
    expected_revision: int | str | None, expected_digest: str,
) -> str:
    """Apply in the caller's transaction; return a still-readable detail target."""
    context = refresh_write_context(session, context, object_id=object_id)
    plan = _plan(
        session, context, object_id=object_id, parent_ref=parent_ref,
        expected_revision=expected_revision,
    )
    if plan.preview.digest != expected_digest:
        raise CommandPreconditionFailed("placement preview changed")
    previous = owner_grant_covered_object_ids(session, lock=False)
    revisions = {}
    for key, revision in sorted(plan.revisions.items()):
        revisions[key] = _claim_object_revision(session, object_id=key, expected_revision=revision)
        session.expire(session.get(CatalogObject, key), ["revision", "updated_at"])

    # Graph endpoints are immutable. Flush the deletion before inserting
    # the validated replacement under the unique one-parent constraint.
    # Check Owner coverage on the final state, never in the intermediate gap.
    old_ref = plan.preview.current_parent
    target = plan.preview.child_ref
    session.delete(plan.edge)
    session.flush()
    session.add(Relationship(from_ref=parent_ref, relation_type=HOSTS, to_ref=target))
    session.flush()
    try:
        ensure_owner_coverage_preserved(session, previously_covered_ids=previous)
    except LastOwnerError as exc:
        raise CommandConflict("placement change would orphan object access") from exc
    edge = {"from_ref": parent_ref, "relation_type": HOSTS, "to_ref": target, "metadata": {}}
    _write_command_audit(
        session, context, object_id=object_id, action="placement_move",
        old_revision=plan.revisions[object_id], new_revision=revisions.pop(object_id),
        before={**edge, "from_ref": old_ref}, after=edge, changes=[],
        # Bind both parents as audit participants as well as the child.
        extra={**edge, "parent_ref": old_ref, "affected_revisions": revisions},
    )
    if policy_for_principal(session, context.principal.id).can(Permission.READ, object_id):
        return object_id
    return old_ref.partition(":")[2]
