from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cached_property
from types import MappingProxyType
from typing import Any, Literal, NotRequired, TypedDict
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.asset_state import AssetHealth, AssetLifecycle, is_asset_kind
from blockwart.domain.auth import ObjectVisibility, Permission
from blockwart.domain.network_profiles import network_role
from blockwart.domain.network_routes import PATH_RELATION_TYPES, select_routes
from blockwart.domain.placement import PlacementGraph
from blockwart.domain.projects import project_authorized_data
from blockwart.domain.relationships import (
    NETWORK_DEVICE_CATEGORIES,
    relationship_metadata,
)
from blockwart.domain.runbooks import authorized_runbook_data
from blockwart.domain.search import SearchQuery, rank_match
from blockwart.domain.service_components import service_components_view
from blockwart.domain.ui_schema import UI_SCHEMAS
from blockwart.models import CatalogObject, Relationship
from blockwart.schemas.catalog import (
    PUBLIC_OBJECT_KINDS,
    CatalogAssetNode,
    CatalogAssetReadNode,
    CatalogAssetStubNode,
    CatalogObjectOut,
    CatalogObjectReadOut,
    CatalogObjectStubOut,
)
from blockwart.schemas.comments import CommentOut
from blockwart.services.audit import path_endpoint_instances, render_audit_summary_english
from blockwart.services.catalog import (
    get_object,
    list_audit_events_for_object,
    list_objects,
    list_objects_with_instances,
)
from blockwart.services.comments import query_comment_page
from blockwart.services.monitoring import (
    application_collection_paused,
    current_monitoring_settings,
    load_observation_index,
    monitoring_projection,
)
from blockwart.services.network_sites import NetworkSites, network_sites, topology_order
from blockwart.services.read_access import ReadAccess
from blockwart.services.reference_content import (
    REFERENCE_KIND,
    authorized_reference_data,
    reference_audit_details,
    reference_audit_requires_projection,
)
from blockwart.services.release_monitoring import (
    current_release_monitoring_settings,
    load_release_observation_index,
    release_monitoring_projection,
)

PUBLIC_KIND_PRIORITY = {
    kind: index
    for index, kind in enumerate((*PUBLIC_OBJECT_KINDS, "runbook", "project"))
}
UI_VISIBLE_KINDS = frozenset((*PUBLIC_OBJECT_KINDS, "runbook", "project"))


class RelationshipReadModel(TypedDict):
    from_ref: str
    relation_type: str
    to_ref: str
    metadata: dict[str, Any]


class RelatedRelationshipReadModel(RelationshipReadModel):
    other_ref: str
    other_id: str
    other_kind: str
    other_label: str
    other_status: str
    other_data: dict[str, Any]


class RelationshipPortReadModel(TypedDict):
    label: str
    value: str


class TopologyNodeReadModel(TypedDict):
    ref: str
    id: str
    kind: str
    label: str
    visibility: Literal["stub", "detail"]
    capabilities: list[Permission]
    status: NotRequired[str]
    data: NotRequired[dict[str, Any]]
    ports: NotRequired[list[RelationshipPortReadModel]]


class TopologyChainReadModel(TypedDict):
    hosts: list[TopologyNodeReadModel]
    systems: list[TopologyNodeReadModel]
    services: list[TopologyNodeReadModel]


class TopologyReadModel(TypedDict):
    chains: list[TopologyChainReadModel]


class DeviceGraphNodeReadModel(TypedDict):
    ref: str
    id: str
    kind: str
    label: str
    visibility: Literal["stub", "detail"]
    capabilities: list[Permission]
    status: NotRequired[str]
    data: NotRequired[dict[str, Any]]
    manufacturer: NotRequired[str]
    model: NotRequired[str]
    category: NotRequired[str]


class DeviceGraphReadModel(TypedDict):
    object_ref: str
    nodes: list[DeviceGraphNodeReadModel]
    edges: list[RelationshipReadModel]
    upstream_path: list[str]
    downstream_refs: list[str]


class NetworkTopologyNodeReadModel(TypedDict):
    ref: str
    id: str
    kind: str
    label: str
    visibility: Literal["stub", "detail"]
    capabilities: list[Permission]
    status: NotRequired[str]
    data: NotRequired[dict[str, Any]]
    category: NotRequired[str]
    manufacturer: NotRequired[str]
    model: NotRequired[str]
    location: NotRequired[str]


class NetworkTopologyPathReadModel(TypedDict):
    refs: list[str]
    status: Literal["complete", "incomplete"]


class NetworkTopologyReadModel(TypedDict):
    object_ref: str
    nodes: list[NetworkTopologyNodeReadModel]
    edges: list[RelationshipReadModel]
    paths: list[NetworkTopologyPathReadModel]
    resolution: Literal["direct", "inherited"] | None
    resolution_source: Literal["host", "system", "placement_host", "network"] | None
    resolution_source_ref: str | None
    placement_path: list[str]
    status: Literal["complete", "incomplete", "unconnected"]
    truncated: bool


class RelationshipCardReadModel(RelatedRelationshipReadModel):
    left: TopologyNodeReadModel
    right: TopologyNodeReadModel
    current_side: Literal["left", "right"]


class ObjectRelationshipsReadModel(TypedDict):
    relationships: list[RelationshipCardReadModel]
    topology: TopologyReadModel


class ExplorerAssetDetailReadModel(TypedDict):
    ref: str
    id: str
    kind: str
    label: str
    labels: list[str]
    summary: str
    status: str
    lifecycle: str
    health: str
    address: str
    platform: str
    endpoint: str
    updated_at: str
    visibility: Literal["stub", "detail"]
    capabilities: list[Permission]
    category: NotRequired[str]
    project_category: NotRequired[str]
    project_status: NotRequired[str]
    runbook_status: NotRequired[str]
    runbook_risk: NotRequired[str]
    service_components: NotRequired[dict[str, list[dict[str, Any]]]]
    monitoring: NotRequired[dict[str, Any]]


class ExplorerAssetStubReadModel(TypedDict):
    ref: str
    id: str
    kind: str
    label: str
    visibility: Literal["stub"]
    capabilities: list[Permission]


ExplorerAssetReadModel = ExplorerAssetDetailReadModel | ExplorerAssetStubReadModel


class ExplorerSystemBranchReadModel(TypedDict):
    system: ExplorerAssetReadModel
    services: list[ExplorerAssetReadModel]


class ExplorerClusterReadModel(TypedDict):
    host: ExplorerAssetReadModel
    systems: list[ExplorerSystemBranchReadModel]
    direct_services: list[ExplorerAssetReadModel]


class ExplorerStandaloneSystemReadModel(TypedDict):
    system: ExplorerAssetReadModel
    services: list[ExplorerAssetReadModel]


class ExplorerDeviceChainRowReadModel(TypedDict):
    asset: ExplorerAssetReadModel
    depth: int
    parent_ref: str
    metadata: dict[str, Any]


class ExplorerDeviceChainReadModel(TypedDict):
    rows: list[ExplorerDeviceChainRowReadModel]


class ExplorerNetworkPathRowReadModel(TypedDict):
    asset: ExplorerAssetReadModel
    relation_type: str
    metadata: dict[str, Any]


class ExplorerNetworkPathReadModel(TypedDict):
    rows: list[ExplorerNetworkPathRowReadModel]
    status: Literal["complete", "incomplete"]


class ExplorerNetworkPathGroupReadModel(TypedDict):
    anchor: ExplorerAssetReadModel
    paths: list[ExplorerNetworkPathReadModel]
    section: str
    profile: str
    members: list[ExplorerNetworkPathRowReadModel]
    memberships: list[ExplorerNetworkPathRowReadModel]
    downstream: list[ExplorerNetworkPathRowReadModel]
    resolution: Literal["direct", "inherited"] | None
    resolution_source: Literal["host", "system", "placement_host", "network"] | None
    resolution_source_ref: str | None
    status: Literal["complete", "incomplete", "unconnected"]
    truncated: bool


class ExplorerReadModel(TypedDict):
    sites: NotRequired[NetworkSites]
    placement_expanded: list[str]
    network_category_counts: dict[str, int]
    clusters: list[ExplorerClusterReadModel]
    standalone_systems: list[ExplorerStandaloneSystemReadModel]
    standalone_services: list[ExplorerAssetReadModel]
    networks: list[ExplorerAssetReadModel]
    devices: list[ExplorerAssetReadModel]
    projects: list[ExplorerAssetReadModel]
    runbooks: list[ExplorerAssetReadModel]
    credential_references: list[ExplorerAssetReadModel]
    device_chains: list[ExplorerDeviceChainReadModel]
    network_path_groups: list[ExplorerNetworkPathGroupReadModel]
    assets: dict[str, ExplorerAssetReadModel]


class AuditEventReadModel(TypedDict):
    id: int
    action: str
    actor: str
    summary: str
    details: dict[str, Any]
    created_at: str


