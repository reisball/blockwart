from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from blockwart.db.graph_history import graph_installed
from blockwart.domain.audit_projection import MAX_AUDIT_EVENT_ID, AuditProjection
from blockwart.domain.auth import ObjectVisibility, Permission
from blockwart.domain.relationships import relationship_metadata
from blockwart.models import AuditEvent, CatalogObject, Relationship
from blockwart.schemas.v1 import SortDirection, V1AuditPartOut, V1AuditSummaryPageOut
from blockwart.services.audit import audit_page_visibility, history_has_reference
from blockwart.services.audit_projection import audit_event_part, audit_summaries
from blockwart.services.catalog import audit_event_from_row, audit_events_statement
from blockwart.services.graph import visible_relationship_statement
from blockwart.services.pagination import InvalidCursor, decode_page_cursor, encode_page_cursor
from blockwart.services.queries import (
    AuditEventReadModel,
    DeviceGraphReadModel,
    NetworkTopologyReadModel,
    RelationshipReadModel,
    TopologyReadModel,
    project_audit_details,
    query_catalog_topology,
    query_device_graph,
    query_network_topology,
)
from blockwart.services.read_access import ReadAccess


@dataclass(frozen=True, slots=True)
class DeviceGraphResource:
    object_ref: str
    graph: DeviceGraphReadModel


@dataclass(frozen=True, slots=True)
class NetworkTopologyResource:
    object_ref: str
    topology: NetworkTopologyReadModel


@dataclass(frozen=True, slots=True)
class RelationshipPage:
    items: list[RelationshipReadModel]
    next_cursor: str | None
    total: int | None


@dataclass(frozen=True, slots=True)
class AuditPage:
    items: list[AuditEventReadModel]
    next_cursor: str | None
    total: int | None


@dataclass(frozen=True, slots=True)
class TopologyResource:
    object_ref: str
    topology: TopologyReadModel


def _page_window(session, statement, keys, position, direction, limit, include_total):
    total = (
        session.scalar(select(func.count()).select_from(statement.subquery()))
        if include_total else None
    )
    if position is not None:
        key = tuple_(*keys)
        statement = statement.where(key > position if direction == "asc" else key < position)
    order = [k.asc() if direction == "asc" else k.desc() for k in keys]
    window = session.scalars(statement.order_by(*order).limit(limit + 1)).all()
    return window[:limit], len(window) > limit, total


def query_relationship_page(
    session: Session,
    object_id: str,
    access: ReadAccess,
    *,
    limit: int,
    cursor: str | None,
    direction: SortDirection,
    include_total: bool,
) -> RelationshipPage | None:
    kind = session.scalar(select(CatalogObject.kind).where(CatalogObject.id == object_id))
    if kind is None or access.policy.visibility_for(object_id) == ObjectVisibility.NONE:
        return None
    ref = f"{kind}:{object_id}"
    options = dict(
        resource=f"objects/{object_id}/relationships", sort="relation_type", direction=direction,
        query={"access": access.cursor_scope, "object_id": object_id},
    )
    position = decode_page_cursor(cursor, **options)
    if position is not None:
        relation, pair = position
        if "\0" in relation or pair.count("\0") != 1:
            raise InvalidCursor("Invalid relationship position")
        position = (relation, *pair.split("\0"))
    statement = visible_relationship_statement(session, access, object_ref=ref)
    # Relation names are closed lowercase ASCII. C order on each reference
    # matches the old Python comparison of the NUL-separated pair.
    keys = [column.collate("C") for column in (
        Relationship.relation_type, Relationship.from_ref, Relationship.to_ref
    )]
    rows, more, total = _page_window(
        session, statement, keys, position, direction, limit, include_total
    )
    items = [
        RelationshipReadModel(
            from_ref=row.from_ref, relation_type=row.relation_type,
            to_ref=row.to_ref, metadata=relationship_metadata(row),
        )
        for row in rows
    ]
    next_cursor = None
    if more and rows:
        last = rows[-1]
        next_cursor = encode_page_cursor(
            **options, primary=last.relation_type, tie_breaker=f"{last.from_ref}\0{last.to_ref}"
        )
    return RelationshipPage(items=items, next_cursor=next_cursor, total=total)


