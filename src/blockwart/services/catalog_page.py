"""Bounded input rows for known identities and unfiltered catalog pages."""

import json
from collections.abc import Collection

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from blockwart.domain.auth import ObjectVisibility, Permission
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE
from blockwart.domain.search import EMPTY_SEARCH, SearchQuery, normalize_search_text
from blockwart.models import CatalogObject, Relationship
from blockwart.services.pagination import (
    CursorPage,
    InvalidCursor,
    SortDirection,
    decode_page_cursor,
    encode_page_cursor,
)
from blockwart.services.read_access import ReadAccess


def id_page(
    session: Session,
    access: ReadAccess,
    *,
    resource: str,
    direction: SortDirection,
    limit: int,
    cursor: str | None,
    include_total: bool,
) -> CursorPage[str] | None:
    """Apply the exact snapshot before LIMIT, including discover-only stubs."""
    ids = access.policy.authorized_ids(Permission.DISCOVER) | access.policy.authorized_ids(
        Permission.READ
    )
    # Canonical IDs are lowercase ASCII. Preserve the full resolver's Python
    # casefold order for legacy data outside that domain.
    if any(not key.isascii() or key != key.casefold() for key in ids):
        return None
    options = dict(
        resource=resource,
        sort="id",
        direction=direction,
        query={"access": access.cursor_scope, **EMPTY_SEARCH.cursor_fields()},
    )
    position = decode_page_cursor(cursor, **options)
    key = CatalogObject.id.collate("C")
    # Keep even a large global policy within a single bind parameter.
    payload = json.dumps(list(ids), separators=(",", ":"))
    visible = select(func.json_array_elements_text(payload))
    permitted = CatalogObject.id.in_(visible)
    total = (
        session.scalar(select(func.count()).select_from(CatalogObject).where(permitted))
        if include_total
        else None
    )
    statement = select(CatalogObject.id).where(permitted)
    if position is not None:
        primary, tie_breaker = position
        if primary != tie_breaker or not primary.isascii() or "\x00" in primary:
            raise InvalidCursor("Invalid object ID position")
        statement = statement.where(key > primary if direction == "asc" else key < primary)
    order = key.asc() if direction == "asc" else key.desc()
    window = session.scalars(statement.order_by(order).limit(limit + 1)).all()
    items = list(window[:limit])
    next_cursor = None
    if len(window) > limit and items:
        next_cursor = encode_page_cursor(**options, primary=items[-1], tie_breaker=items[-1])
    return CursorPage(items=items, next_cursor=next_cursor, total=total)


def exact_reference_ids(session: Session, access: ReadAccess, search: SearchQuery) -> list[str]:
    """Resolve visible identities before fetching any documents, edges or observations."""
    term = search.term
    if term is None:
        return []
    # Compare against the existing policy snapshot, not another catalog scan.
    # Normalizing both sides also preserves matches on noncanonical legacy IDs.
    visible = access.policy.authorized_ids(Permission.DISCOVER) | access.policy.authorized_ids(
        Permission.READ
    )
    keys = {term, term.partition(":")[2].strip()}
    candidates = [key for key in visible if normalize_search_text(key) in keys]
    if not candidates:
        return []
    statement = select(CatalogObject.id, CatalogObject.kind).where(CatalogObject.id.in_(candidates))
    if search.kind:
        statement = statement.where(CatalogObject.kind == search.kind)
    return [
        key for key, kind in session.execute(statement)
        if term in (normalize_search_text(key), normalize_search_text(f"{kind}:{key}"))
    ]


def catalog_neighborhood(
    session: Session, access: ReadAccess, ids: Collection[str], *, context: bool
) -> tuple[list[CatalogObject], list[Relationship]]:
    """Load direct context edges and at most two canonical placement levels."""
    requested = {key for key in ids if access.policy.visibility_for(key) != ObjectVisibility.NONE}
    return _load_neighborhood(session, requested, context=context)


def _load_neighborhood(
    session: Session, requested: set[str], *, context: bool
) -> tuple[list[CatalogObject], list[Relationship]]:
    """Canonical placement input; callers must apply their own visibility policy."""
    ref = CatalogObject.kind + ":" + CatalogObject.id
    roots = select(ref).where(CatalogObject.id.in_(requested))
    hosts = Relationship.relation_type == CANONICAL_PLACEMENT_RELATION_TYPE
    parents = select(Relationship.from_ref).where(hosts, Relationship.to_ref.in_(roots))
    # A service may inherit network fields through a system from its host.
    incoming = Relationship.to_ref.in_(roots)
    direct = or_(incoming, Relationship.from_ref.in_(roots)) if context else and_(hosts, incoming)
    edges = list(
        session.scalars(
            select(Relationship)
            .where(or_(direct, and_(hosts, Relationship.to_ref.in_(parents))))
            .order_by(Relationship.relation_type, Relationship.from_ref, Relationship.to_ref)
        )
    )
    neighbors = set(requested)
    for edge in edges:
        for endpoint in (edge.from_ref, edge.to_ref):
            neighbors.add(endpoint.partition(":")[2])
    objects = []
    keys = sorted(neighbors)
    for start in range(0, len(keys), 500):
        objects.extend(
            session.scalars(
                select(CatalogObject).where(CatalogObject.id.in_(keys[start : start + 500]))
            )
        )
    return objects, edges