@dataclass(frozen=True)
class CatalogBrowseReadModel:
    objects: list[CatalogObjectReadOut]
    all_objects: list[CatalogObjectReadOut]
    systems: list[CatalogObjectReadOut]
    relation_targets: list[CatalogObjectReadOut]
    create_parent_instances: dict[str, str]
    display_names: dict[str, str]
    object_counts: Counter[str]
    health_counts: Counter[str]
    total_objects: int
    explorer: ExplorerReadModel
    _relationships: list[RelationshipReadModel] = field(repr=False)

    @property
    def relationship_count(self) -> int:
        """Like the kind counts, count the visible snapshot before filtering."""
        return len(self._relationships)

    @cached_property
    def index_relationships(self) -> dict[str, ObjectRelationshipsReadModel]:
        """Build the optional card index only on demand, from the authorized snapshot."""
        object_map = {f"{obj.kind}:{obj.id}": obj for obj in self.all_objects}
        return _index_relationship_cards(self.objects, self._relationships, object_map)


@dataclass(frozen=True, slots=True)
class CatalogDetailReadModel:
    catalog_object: CatalogObjectReadOut
    all_objects: list[CatalogObjectReadOut]
    object_map: dict[str, CatalogObjectReadOut]
    relationships: list[RelationshipReadModel]
    relationship_groups: dict[str, list[RelatedRelationshipReadModel]]
    relationship_targets: list[CatalogObjectReadOut]
    audit_events: list[AuditEventReadModel]
    recent_comments: list[CommentOut]
    monitoring: dict[str, Any] | None
    release_monitoring: dict[str, Any] | None


def project_catalog_objects(
    objects: Sequence[CatalogObjectOut],
    access: ReadAccess,
) -> list[CatalogObjectReadOut]:
    """Apply the object visibility decision to already loaded canonical rows.

    Callers that also need a canonical, authorization-independent fact of the
    stored row (for example its true placement state before a concealed parent
    truncates the visible path) can load the rows once and pair them with this
    projection instead of querying the catalog twice.
    """
    return [
        projected
        for catalog_object in objects
        if (projected := _project_catalog_object(catalog_object, access)) is not None
    ]


def list_catalog_objects(
    session: Session,
    access: ReadAccess,
    *,
    lifecycle: AssetLifecycle | None = None,
    health: AssetHealth | None = None,
) -> list[CatalogObjectReadOut]:
    """Return the canonical catalog read model used by the JSON API."""
    projected_objects = project_catalog_objects(list_objects(session), access)
    if lifecycle is None and health is None:
        return projected_objects
    return [
        catalog_object
        for catalog_object in projected_objects
        if catalog_object.visibility == ObjectVisibility.DETAIL
        and (lifecycle is None or catalog_object.lifecycle == lifecycle)
        and (health is None or catalog_object.health == health)
    ]