def query_audit_page(
    session: Session,
    object_id: str,
    access: ReadAccess,
    *,
    limit: int,
    cursor: str | None,
    direction: SortDirection,
    include_total: bool,
    projection: AuditProjection = "full",
    event_id: int | None = None,
) -> AuditPage | V1AuditSummaryPageOut | V1AuditPartOut | None:
    kind = session.scalar(select(CatalogObject.kind).where(CatalogObject.id == object_id))
    if kind is None or not access.policy.can(Permission.READ, object_id):
        return None
    scope = access.cursor_scope
    query = {"access": scope, "object_id": object_id}
    if projection == "summary":
        query["projection"] = projection
    options = dict(
        resource=f"objects/{object_id}/audit-events", sort="created_at", direction=direction,
        query=query,
    )
    # Part cursors bind to the selected, currently authorized event below.
    position = None if projection == "part" else decode_page_cursor(cursor, **options)
    if position is not None:
        primary, tie = position
        try:
            timestamp = datetime.strptime(primary, "%Y-%m-%dT%H:%M:%S.%fZ")
            last_id = int(tie)
            if tie != f"{last_id:020d}" or not 0 < last_id <= MAX_AUDIT_EVENT_ID:
                raise ValueError
        except ValueError as exc:
            raise InvalidCursor("Invalid audit position") from exc
        position = (timestamp, last_id)
    graph = graph_installed(session)
    statement = audit_events_statement(object_id, policy=access.policy, graph=graph).where(
        audit_page_visibility(access.policy, graph=graph)
    )
    if projection == "part":
        row = session.scalar(statement.where(AuditEvent.id == event_id))
        if row is None:
            return None
        rows = [row]
    else:
        rows, more, total = _page_window(
            session, statement, (AuditEvent.created_at, AuditEvent.id), position,
            direction, limit, include_total,
        )
    items = [audit_event_from_row(row, graph=graph) for row in rows]
    metadata_only = projection == "summary"
    was_reference = (
        (metadata_only or not access.policy.can(Permission.READ_REFERENCE_CONTENT, object_id))
        and history_has_reference(session, statement, kind, items, graph=graph)
    )
    project_audit_details(
        items, kind, object_id, access, was_reference=was_reference, metadata_only=metadata_only,
    )
    if projection == "part":
        return audit_event_part(items[0], object_id=object_id, scope=scope, cursor=cursor)
    summaries = audit_summaries(items) if projection == "summary" else None
    if summaries is not None and len(summaries) < len(items):
        # Resume at the last returned event, not the end of the SQL window.
        more = True
        items = items[:len(summaries)]
    next_cursor = None
    if more and items:
        next_cursor = encode_page_cursor(
            **options, primary=items[-1]["created_at"], tie_breaker=f"{items[-1]['id']:020d}"
        )
    if summaries is not None:
        return V1AuditSummaryPageOut(
            items=summaries, next_cursor=next_cursor, total=total, direction=direction,
        )
    return AuditPage(items=items, next_cursor=next_cursor, total=total)


def query_topology_resource(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> TopologyResource | None:
    result = query_catalog_topology(session, object_id, access)
    if result is None:
        return None
    object_ref, topology = result
    return TopologyResource(object_ref=object_ref, topology=topology)


def query_device_graph_resource(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> DeviceGraphResource | None:
    graph = query_device_graph(session, object_id, access)
    if graph is None:
        return None
    return DeviceGraphResource(object_ref=graph["object_ref"], graph=graph)


def query_network_topology_resource(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> NetworkTopologyResource | None:
    topology = query_network_topology(session, object_id, access)
    if topology is None:
        return None
    return NetworkTopologyResource(
        object_ref=topology["object_ref"],
        topology=topology,
    )
