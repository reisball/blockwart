"""One graph reach contract for policy, scope previews and Owner protection."""
from __future__ import annotations

from sqlalchemy import and_, case, literal, or_, select
from sqlalchemy.orm import aliased

from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE
from blockwart.models import CatalogObject, ObjectGrant, Relationship

OPERATIONS_RUNBOOK_RELATION = "operations_runbook_for"
RESPONSIBILITY_KINDS = ("host", "system", "service")
AUTHORITY_RELATION_TYPES = (CANONICAL_PLACEMENT_RELATION_TYPE, OPERATIONS_RUNBOOK_RELATION)


def valid_owner_grant_condition():
    """Match only Owner grants that the policy accepts for their anchor kind."""
    return and_(
        ObjectGrant.role == Role.OWNER,
        or_(
            ObjectGrant.scope.in_((GrantScope.SELF, GrantScope.SUBTREE)),
            and_(ObjectGrant.scope == GrantScope.RESPONSIBILITY,
                 CatalogObject.kind.in_(RESPONSIBILITY_KINDS)),
        ),
    )


def grant_reach_cte(
    roots, *, name: str, proposed_parent: tuple[int, str] | None = None,
):
    """Traverse only canonical placement and explicit reverse Operations links.

    Roots carry object_id/object_ref/object_kind/scope and optional provenance.
    A Runbook is a terminal: neither arbitrary links nor its data extend ownership.
    Credentials are deliberately absent from this Owner reach.
    """
    child = aliased(CatalogObject)
    child_ref = child.kind + literal(":") + child.id
    reach = roots.cte(name, recursive=True)
    # Preview a single replacement without modifying even a temporary row.
    # This expression only participates in the forward placement traversal.
    parent = Relationship.from_ref
    if proposed_parent is not None:
        edge_id, parent_ref = proposed_parent
        parent = case((Relationship.id == edge_id, parent_ref), else_=parent)
    placement = and_(
        reach.c.scope.in_((GrantScope.SUBTREE, GrantScope.RESPONSIBILITY)),
        Relationship.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE,
        parent == reach.c.object_ref,
        Relationship.to_ref == child_ref,
        or_(
            and_(reach.c.object_kind == "host", child.kind.in_(("system", "service"))),
            and_(reach.c.object_kind == "system", child.kind == "service"),
        ),
    )
    runbook = and_(
        reach.c.scope == GrantScope.RESPONSIBILITY,
        reach.c.object_kind.in_(RESPONSIBILITY_KINDS),
        child.kind == "runbook",
        Relationship.relation_type == OPERATIONS_RUNBOOK_RELATION,
        Relationship.to_ref == reach.c.object_ref,
        Relationship.from_ref == child_ref,
    )
    columns = [
        child.id.label("object_id"), child_ref.label("object_ref"),
        child.kind.label("object_kind"),
    ]
    # Preserve root column order, including all grant provenance columns.
    values = {column.name: column for column in columns}
    descendants = (
        select(*(values.get(column.name, column) for column in reach.c))
        .select_from(reach)
        .join(Relationship, or_(
            and_(parent == reach.c.object_ref,
                 Relationship.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE),
            and_(Relationship.to_ref == reach.c.object_ref,
                 Relationship.relation_type == OPERATIONS_RUNBOOK_RELATION),
        ))
        .join(child, or_(placement, runbook))
    )
    return reach.union(descendants)