def get_catalog_object(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> CatalogObjectReadOut | None:
    """Return one canonical catalog read model used by the JSON API."""
    if access.policy.visibility_for(object_id) == ObjectVisibility.NONE:
        return None
    obj = get_object(session, object_id)
    return _project_catalog_object(obj, access) if obj is not None else None


def query_catalog_browse(
    session: Session,
    access: ReadAccess,
    *,
    query: str | None = None,
    kind: str | None = None,
    include_references: bool = True,
    include_network_topology: bool = False,
    include_inherited_services: bool = False,
    network_category: str | None = None,
    include_sites: bool = False,
) -> CatalogBrowseReadModel:
    """Build the public catalog explorer model without FastAPI dependencies."""
    objects_snapshot, instances = list_objects_with_instances(session)
    all_objects = sort_for_browse(project_catalog_objects(objects_snapshot, access))
    relation_targets = visible_objects(all_objects)
    # References can be found in the catalog, but are not placement targets
    # or topology nodes. Keep discover-only identities as strict stubs.
    public_objects = list(relation_targets)
    if include_references:
        public_objects.extend(obj for obj in all_objects if obj.kind == REFERENCE_KIND)
    normalized_query = query.strip() if query else ""
    matching_ids = _matching_object_ids(all_objects, normalized_query) if normalized_query else None
    objects = [
        catalog_object
        for catalog_object in public_objects
        if (kind is None or catalog_object.kind == kind)
        and (matching_ids is None or catalog_object.id in matching_ids)
    ]
    systems = [catalog_object for catalog_object in all_objects if catalog_object.kind == "system"]
    relationships = _list_relationships(session, access)
    monitoring_index = build_monitoring_index(session, all_objects)
    object_counts = Counter(catalog_object.kind for catalog_object in public_objects)
    # The rail counts and the state column must agree, so both read the same
    # effective health: monitoring for enabled services, the manual value
    # otherwise, and manual maintenance ahead of either.
    health_counts = Counter(
        _effective_health_value(catalog_object, monitoring_index)
        for catalog_object in public_objects
        if catalog_object.visibility == ObjectVisibility.DETAIL
        and is_asset_kind(catalog_object.kind)
    )
    included_refs = (
        {f"{catalog_object.kind}:{catalog_object.id}" for catalog_object in objects}
        if normalized_query or kind is not None
        else None
    )
    return CatalogBrowseReadModel(
        objects=objects,
        all_objects=all_objects,
        systems=systems,
        relation_targets=relation_targets,
        create_parent_instances={
            obj.id: instances[obj.id]
            for obj in relation_targets
            if Permission.CREATE_CHILD in obj.capabilities
        },
        display_names={
            catalog_object.id: primary_name_value(catalog_object) for catalog_object in all_objects
        },
        object_counts=object_counts,
        health_counts=health_counts,
        total_objects=sum(object_counts.values()),
        _relationships=relationships,
        explorer=build_explorer_read_model(
            public_objects,
            relationships,
            monitoring_index=monitoring_index,
            included_refs=included_refs,
            include_network_topology=include_network_topology,
            include_sites=include_sites,
            site_matches=matching_ids,
            include_inherited_services=include_inherited_services,
            network_category=network_category,
        ),
    )


def build_monitoring_index(
    session: Session,
    objects: list[CatalogObjectReadOut],
    *,
    now: datetime | None = None,
    data_by_id: Mapping[str, Mapping[str, Any]] | None = None,
    include_expiry: bool = False,
) -> dict[str, dict[str, Any]]:
    """Project monitoring for every readable service in one bounded read.

    Observations are loaded once regardless of how many services the caller may
    read, and discover-only stubs are excluded before any projection, so
    monitoring never becomes a hidden-object hint.
    """

    settings = current_monitoring_settings(session)
    collection_paused = application_collection_paused(session)
    readable_service_ids = [
        catalog_object.id
        for catalog_object in objects
        if catalog_object.visibility == ObjectVisibility.DETAIL and catalog_object.kind == "service"
    ]
    observations = load_observation_index(
        session,
        object_ids=readable_service_ids,
    )
    reference = now or datetime.now(UTC)
    index: dict[str, dict[str, Any]] = {}
    for catalog_object in objects:
        if catalog_object.visibility != ObjectVisibility.DETAIL or catalog_object.kind != "service":
            continue
        view = monitoring_projection(
            kind=catalog_object.kind,
            object_id=catalog_object.id,
            data=(data_by_id or {}).get(catalog_object.id, catalog_object.data),
            catalog_health=catalog_object.health,
            observations=observations,
            now=reference,
            collection_paused=collection_paused,
            include_expiry=include_expiry,
            settings=settings,
        )
        if view is not None:
            index[catalog_object.id] = view
    return index


def build_release_monitoring_index(
    session: Session,
    objects: list[CatalogObjectReadOut],
    *,
    now: datetime | None = None,
    data_by_id: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Project release evidence only after full-detail authorization."""

    readable = [
        item
        for item in objects
        if item.visibility == ObjectVisibility.DETAIL and item.kind == "service"
    ]
    ids = [item.id for item in readable]
    rows = {
        row.id: row
        for row in session.scalars(select(CatalogObject).where(CatalogObject.id.in_(ids))).all()
    }
    observations = load_release_observation_index(session, object_ids=ids)
    settings = current_release_monitoring_settings(session)
    reference = now or datetime.now(UTC)
    projected: dict[str, dict[str, Any]] = {}
    for item in readable:
        row = rows.get(item.id)
        if row is None:
            continue
        view = release_monitoring_projection(
            kind=item.kind,
            object_id=item.id,
            object_instance_id=row.instance_id,
            data=dict((data_by_id or {}).get(item.id, item.data)),
            observations=observations,
            now=reference,
            settings=settings,
        )
        if view is not None:
            projected[item.id] = view
    return projected


def _effective_health_value(
    catalog_object: CatalogObjectReadOut,
    monitoring_index: Mapping[str, dict[str, Any]],
) -> str:
    monitoring = monitoring_index.get(catalog_object.id)
    if monitoring is not None:
        return str(monitoring["effective_health"] or "unknown")
    return str(getattr(catalog_object, "health", None) or "unknown")


def _path_history_visible(
    details: object, objects: Mapping[str, CatalogObjectReadOut], instances: Mapping[str, str]
) -> bool:
    if not isinstance(details, Mapping) or details.get("relation_type") not in PATH_RELATION_TYPES:
        return True
    recorded = details.get("path_instances")
    if not isinstance(recorded, Mapping):
        return False
    for key in ("from_ref", "to_ref"):
        ref = details.get(key)
        if not isinstance(ref, str) or ref not in objects:
            return False
        if ref not in instances or recorded.get(ref) != instances[ref]:
            return False
        if objects[ref].visibility != ObjectVisibility.DETAIL:
            return False
    return True


def project_audit_details(
    audit_events, kind: str, object_id: str, access: ReadAccess, *, was_reference: bool = False,
    metadata_only: bool = False,
) -> None:
    """Apply historical redaction; timeline summaries never carry reference content."""
    for event in audit_events:
        if isinstance(event["details"], dict):
            event["details"].pop("path_instances", None)
    if metadata_only or not access.policy.can(Permission.READ_REFERENCE_CONTENT, object_id):
        was_reference = was_reference or any(
            reference_audit_requires_projection(kind, event["details"])
            for event in audit_events
        )
        for event in audit_events:
            if reference_audit_requires_projection(
                kind, event["details"], was_reference=was_reference,
            ):
                event["details"] = reference_audit_details(event["details"])
                event["summary"] = render_audit_summary_english(
                    event["action"], event["details"],
                    legacy_summary="Credential reference changed",
                )


def query_catalog_detail(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> CatalogDetailReadModel | None:
    """Build the object detail model without FastAPI or template dependencies."""
    all_objects = sort_for_browse(list_catalog_objects(session, access))
    catalog_object = next(
        (candidate for candidate in all_objects if candidate.id == object_id),
        None,
    )
    if catalog_object is None:
        return None
    object_map = {f"{candidate.kind}:{candidate.id}": candidate for candidate in all_objects}
    object_ref = f"{catalog_object.kind}:{catalog_object.id}"
    relationships = _list_relationships(session, access, object_ref=object_ref)
    relationship_groups = group_relationships(
        catalog_object,
        relationships,
        object_map,
    )
    audit_events = (
        list_audit_events_for_object(
            session,
            catalog_object.id,
            policy=access.policy,
        )
        if catalog_object.visibility == ObjectVisibility.DETAIL
        else []
    )
    # Relationship history includes both endpoints, old metadata and revision
    # maps. Apply the same visibility as the edge before UI or API pagination.
    path_refs = {
        ref
        for event in audit_events
        if isinstance(details := event["details"], dict)
        and details.get("relation_type") in PATH_RELATION_TYPES
        for key in ("from_ref", "to_ref")
        if isinstance(ref := details.get(key), str) and ref in object_map
    }
    instances = path_endpoint_instances(session, path_refs)
    audit_events = [
        event for event in audit_events
        if _path_history_visible(event["details"], object_map, instances)
    ]
    project_audit_details(audit_events, catalog_object.kind, object_id, access)
    comment_page = (
        query_comment_page(
            session,
            access,
            object_id=object_id,
            limit=5,
            cursor=None,
            include_total=False,
        )
        if catalog_object.visibility == ObjectVisibility.DETAIL
        else None
    )
    return CatalogDetailReadModel(
        catalog_object=catalog_object,
        all_objects=all_objects,
        object_map=object_map,
        relationships=relationships,
        relationship_groups=relationship_groups,
        relationship_targets=[
            candidate
            for candidate in visible_objects(all_objects)
            if candidate.id != catalog_object.id
        ],
        audit_events=[
            {
                "id": int(event["id"]),
                "action": event["action"],
                "actor": event["actor"],
                "summary": event["summary"],
                "details": event["details"],
                "created_at": event["created_at"],
            }
            for event in audit_events
        ],
        recent_comments=comment_page.items if comment_page is not None else [],
        monitoring=build_monitoring_index(
            session, [catalog_object], include_expiry=True
        ).get(object_id),
        release_monitoring=build_release_monitoring_index(session, [catalog_object]).get(object_id),
    )


def query_catalog_topology(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> tuple[str, TopologyReadModel] | None:
    """Return one canonical topology resource without UI dependencies."""
    all_objects = sort_for_browse(list_catalog_objects(session, access))
    catalog_object = next(
        (candidate for candidate in all_objects if candidate.id == object_id),
        None,
    )
    if catalog_object is None:
        return None
    object_map = {f"{candidate.kind}:{candidate.id}": candidate for candidate in all_objects}
    relationships = _list_relationships(session, access)
    object_ref = f"{catalog_object.kind}:{catalog_object.id}"
    return (
        object_ref,
        build_topology_read_model(
            catalog_object,
            relationships,
            object_map,
        ),
    )


def preferred_attachments[T: Mapping[str, Any]](edges: Sequence[T]) -> dict[str, T]:
    """Select the upstream edge for each child before walking roots in display order."""
    def rank(edge: T) -> tuple[bool, str]:
        metadata = edge.get("metadata")
        primary = isinstance(metadata, Mapping) and metadata.get("primary") is True
        return not primary, str(edge["to_ref"])

    chosen: dict[str, T] = {}
    for edge in edges:
        child = str(edge["from_ref"])
        if child not in chosen or rank(edge) < rank(chosen[child]):
            chosen[child] = edge
    return chosen


def query_device_graph(
    session: Session,
    object_id: str,
    access: ReadAccess,
) -> DeviceGraphReadModel | None:
    """Return the bounded ``attached_to`` graph for the requested object.

    Only relationships where the caller can read both endpoints are returned.
    The returned edges form the complete connected component after policy
    projection. ``upstream_path`` follows the primary parent when present and
    otherwise the first stable parent; ``downstream_refs`` contains every
    reachable child. Neighbor data is returned only with ``READ`` visibility.
    """
    all_objects = sort_for_browse(list_catalog_objects(session, access))
    catalog_object = next(
        (candidate for candidate in all_objects if candidate.id == object_id),
        None,
    )
    if catalog_object is None:
        return None
    object_map: dict[str, CatalogObjectReadOut] = {
        f"{candidate.kind}:{candidate.id}": candidate for candidate in all_objects
    }
    relationships = _list_relationships(session, access)
    current_ref = f"{catalog_object.kind}:{catalog_object.id}"
    attached_edges = [
        relationship
        for relationship in relationships
        if relationship["relation_type"] == "attached_to"
    ]

    incident_edges: dict[str, list[RelationshipReadModel]] = {}
    upstream_edges = preferred_attachments(attached_edges)
    incoming_edges: dict[str, list[RelationshipReadModel]] = {}
    for edge in attached_edges:
        incident_edges.setdefault(edge["from_ref"], []).append(edge)
        incident_edges.setdefault(edge["to_ref"], []).append(edge)
        incoming_edges.setdefault(edge["to_ref"], []).append(edge)

    edge_set: dict[tuple[str, str, str], RelationshipReadModel] = {}
    connected_refs = {current_ref}
    pending_refs = [current_ref]
    for pending_ref in pending_refs:
        for edge in incident_edges.get(pending_ref, []):
            edge_set[(edge["from_ref"], edge["relation_type"], edge["to_ref"])] = edge
            neighbor_ref = edge["to_ref"] if edge["from_ref"] == pending_ref else edge["from_ref"]
            if neighbor_ref not in connected_refs:
                connected_refs.add(neighbor_ref)
                pending_refs.append(neighbor_ref)

    upstream_path: list[str] = []
    cursor_ref = current_ref
    seen_upstream = {current_ref}
    while parent_edge := upstream_edges.get(cursor_ref):
        parent_ref = parent_edge["to_ref"]
        if parent_ref in seen_upstream:
            break
        upstream_path.append(parent_ref)
        seen_upstream.add(parent_ref)
        cursor_ref = parent_ref

    downstream_refs: list[str] = []
    seen_downstream = {current_ref}
    pending_downstream = [current_ref]
    for parent_ref in pending_downstream:
        for edge in incoming_edges.get(parent_ref, []):
            child_ref = edge["from_ref"]
            if child_ref in seen_downstream:
                continue
            seen_downstream.add(child_ref)
            downstream_refs.append(child_ref)
            pending_downstream.append(child_ref)

    nodes = [_device_graph_node(ref, object_map.get(ref)) for ref in sorted(connected_refs)]
    return {
        "object_ref": current_ref,
        "nodes": nodes,
        "edges": list(edge_set.values()),
        "upstream_path": upstream_path,
        "downstream_refs": downstream_refs,
    }


def query_network_path(
    session: Session,
    object_id: str,
    access: ReadAccess,
    *,
    destination: str | None = None,
) -> dict[str, Any] | None:
    """Explain documented routes only; physical adjacency never implies transit.

    Resolve after projection so a concealed route cannot affect the longest
    prefix, tie count or membership source. Never walk through discovery stubs.
    """
    if not access.policy.can(Permission.READ, object_id):
        return None
    source = session.get(CatalogObject, object_id)
    if source is None:
        return None
    current = f"{source.kind}:{source.id}"
    memberships = []
    routes = []
    # READ COMMITTED gives each statement its own snapshot. Load the bounded
    # service -> system -> host chain and path edges in one statement so a
    # concurrent batch cannot splice new inherited data onto old direct data.
    hosts = Relationship.relation_type == "hosts"
    parents = select(Relationship.from_ref).where(hosts, Relationship.to_ref == current)
    grandparents = select(Relationship.from_ref).where(hosts, Relationship.to_ref.in_(parents))
    path_edges = session.scalars(
        select(Relationship)
        .where(
            (hosts & ((Relationship.to_ref == current) | Relationship.to_ref.in_(parents)))
            | (
                Relationship.relation_type.in_(PATH_RELATION_TYPES)
                & (
                    (Relationship.from_ref == current)
                    | Relationship.from_ref.in_(parents)
                    | Relationship.from_ref.in_(grandparents)
                )
            )
        )
        .order_by(Relationship.to_ref)
        .execution_options(populate_existing=True)
    )
    by_ref: dict[str, list[Relationship]] = {}
    for edge in path_edges:
        key = edge.to_ref if edge.relation_type == "hosts" else edge.from_ref
        by_ref.setdefault(key, []).append(edge)
    ref = current
    seen = set()
    while ref not in seen:
        seen.add(ref)
        parent = None
        for row in by_ref.get(ref, []):
            if row.relation_type == "hosts":
                parent = row.from_ref
                continue
            if not access.policy.can(Permission.READ, object_id_from_ref(row.to_ref)):
                continue
            if row.relation_type == "member_of":
                memberships.extend(
                    {
                        "source_ref": ref,
                        "network_ref": row.to_ref,
                        "inherited": ref != current,
                        **item,
                    }
                    for item in relationship_metadata(row)["memberships"]
                )
            elif ref == current:
                routes.extend(
                    {"source_ref": ref, "via_ref": row.to_ref, **item}
                    for item in relationship_metadata(row)["routes"]
                )
        if memberships or not parent or not access.policy.can(
            Permission.READ, object_id_from_ref(parent)
        ):
            break
        ref = parent
    status, address, selected = select_routes(routes, destination)
    return {
        "object_ref": current,
        "destination": address,
        "status": status,
        "memberships": memberships,
        "routes": selected,
    }


def query_network_topology(
    session: Session,
    object_id: str,
    access: ReadAccess,
    *,
    max_paths: int = 256,
    max_nodes: int = 512,
) -> NetworkTopologyReadModel | None:
    """Resolve the policy-projected network path for one readable anchor.

    Placement is used only to find the inherited attachment source. Network
    edges have already been filtered by ``_list_relationships`` and therefore
    require ``read`` on both endpoints. A discover-only anchor is concealed.
    """
    all_objects = sort_for_browse(list_catalog_objects(session, access))
    catalog_object = next(
        (candidate for candidate in all_objects if candidate.id == object_id),
        None,
    )
    if catalog_object is None or catalog_object.visibility != ObjectVisibility.DETAIL:
        return None
    object_map = {f"{obj.kind}:{obj.id}": obj for obj in all_objects}
    relationships = _list_relationships(session, access)
    return _build_network_topology(
        catalog_object,
        _network_index(object_map, PlacementGraph(all_objects, relationships), relationships),
        max_paths=max_paths,
        max_nodes=max_nodes,
    )


@dataclass(frozen=True, slots=True)
class _NetworkIndex:
    objects: Mapping[str, CatalogObjectReadOut]
    placement: PlacementGraph
    hosts: Mapping[str, RelationshipReadModel]
    attached: Mapping[str, tuple[RelationshipReadModel, ...]]
    uplinks: Mapping[str, tuple[RelationshipReadModel, ...]]


def _network_index(object_map, placement, relationships) -> _NetworkIndex:
    """Only share visibility-scoped inputs; each traversal owns its limits and trail."""
    hosts = {}
    attached = {}
    uplinks = {}
    for edge in relationships:
        if edge["relation_type"] == "hosts":
            hosts[edge["to_ref"]] = edge
        elif edge["relation_type"] == "attached_to":
            attached.setdefault(edge["from_ref"], []).append(edge)
        elif edge["relation_type"] == "uplinks_to":
            uplinks.setdefault(edge["from_ref"], []).append(edge)

    def ordered(groups):
        return MappingProxyType({
            ref: tuple(sorted(edges, key=_network_edge_sort_key)) for ref, edges in groups.items()
        })

    return _NetworkIndex(
        MappingProxyType(object_map), placement, MappingProxyType(hosts),
        ordered(attached), ordered(uplinks),
    )


def _build_network_topology(
    catalog_object: CatalogObjectReadOut,
    index: _NetworkIndex,
    *,
    max_paths: int,
    max_nodes: int,
) -> NetworkTopologyReadModel:
    if max_paths < 1 or max_nodes < 1:
        raise ValueError("network topology limits must be positive")

    object_map = index.objects
    current_ref = f"{catalog_object.kind}:{catalog_object.id}"
    placement_path = index.placement.parent_path_refs(current_ref)

    (
        resolution,
        resolution_source,
        resolution_source_ref,
        prefix_refs,
        start_edges,
    ) = _network_start(
        catalog_object,
        current_ref=current_ref,
        placement_path=placement_path,
        attached_by_source=index.attached,
        object_map=object_map,
    )
    prefix_truncated = len(prefix_refs) > max_nodes
    if prefix_truncated:
        prefix_refs = prefix_refs[:max_nodes]

    edge_set: dict[tuple[str, str, str], RelationshipReadModel] = {}
    for ref in prefix_refs:
        edge = index.hosts.get(ref)
        if edge and edge["from_ref"] in prefix_refs:
            edge_set[(edge["from_ref"], edge["relation_type"], edge["to_ref"])] = edge

    paths: list[NetworkTopologyPathReadModel] = []
    included_refs = set(prefix_refs)
    truncated = prefix_truncated

    def append_path(refs: list[str], path_status: Literal["complete", "incomplete"]) -> None:
        nonlocal truncated
        if len(paths) >= max_paths:
            truncated = True
            return
        new_refs = [ref for ref in refs if ref not in included_refs]
        if len(included_refs) + len(new_refs) > max_nodes:
            truncated = True
            return
        included_refs.update(new_refs)
        paths.append({"refs": refs, "status": path_status})

    def walk_network(network_ref: str, refs: list[str], trail: set[str]) -> None:
        nonlocal truncated
        if truncated and len(paths) >= max_paths:
            return
        if network_ref not in included_refs:
            if len(included_refs) >= max_nodes:
                truncated = True
                return
            included_refs.add(network_ref)
        if network_ref in trail:
            append_path(refs, "incomplete")
            return
        outgoing = index.uplinks.get(network_ref, ())
        if not outgoing:
            category = _network_category_for_ref(network_ref, object_map)
            append_path(
                refs,
                "complete" if category in {"router", "gateway"} else "incomplete",
            )
            return
        if len(included_refs) >= max_nodes:
            truncated = True
            return
        next_trail = {*trail, network_ref}
        for edge in outgoing:
            if len(paths) >= max_paths:
                truncated = True
                break
            if edge["to_ref"] not in included_refs and len(included_refs) >= max_nodes:
                truncated = True
                break
            key = (edge["from_ref"], edge["relation_type"], edge["to_ref"])
            edge_set[key] = edge
            walk_network(edge["to_ref"], [*refs, edge["to_ref"]], next_trail)

    if not prefix_truncated:
        if resolution_source == "network" and resolution_source_ref is not None:
            included_refs.add(resolution_source_ref)
            walk_network(resolution_source_ref, prefix_refs, set())
        else:
            for edge in start_edges:
                key = (edge["from_ref"], edge["relation_type"], edge["to_ref"])
                edge_set[key] = edge
                walk_network(edge["to_ref"], [*prefix_refs, edge["to_ref"]], set())

    if truncated or any(path["status"] == "incomplete" for path in paths):
        overall_status = "incomplete"
    elif not paths:
        overall_status: Literal["complete", "incomplete", "unconnected"] = "unconnected"
    else:
        overall_status = "complete"

    projected_placement_path = [ref for ref in placement_path if ref in included_refs]
    if resolution_source_ref is not None and resolution_source_ref not in included_refs:
        resolution = None
        resolution_source = None
        resolution_source_ref = None

    return {
        "object_ref": current_ref,
        "nodes": [
            _network_topology_node(ref, object_map.get(ref)) for ref in sorted(included_refs)
        ],
        "edges": sorted(
            (
                edge
                for edge in edge_set.values()
                if edge["from_ref"] in included_refs and edge["to_ref"] in included_refs
            ),
            key=_network_edge_sort_key,
        ),
        "paths": paths,
        "resolution": resolution,
        "resolution_source": resolution_source,
        "resolution_source_ref": resolution_source_ref,
        "placement_path": projected_placement_path,
        "status": overall_status,
        "truncated": truncated,
    }


def _network_start(
    catalog_object: CatalogObjectReadOut,
    *,
    current_ref: str,
    placement_path: list[str],
    attached_by_source: Mapping[str, Sequence[RelationshipReadModel]],
    object_map: Mapping[str, CatalogObjectReadOut],
) -> tuple[
    Literal["direct", "inherited"] | None,
    Literal["host", "system", "placement_host", "network"] | None,
    str | None,
    list[str],
    Sequence[RelationshipReadModel],
]:
    if catalog_object.kind == "network":
        category = _network_category_for_ref(current_ref, object_map)
        if category in NETWORK_DEVICE_CATEGORIES:
            return "direct", "network", current_ref, [current_ref], []
        return None, None, None, [current_ref], []

    host_ref = next(
        (ref for ref in reversed(placement_path) if ref.startswith("host:")),
        None,
    )
    system_ref = next(
        (ref for ref in reversed(placement_path) if ref.startswith("system:")),
        None,
    )

    source_ref: str | None = None
    resolution: Literal["direct", "inherited"] | None = None
    source: Literal["host", "system", "placement_host", "network"] | None = None
    if catalog_object.kind == "host":
        source_ref, resolution, source = current_ref, "direct", "host"
    elif catalog_object.kind == "system":
        if attached_by_source.get(current_ref):
            source_ref, resolution, source = current_ref, "direct", "system"
        elif host_ref is not None:
            source_ref, resolution, source = host_ref, "inherited", "placement_host"
    elif catalog_object.kind == "service":
        if system_ref is not None and attached_by_source.get(system_ref):
            source_ref, resolution, source = system_ref, "inherited", "system"
        elif host_ref is not None:
            source_ref, resolution, source = host_ref, "inherited", "placement_host"

    prefix_refs = [current_ref]
    if source_ref is not None and source_ref != current_ref:
        reverse_placement = list(reversed(placement_path))
        for ref in reverse_placement:
            prefix_refs.append(ref)
            if ref == source_ref:
                break
    return (
        resolution,
        source,
        source_ref,
        prefix_refs,
        attached_by_source.get(source_ref, []) if source_ref is not None else [],
    )


def _network_edge_sort_key(edge: RelationshipReadModel) -> tuple[bool, str, str, str, str]:
    return (
        edge["metadata"].get("primary") is not True,
        edge["from_ref"],
        edge["to_ref"],
        edge["relation_type"],
        json.dumps(edge["metadata"], sort_keys=True, separators=(",", ":")),
    )


def _network_category_for_ref(
    ref: str,
    object_map: Mapping[str, CatalogObjectReadOut],
) -> str | None:
    catalog_object = object_map.get(ref)
    if (
        catalog_object is None
        or catalog_object.visibility != ObjectVisibility.DETAIL
        or catalog_object.kind != "network"
    ):
        return None
    network = catalog_object.data.get("network")
    category = network.get("category") if isinstance(network, Mapping) else None
    return category if isinstance(category, str) else None


def build_topology_read_model(
    catalog_object: CatalogObjectReadOut,
    relationships: list[RelationshipReadModel],
    object_map: dict[str, CatalogObjectReadOut],
) -> TopologyReadModel:
    """Resolve one UI/API-neutral placement topology from the canonical graph."""
    current_ref = f"{catalog_object.kind}:{catalog_object.id}"
    placement_graph = PlacementGraph(object_map.values(), relationships)

    if catalog_object.kind == "service":
        parent_path = placement_graph.parent_path_refs(current_ref)
        host_refs = [ref for ref in parent_path if ref.startswith("host:")]
        system_refs = [ref for ref in parent_path if ref.startswith("system:")]
        return {
            "chains": [
                {
                    "hosts": _relationship_nodes(host_refs, object_map),
                    "systems": _relationship_nodes(system_refs, object_map),
                    "services": [_relationship_node(current_ref, catalog_object)],
                }
            ]
        }

    if catalog_object.kind == "host":
        child_refs = placement_graph.children_refs(current_ref)
        system_refs = [ref for ref in child_refs if ref.startswith("system:")]
        direct_service_refs = [ref for ref in child_refs if ref.startswith("service:")]
        service_refs = _unique_refs(
            [
                *direct_service_refs,
                *[
                    service_ref
                    for system_ref in system_refs
                    for service_ref in placement_graph.children_refs(system_ref)
                    if service_ref.startswith("service:")
                ],
            ]
        )
        return {
            "chains": [
                {
                    "hosts": [_relationship_node(current_ref, catalog_object)],
                    "systems": _relationship_nodes(system_refs, object_map),
                    "services": _relationship_nodes(service_refs, object_map),
                }
            ]
        }

    if catalog_object.kind == "system":
        host_refs = [
            ref for ref in placement_graph.parent_path_refs(current_ref) if ref.startswith("host:")
        ]
        service_refs = [
            ref for ref in placement_graph.children_refs(current_ref) if ref.startswith("service:")
        ]
        return {
            "chains": [
                {
                    "hosts": _relationship_nodes(host_refs, object_map),
                    "systems": [_relationship_node(current_ref, catalog_object)],
                    "services": _relationship_nodes(service_refs, object_map),
                }
            ]
        }

    return {"chains": []}


def build_explorer_read_model(
    objects: list[CatalogObjectReadOut],
    relationships: list[RelationshipReadModel],
    *,
    monitoring_index: Mapping[str, dict[str, Any]] | None = None,
    included_refs: set[str] | None = None,
    include_network_topology: bool = False,
    include_inherited_services: bool = False,
    network_category: str | None = None,
    include_sites: bool = False,
    site_matches: set[str] | None = None,
) -> ExplorerReadModel:
    """Build the shared catalog/topology hierarchy from canonical placement."""
    object_map = {
        f"{catalog_object.kind}:{catalog_object.id}": catalog_object for catalog_object in objects
    }
    graph = PlacementGraph(object_map.values(), relationships)
    assets = {
        ref: _explorer_asset(catalog_object, monitoring_index or {})
        for ref, catalog_object in object_map.items()
    }

    def is_included(ref: str) -> bool:
        return included_refs is None or ref in included_refs

    def order(ref: str) -> tuple:
        return topology_order(assets[ref]["label"], ref)

    expanded = {
        parent
        for ref in included_refs or ()
        for parent in graph.parent_path_refs(ref)
    }
    clusters: list[ExplorerClusterReadModel] = []
    placed_system_refs: set[str] = set()
    placed_service_refs: set[str] = set()
    for host_ref in sorted(_refs_for_kind(objects, "host"), key=order):
        host_is_included = is_included(host_ref)
        system_branches: list[ExplorerSystemBranchReadModel] = []
        direct_services: list[ExplorerAssetReadModel] = []
        for child_ref in sorted(graph.children_refs(host_ref), key=order):
            if child_ref.startswith("system:"):
                system_is_included = is_included(child_ref)
                placed_system_refs.add(child_ref)
                service_refs = [
                    ref for ref in graph.children_refs(child_ref) if ref.startswith("service:")
                ]
                placed_service_refs.update(service_refs)
                visible_services = [
                    assets[ref]
                    for ref in sorted(service_refs, key=order)
                    if (
                        included_refs is None
                        or host_is_included
                        or system_is_included
                        or ref in included_refs
                    )
                ]
                if host_is_included or system_is_included or visible_services:
                    system_branches.append(
                        {
                            "system": assets[child_ref],
                            "services": visible_services,
                        }
                    )
            elif child_ref.startswith("service:"):
                placed_service_refs.add(child_ref)
                if host_is_included or is_included(child_ref):
                    direct_services.append(assets[child_ref])
        if host_is_included or system_branches or direct_services:
            clusters.append(
                {
                    "host": assets[host_ref],
                    "systems": system_branches,
                    "direct_services": direct_services,
                }
            )

    standalone_systems: list[ExplorerStandaloneSystemReadModel] = []
    for system_ref in sorted(_refs_for_kind(objects, "system"), key=order):
        if system_ref in placed_system_refs:
            continue
        system_is_included = is_included(system_ref)
        service_refs = [
            ref for ref in graph.children_refs(system_ref) if ref.startswith("service:")
        ]
        placed_service_refs.update(service_refs)
        visible_services = [
            assets[ref]
            for ref in sorted(service_refs, key=order)
            if (included_refs is None or system_is_included or ref in included_refs)
        ]
        if system_is_included or visible_services:
            standalone_systems.append(
                {
                    "system": assets[system_ref],
                    "services": visible_services,
                }
            )

    standalone_services = [
        assets[service_ref]
        for service_ref in sorted(_refs_for_kind(objects, "service"), key=order)
        if service_ref not in placed_service_refs and is_included(service_ref)
    ]
    networks = [
        assets[network_ref]
        for network_ref in sorted(_refs_for_kind(objects, "network"), key=order)
        if is_included(network_ref)
    ]
    devices = [
        assets[device_ref]
        for device_ref in _refs_for_kind(objects, "device")
        if is_included(device_ref)
    ]
    runbooks = [
        assets[runbook_ref]
        for runbook_ref in _refs_for_kind(objects, "runbook")
        if is_included(runbook_ref)
    ]
    projects = [
        assets[project_ref]
        for project_ref in _refs_for_kind(objects, "project")
        if is_included(project_ref)
    ]
    device_chains = _explorer_device_chains(
        objects,
        relationships,
        assets,
        included_refs=included_refs,
    )
    category_counts: Counter[str] = Counter()
    network_path_groups = (
        _explorer_network_path_groups(
            _network_index(object_map, graph, relationships),
            relationships,
            assets,
            category_counts=category_counts,
            included_refs=included_refs,
            include_inherited_services=include_inherited_services,
            network_category=network_category,
        )
        if include_network_topology
        else []
    )
    visible_refs = set(assets if included_refs is None else included_refs)
    for cluster in clusters:
        visible_refs.add(cluster["host"]["ref"])
        visible_refs.update(service["ref"] for service in cluster["direct_services"])
        for branch in cluster["systems"]:
            visible_refs.add(branch["system"]["ref"])
            visible_refs.update(service["ref"] for service in branch["services"])
    for branch in standalone_systems:
        visible_refs.add(branch["system"]["ref"])
        visible_refs.update(service["ref"] for service in branch["services"])
    visible_refs.update(service["ref"] for service in standalone_services)
    visible_refs.update(network["ref"] for network in networks)
    visible_refs.update(device["ref"] for device in devices)
    visible_refs.update(project["ref"] for project in projects)
    visible_refs.update(runbook["ref"] for runbook in runbooks)
    visible_refs.update(row["asset"]["ref"] for chain in device_chains for row in chain["rows"])
    visible_refs.update(
        row["asset"]["ref"]
        for group in network_path_groups
        for path in group["paths"]
        for row in path["rows"]
    )
    visible_refs.update(group["anchor"]["ref"] for group in network_path_groups)
    visible_refs.update(
        row["asset"]["ref"]
        for group in network_path_groups
        for row in (*group["members"], *group["memberships"], *group["downstream"])
    )
    sites = None
    if include_sites:
        matches = None if site_matches is None else {
            ref for ref, obj in object_map.items() if obj.id in site_matches
        }
        sites = network_sites(object_map, relationships, matches=matches)
        visible_refs = sites.refs
    return {
        **({"sites": sites} if sites is not None else {}),
        "placement_expanded": sorted(expanded),
        "network_category_counts": dict(category_counts),
        "clusters": clusters,
        "standalone_systems": standalone_systems,
        "standalone_services": standalone_services,
        "networks": networks,
        "devices": devices,
        "projects": projects,
        "runbooks": runbooks,
        "credential_references": [
            assets[ref] for ref in _refs_for_kind(objects, REFERENCE_KIND) if is_included(ref)
        ],
        "device_chains": device_chains,
        "network_path_groups": network_path_groups,
        "assets": {ref: asset for ref, asset in assets.items() if ref in visible_refs},
    }


def _explorer_network_path_groups(
    index: _NetworkIndex,
    relationships: list[RelationshipReadModel],
    assets: dict[str, ExplorerAssetReadModel],
    *,
    category_counts: Counter[str],
    included_refs: set[str] | None,
    include_inherited_services: bool,
    network_category: str | None,
) -> list[ExplorerNetworkPathGroupReadModel]:
    edge_by_pair = {
        frozenset((edge["from_ref"], edge["to_ref"])): edge
        for edge in relationships
        if edge["relation_type"] in {"hosts", "attached_to", "uplinks_to"}
    }
    # Only direct evidence belongs in these lists: placement inheritance is
    # not a cable, and neither membership nor a route implies a physical hop.
    members: dict[str, list[ExplorerNetworkPathRowReadModel]] = {}
    memberships: dict[str, list[ExplorerNetworkPathRowReadModel]] = {}
    downstream: dict[str, list[ExplorerNetworkPathRowReadModel]] = {}
    for edge in relationships:
        source, target = edge["from_ref"], edge["to_ref"]
        relation = edge["relation_type"]
        if relation not in {"member_of", "attached_to", "uplinks_to"}:
            continue
        if not target.startswith("network:") or not all(
            ref in index.objects and index.objects[ref].visibility == ObjectVisibility.DETAIL
            and index.objects[ref].record_state == "valid"
            for ref in (source, target)
        ):
            continue
        row: ExplorerNetworkPathRowReadModel = {
            "asset": assets[source], "relation_type": relation, "metadata": edge["metadata"]
        }
        if relation == "member_of":
            members.setdefault(target, []).append(row)
            memberships.setdefault(source, []).append({**row, "asset": assets[target]})
        else:
            downstream.setdefault(target, []).append(row)
    for links in (members, memberships, downstream):
        for rows in links.values():
            rows.sort(key=lambda r: topology_order(r["asset"]["label"], r["asset"]["ref"]))

    groups: list[ExplorerNetworkPathGroupReadModel] = []
    for catalog_object in index.objects.values():
        object_ref = f"{catalog_object.kind}:{catalog_object.id}"
        if catalog_object.visibility != ObjectVisibility.DETAIL:
            continue
        if catalog_object.kind not in {"host", "system", "service", "network"}:
            continue
        if included_refs is not None and object_ref not in included_refs:
            continue
        if (
            catalog_object.kind == "service"
            and not include_inherited_services
            and included_refs is None
        ):
            continue
        topology = _build_network_topology(
            catalog_object,
            index,
            max_paths=256,
            max_nodes=512,
        )
        # Count matching anchors, not repeated hops on alternative paths.
        # Apply the category last so the other facets remain meaningful.
        categories = {node["category"] for node in topology["nodes"] if node.get("category")}
        if object_ref in memberships:
            categories.add("segment")
        category_counts.update(categories)
        category_counts[""] += 1
        if network_category and network_category not in categories:
            continue
        paths: list[ExplorerNetworkPathReadModel] = []
        for path in topology["paths"]:
            rows: list[ExplorerNetworkPathRowReadModel] = []
            previous_ref = ""
            for ref in reversed(path["refs"]):
                asset = assets.get(ref)
                if asset is None:
                    continue
                edge = edge_by_pair.get(frozenset((previous_ref, ref))) if previous_ref else None
                rows.append(
                    {
                        "asset": asset,
                        "relation_type": edge["relation_type"] if edge else "",
                        "metadata": dict(edge["metadata"]) if edge else {},
                    }
                )
                previous_ref = ref
            if rows:
                paths.append({"rows": rows, "status": path["status"]})
        groups.append(
            {
                "anchor": assets[object_ref],
                "section": "segment" if _network_category_for_ref(
                    object_ref, index.objects
                ) == "segment" else topology["status"],
                "profile": network_role(catalog_object.data)
                if catalog_object.kind == "network" else "",
                "members": members.get(object_ref, []),
                "memberships": memberships.get(object_ref, []),
                "downstream": downstream.get(object_ref, []),
                "paths": paths,
                "resolution": topology["resolution"],
                "resolution_source": topology["resolution_source"],
                "resolution_source_ref": topology["resolution_source_ref"],
                "status": topology["status"],
                "truncated": topology["truncated"],
            }
        )
    return sorted(
        groups,
        key=lambda group: (
            {"complete": 0, "incomplete": 1, "unconnected": 2}[group["status"]],
            topology_order(group["anchor"]["label"], group["anchor"]["ref"]),
        ),
    )


def _explorer_device_chains(
    objects: list[CatalogObjectReadOut],
    relationships: list[RelationshipReadModel],
    assets: dict[str, ExplorerAssetReadModel],
    *,
    included_refs: set[str] | None,
) -> list[ExplorerDeviceChainReadModel]:
    device_refs = set(_refs_for_kind(objects, "device"))
    attachment_edges = [
        relationship
        for relationship in relationships
        if relationship["relation_type"] == "attached_to"
        and relationship["from_ref"] in assets
        and relationship["to_ref"] in assets
    ]
    incident_refs: dict[str, set[str]] = {}
    for edge in attachment_edges:
        incident_refs.setdefault(edge["from_ref"], set()).add(edge["to_ref"])
        incident_refs.setdefault(edge["to_ref"], set()).add(edge["from_ref"])

    components: list[set[str]] = []
    consumed: set[str] = set()
    for seed_ref in sorted(device_refs):
        if seed_ref in consumed:
            continue
        component = {seed_ref}
        pending = [seed_ref]
        for pending_ref in pending:
            for neighbor_ref in sorted(incident_refs.get(pending_ref, set())):
                if neighbor_ref not in component:
                    component.add(neighbor_ref)
                    pending.append(neighbor_ref)
        consumed.update(component & device_refs)
        if included_refs is None or component & included_refs:
            components.append(component)

    chains: list[ExplorerDeviceChainReadModel] = []
    for component in components:
        component_edges = [
            edge
            for edge in attachment_edges
            if edge["from_ref"] in component and edge["to_ref"] in component
        ]
        children_by_parent: dict[str, list[RelationshipReadModel]] = {}
        upstream = preferred_attachments(component_edges)
        for edge in upstream.values():
            children_by_parent.setdefault(edge["to_ref"], []).append(edge)

        def asset_key(ref: str) -> tuple:
            return topology_order(assets[ref]["label"], ref)

        def edge_key(edge: RelationshipReadModel) -> tuple:
            return (
                edge["metadata"].get("primary") is not True,
                *asset_key(edge["from_ref"]),
            )

        rows: list[ExplorerDeviceChainRowReadModel] = []
        visited: set[str] = set()

        def add_branch(
            ref: str,
            depth: int,
            edge: RelationshipReadModel | None = None,
            *,
            _children_by_parent: dict[str, list[RelationshipReadModel]] = children_by_parent,
            _rows: list[ExplorerDeviceChainRowReadModel] = rows,
            _visited: set[str] = visited,
        ) -> None:
            if ref in _visited:
                return
            _visited.add(ref)
            _rows.append(
                {
                    "asset": assets[ref],
                    "depth": depth,
                    "parent_ref": edge["to_ref"] if edge else "",
                    "metadata": dict(edge["metadata"]) if edge else {},
                }
            )
            for child_edge in sorted(
                _children_by_parent.get(ref, []),
                key=edge_key,
            ):
                add_branch(child_edge["from_ref"], depth + 1, child_edge)

        roots = sorted(component - upstream.keys(), key=asset_key)
        for root_ref in roots:
            add_branch(root_ref, 0)
        for remaining_ref in sorted(component - visited, key=asset_key):
            add_branch(remaining_ref, 0)
        chains.append({"rows": rows})

    return sorted(
        chains,
        key=lambda chain: topology_order(
            chain["rows"][0]["asset"]["label"], chain["rows"][0]["asset"]["ref"]
        ),
    )


def group_relationships(
    catalog_object: CatalogObjectReadOut,
    relationships: list[RelationshipReadModel],
    object_map: dict[str, CatalogObjectReadOut],
) -> dict[str, list[RelatedRelationshipReadModel]]:
    current_ref = f"{catalog_object.kind}:{catalog_object.id}"
    grouped: dict[str, list[RelatedRelationshipReadModel]] = {}
    for relationship in relationships:
        direction = "outbound" if relationship["from_ref"] == current_ref else "inbound"
        other_ref = relationship["to_ref"] if direction == "outbound" else relationship["from_ref"]
        other_object = object_map.get(other_ref)
        grouped.setdefault(direction, []).append(
            {
                **relationship,
                "other_ref": other_ref,
                "other_id": object_id_from_ref(other_ref),
                "other_kind": (other_object.kind if other_object else other_ref.split(":", 1)[0]),
                "other_label": (primary_name_value(other_object) if other_object else other_ref),
                "other_status": _object_status(other_object),
                "other_data": _object_data(other_object),
            }
        )
    return grouped


def primary_name_value(catalog_object: CatalogObjectReadOut) -> str:
    if catalog_object.visibility == ObjectVisibility.STUB:
        return catalog_object.label
    # Field overrides change form labels and order, never primary-name storage.
    schema = UI_SCHEMAS.get(catalog_object.kind, UI_SCHEMAS["system"])
    if schema.primary_name_storage == "network_hostname":
        network = catalog_object.data.get("network")
        if isinstance(network, Mapping):
            hostnames = network.get("hostnames")
            if isinstance(hostnames, list) and hostnames:
                return str(hostnames[0])
    return catalog_object.label


def sort_for_browse(
    objects: list[CatalogObjectReadOut],
) -> list[CatalogObjectReadOut]:
    return sorted(
        objects,
        key=lambda catalog_object: (
            PUBLIC_KIND_PRIORITY.get(
                catalog_object.kind,
                len(PUBLIC_KIND_PRIORITY),
            ),
            catalog_object.label.casefold(),
            catalog_object.id.casefold(),
        ),
    )


def visible_objects(
    objects: list[CatalogObjectReadOut],
) -> list[CatalogObjectReadOut]:
    return sort_for_browse(
        [catalog_object for catalog_object in objects if catalog_object.kind in UI_VISIBLE_KINDS]
    )


def object_id_from_ref(value: str) -> str:
    if ":" not in value:
        return value
    return value.split(":", 1)[1]


def _matching_object_ids(
    objects: list[CatalogObjectReadOut],
    query: str,
) -> set[str]:
    search = SearchQuery(query=query)
    matches: set[str] = set()
    for obj in objects:
        detailed = obj.visibility == ObjectVisibility.DETAIL
        rank = rank_match(
            search,
            ref=f"{obj.kind}:{obj.id}",
            object_id=obj.id,
            label=obj.label,
            summary=obj.summary if detailed else None,
            kind=obj.kind,
            data=obj.data if detailed else None,
        )
        if rank is not None:
            matches.add(obj.id)
    return matches


def _list_relationships(
    session: Session,
    access: ReadAccess,
    *,
    object_ref: str | None = None,
) -> list[RelationshipReadModel]:
    from blockwart.services.graph import visible_relationships

    relationships: list[RelationshipReadModel] = []
    for row in visible_relationships(session, access, object_ref=object_ref):
        relationships.append(
            {
                "from_ref": row.from_ref,
                "relation_type": row.relation_type,
                "to_ref": row.to_ref,
                "metadata": relationship_metadata(row),
            }
        )
    return relationships


def _index_relationship_cards(
    objects: list[CatalogObjectReadOut],
    relationships: list[RelationshipReadModel],
    object_map: dict[str, CatalogObjectReadOut],
) -> dict[str, ObjectRelationshipsReadModel]:
    cards: dict[str, ObjectRelationshipsReadModel] = {}
    for catalog_object in objects:
        object_ref = f"{catalog_object.kind}:{catalog_object.id}"
        object_relationships = [
            relationship
            for relationship in relationships
            if relationship["from_ref"] == object_ref or relationship["to_ref"] == object_ref
        ]
        grouped = group_relationships(
            catalog_object,
            object_relationships,
            object_map,
        )
        cards[catalog_object.id] = {
            "relationships": _relationship_display_cards(
                catalog_object,
                grouped,
                object_map,
            ),
            "topology": build_topology_read_model(
                catalog_object,
                relationships,
                object_map,
            ),
        }
    return cards


def _unique_refs(values: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        unique.append(value)
    return unique


def _relationship_nodes(
    refs: list[str],
    object_map: dict[str, CatalogObjectReadOut],
) -> list[TopologyNodeReadModel]:
    return [_relationship_node(ref, object_map.get(ref)) for ref in refs]


def _relationship_display_sort_key(
    card: RelationshipCardReadModel,
) -> tuple[int, str, str]:
    left_kind = card["left"]["kind"]
    right_kind = card["right"]["kind"]
    is_system_service = left_kind == "system" and right_kind == "service"
    return (
        0 if is_system_service else 1,
        card["left"]["label"],
        card["right"]["label"],
    )


def _relationship_display_cards(
    catalog_object: CatalogObjectReadOut,
    grouped: dict[str, list[RelatedRelationshipReadModel]],
    object_map: dict[str, CatalogObjectReadOut],
) -> list[RelationshipCardReadModel]:
    cards: list[RelationshipCardReadModel] = []
    current_ref = f"{catalog_object.kind}:{catalog_object.id}"
    for relationship in [
        relationship
        for direction in ("outbound", "inbound")
        for relationship in grouped.get(direction, [])
    ]:
        from_ref = relationship["from_ref"]
        to_ref = relationship["to_ref"]
        from_object = object_map.get(from_ref)
        to_object = object_map.get(to_ref)
        left_ref, right_ref = _system_service_refs(
            from_ref,
            to_ref,
            from_object,
            to_object,
        )
        cards.append(
            {
                **relationship,
                "left": _relationship_node(
                    left_ref,
                    object_map.get(left_ref),
                ),
                "right": _relationship_node(
                    right_ref,
                    object_map.get(right_ref),
                ),
                "current_side": ("left" if left_ref == current_ref else "right"),
            }
        )
    return sorted(cards, key=_relationship_display_sort_key)


def _system_service_refs(
    from_ref: str,
    to_ref: str,
    from_object: CatalogObjectReadOut | None,
    to_object: CatalogObjectReadOut | None,
) -> tuple[str, str]:
    if from_object is not None and to_object is not None:
        if from_object.kind == "system" and to_object.kind == "service":
            return from_ref, to_ref
        if from_object.kind == "service" and to_object.kind == "system":
            return to_ref, from_ref
    if from_ref.startswith("system:") and to_ref.startswith("service:"):
        return from_ref, to_ref
    if from_ref.startswith("service:") and to_ref.startswith("system:"):
        return to_ref, from_ref
    return from_ref, to_ref


def _device_graph_node(
    ref: str,
    catalog_object: CatalogObjectReadOut | None,
) -> DeviceGraphNodeReadModel:
    """Build a device-graph node honoring read-access redaction."""
    kind = catalog_object.kind if catalog_object else ref.split(":", 1)[0]
    node: DeviceGraphNodeReadModel = {
        "ref": ref,
        "id": (catalog_object.id if catalog_object else object_id_from_ref(ref)),
        "kind": kind,
        "label": (primary_name_value(catalog_object) if catalog_object else ref),
        "visibility": (
            catalog_object.visibility if catalog_object is not None else ObjectVisibility.STUB
        ),
        "capabilities": (catalog_object.capabilities if catalog_object is not None else []),
    }
    if catalog_object is not None and catalog_object.visibility == ObjectVisibility.DETAIL:
        data = catalog_object.data
        node.update(
            {
                "status": catalog_object.status,
                "data": data,
            }
        )
        device = data.get("device")
        if catalog_object.kind == "device" and isinstance(device, Mapping):
            for field in ("manufacturer", "model", "category"):
                value = device.get(field)
                if isinstance(value, str):
                    node[field] = value
    return node


def _network_topology_node(
    ref: str,
    catalog_object: CatalogObjectReadOut | None,
) -> NetworkTopologyNodeReadModel:
    """Build a network node without promoting discover-only data to detail."""
    kind = catalog_object.kind if catalog_object else ref.split(":", 1)[0]
    node: NetworkTopologyNodeReadModel = {
        "ref": ref,
        "id": catalog_object.id if catalog_object else object_id_from_ref(ref),
        "kind": kind,
        "label": primary_name_value(catalog_object) if catalog_object else ref,
        "visibility": (
            catalog_object.visibility if catalog_object is not None else ObjectVisibility.STUB
        ),
        "capabilities": (catalog_object.capabilities if catalog_object is not None else []),
    }
    if catalog_object is not None and catalog_object.visibility == ObjectVisibility.DETAIL:
        node.update({"status": catalog_object.status, "data": catalog_object.data})
        network = catalog_object.data.get("network")
        if catalog_object.kind == "network" and isinstance(network, Mapping):
            for field in ("category", "manufacturer", "model", "location"):
                value = network.get(field)
                if isinstance(value, str):
                    node[field] = value
    return node


def _relationship_node(
    ref: str,
    catalog_object: CatalogObjectReadOut | None,
) -> TopologyNodeReadModel:
    kind = catalog_object.kind if catalog_object else ref.split(":", 1)[0]
    node: TopologyNodeReadModel = {
        "ref": ref,
        "id": (catalog_object.id if catalog_object else object_id_from_ref(ref)),
        "kind": kind,
        "label": (primary_name_value(catalog_object) if catalog_object else ref),
        "visibility": (
            catalog_object.visibility if catalog_object is not None else ObjectVisibility.STUB
        ),
        "capabilities": (catalog_object.capabilities if catalog_object is not None else []),
    }
    if catalog_object is not None and catalog_object.visibility == ObjectVisibility.DETAIL:
        node.update(
            {
                "status": catalog_object.status,
                "data": catalog_object.data,
                "ports": _relationship_node_ports(catalog_object),
            }
        )
    return node


def _relationship_node_ports(
    catalog_object: CatalogObjectReadOut | None,
) -> list[RelationshipPortReadModel]:
    if (
        catalog_object is None
        or catalog_object.visibility != ObjectVisibility.DETAIL
        or catalog_object.kind != "service"
    ):
        return []
    ports: list[RelationshipPortReadModel] = []
    for endpoint in _list_of_mappings(catalog_object.data.get("endpoints")):
        port = endpoint.get("port")
        if port is None:
            continue
        protocol = str(endpoint.get("protocol") or "tcp")
        ports.append(
            {
                "label": "service",
                "value": f"{port}/{protocol}",
            }
        )
    return ports


def _refs_for_kind(
    objects: list[CatalogObjectReadOut],
    kind: str,
) -> list[str]:
    return [
        f"{catalog_object.kind}:{catalog_object.id}"
        for catalog_object in objects
        if catalog_object.kind == kind
    ]


def _explorer_address(
    network: Mapping[str, Any] | None,
    endpoints: list[Mapping[str, Any]],
) -> str:
    if isinstance(network, Mapping):
        addresses = _list_of_mappings(network.get("addresses"))
        for address in addresses:
            ip = address.get("ip")
            if isinstance(ip, str) and ip.strip():
                return ip.strip()
        hostnames = network.get("hostnames")
        if isinstance(hostnames, list):
            for hostname in hostnames:
                if isinstance(hostname, str) and hostname.strip():
                    return hostname.strip()

    for endpoint in endpoints:
        host = endpoint.get("host")
        if isinstance(host, str) and host.strip():
            return host.strip()
        url = endpoint.get("url")
        if not isinstance(url, str) or not url.strip():
            continue
        try:
            hostname = urlsplit(url.strip()).hostname
        except ValueError:
            continue
        if hostname:
            return hostname
    return ""


def _explorer_platform(data: Mapping[str, Any]) -> str:
    for key in ("platform", "type"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    for key in ("hardware", "device", "network"):
        details = data.get(key)
        if not isinstance(details, Mapping):
            continue
        model = details.get("model")
        if not isinstance(model, str) or not model.strip():
            continue
        manufacturer = details.get("manufacturer")
        prefix = manufacturer.strip() if isinstance(manufacturer, str) else ""
        return f"{prefix} {model.strip()}".strip()
    return ""


def _explorer_asset(
    catalog_object: CatalogObjectReadOut,
    monitoring_index: Mapping[str, dict[str, Any]],
) -> ExplorerAssetReadModel:
    if catalog_object.visibility == ObjectVisibility.STUB:
        return {
            "ref": f"{catalog_object.kind}:{catalog_object.id}",
            "id": catalog_object.id,
            "kind": catalog_object.kind,
            "label": catalog_object.label,
            "visibility": ObjectVisibility.STUB,
            "capabilities": catalog_object.capabilities,
        }
    network = catalog_object.data.get("network")
    endpoints = _list_of_mappings(catalog_object.data.get("endpoints"))
    first_address = _explorer_address(
        network if isinstance(network, Mapping) else None,
        endpoints,
    )
    first_endpoint = endpoints[0] if endpoints else {}
    endpoint_type = str(first_endpoint.get("type") or "")
    endpoint_port = first_endpoint.get("port")
    endpoint = endpoint_type
    if endpoint_port is not None:
        endpoint = f"{endpoint_type} :{endpoint_port}".strip()
    platform = _explorer_platform(catalog_object.data)
    raw_labels = catalog_object.data.get("labels")
    labels = (
        [str(label) for label in raw_labels if isinstance(label, str)]
        if isinstance(raw_labels, list)
        else []
    )
    asset: ExplorerAssetDetailReadModel = {
        "ref": f"{catalog_object.kind}:{catalog_object.id}",
        "id": catalog_object.id,
        "kind": catalog_object.kind,
        "label": primary_name_value(catalog_object),
        "labels": labels,
        "summary": catalog_object.summary or "",
        "status": catalog_object.status,
        "lifecycle": str(catalog_object.lifecycle or ""),
        "health": str(catalog_object.health or "unknown"),
        "address": first_address,
        "platform": platform,
        "endpoint": endpoint,
        "updated_at": catalog_object.last_changed or catalog_object.updated_at or "",
        "visibility": ObjectVisibility.DETAIL,
        "capabilities": catalog_object.capabilities,
    }
    category_source = (
        network if catalog_object.kind == "network" else catalog_object.data.get("device")
    )
    if isinstance(category_source, Mapping):
        category = category_source.get("category")
        if isinstance(category, str):
            asset["category"] = category
    if catalog_object.kind == "service":
        asset["service_components"] = service_components_view(catalog_object.data)
        monitoring = monitoring_index.get(catalog_object.id)
        if monitoring is not None:
            asset["monitoring"] = monitoring
            asset["health"] = str(monitoring["effective_health"] or "unknown")
    if catalog_object.kind == "project":
        for source_key, asset_key in (
            ("category", "project_category"),
            ("project_status", "project_status"),
        ):
            value = catalog_object.data.get(source_key)
            if isinstance(value, str):
                asset[asset_key] = value
    if catalog_object.kind == "runbook":
        for source_key, asset_key in (
            ("runbook_status", "runbook_status"),
            ("risk_level", "runbook_risk"),
        ):
            value = catalog_object.data.get(source_key)
            if isinstance(value, str):
                asset[asset_key] = value
    return asset


def _project_catalog_object(
    catalog_object: CatalogObjectOut,
    access: ReadAccess,
) -> CatalogObjectReadOut | None:
    visibility = access.policy.visibility_for(catalog_object.id)
    if visibility == ObjectVisibility.NONE:
        return None
    capabilities = access.capabilities_for(catalog_object.id)
    visible_parent_path: list[CatalogAssetReadNode] = []
    for node in reversed(catalog_object.parent_path):
        if not access.policy.can(Permission.DISCOVER, node.id):
            break
        visible_parent_path.append(_project_parent_node(node, access))
    visible_parent_path.reverse()
    placement_state = catalog_object.placement_state
    if placement_state == "assigned" and (
        not visible_parent_path
        or not catalog_object.parent_path
        or visible_parent_path[-1].id != catalog_object.parent_path[-1].id
    ):
        placement_state = "unknown"
    if visibility == ObjectVisibility.DETAIL:
        data = authorized_reference_data(
            catalog_object.kind, catalog_object.id, catalog_object.data, access.policy,
        )

        def can_discover(object_id: str) -> bool:
            return access.policy.can(Permission.DISCOVER, object_id)

        if catalog_object.kind == "project":
            data = project_authorized_data(data, can_discover=can_discover)
        elif catalog_object.kind == "runbook":
            data = authorized_runbook_data(data, can_discover=can_discover)
        return catalog_object.model_copy(
            update={
                "visibility": ObjectVisibility.DETAIL,
                "capabilities": capabilities,
                "parent_path": visible_parent_path,
                "placement_state": placement_state,
                "data": data,
            }
        )
    return CatalogObjectStubOut(
        id=catalog_object.id,
        kind=catalog_object.kind,
        label=catalog_object.label,
        capabilities=capabilities,
        parent_path=visible_parent_path,
        placement_state=placement_state,
    )


def _project_parent_node(
    node: CatalogAssetReadNode,
    access: ReadAccess,
) -> CatalogAssetReadNode:
    capabilities = access.capabilities_for(node.id)
    if access.policy.can(Permission.READ, node.id):
        return CatalogAssetNode(
            capabilities=capabilities,
            ref=node.ref,
            id=node.id,
            kind=node.kind,
            label=node.label,
            status=node.status if isinstance(node, CatalogAssetNode) else "",
        )
    return CatalogAssetStubNode(
        capabilities=capabilities,
        ref=node.ref,
        id=node.id,
        kind=node.kind,
        label=node.label,
    )


def _object_status(catalog_object: CatalogObjectReadOut | None) -> str:
    if catalog_object is not None and catalog_object.visibility == ObjectVisibility.DETAIL:
        return catalog_object.status
    return ""


def _object_data(catalog_object: CatalogObjectReadOut | None) -> dict[str, Any]:
    if catalog_object is not None and catalog_object.visibility == ObjectVisibility.DETAIL:
        return catalog_object.data
    return {}


def _list_of_mappings(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]
