"""Read-only asset and endpoint inventory over the authorized catalog."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from blockwart.domain.asset_state import is_asset_kind
from blockwart.domain.equipment import equipment_labels
from blockwart.domain.interfaces import normalize_interface_data
from blockwart.domain.network_profiles import association, network_category, network_role
from blockwart.domain.publications import read_publications
from blockwart.domain.relationships import relationship_metadata
from blockwart.domain.search import is_operational, normalize_search_text
from blockwart.schemas.catalog import CatalogObjectOut
from blockwart.services.graph import visible_relationships
from blockwart.services.queries import list_catalog_objects
from blockwart.services.read_access import ReadAccess


def _classification(obj: CatalogObjectOut) -> tuple[str, str]:
    labels = equipment_labels(obj.data) if obj.kind in {"host", "device"} else {}
    role, room = labels.get("role", ""), labels.get("room", "")
    if not role and obj.kind == "network":
        role = network_role(obj.data) or network_category(obj.data)
    if not role and obj.kind == "device":
        role = obj.data["device"]["category"]
    return role, room


@dataclass
class _Links:
    ref: str
    route_count: int = 0
    uplinks_to: set[str] = field(default_factory=set)
    vpn_on: set[str] = field(default_factory=set)
    parent: str = ""
    networks: set[str] = field(default_factory=set)
    sites: set[str] = field(default_factory=set)
    attached_to: set[str] = field(default_factory=set)
    uses: set[str] = field(default_factory=set)
    proxies: set[str] = field(default_factory=set)


def _index(
    session: Session, access: ReadAccess, objects: dict[str, CatalogObjectOut]
) -> dict[str, _Links]:
    links = {ref: _Links(ref) for ref in objects}
    local = []
    vpn = []
    for edge in visible_relationships(session, access):
        source, target = edge.from_ref, edge.to_ref
        # Even placement edges may contain discover-only stubs. Never cross one.
        if source not in objects or target not in objects:
            continue
        entry = links[source]
        relation = edge.relation_type
        if relation == "hosts":
            links[target].parent = source
        elif relation == "attached_to":
            entry.attached_to.add(target)
        elif relation == "uplinks_to":
            entry.uplinks_to.add(target)
        elif relation == "routes_via":
            entry.route_count += len(relationship_metadata(edge)["routes"])
        elif relation == "member_of":
            memberships = relationship_metadata(edge)["memberships"]
            entry.networks.add(target)
            if any(item["kind"] == "segment" for item in memberships):
                local.append((source, target))
        elif (
            relation == "exposes" and source != target
            and objects[source].kind == objects[target].kind == "service"
        ):
            links[target].proxies.add(source)
        elif relation in {"uses", "related_to"}:
            if relation == "uses":
                entry.uses.add(target)
            if objects[source].kind == objects[target].kind == "network":
                meaning = association(objects[source].data, relation, objects[target].data)
                if meaning == "at_site":
                    entry.sites.add(target)
                elif meaning == "on_lan":
                    entry.networks.add(target)
                    local.append((source, target))
                elif meaning == "vpn_on":
                    entry.vpn_on.add(target)
                    vpn.append((source, target))

    # Only the documented site -> LAN -> appliance -> VPN hierarchy, never
    # a general graph traversal. Overlay membership does not locate a member.
    for source, lan in local:
        links[source].sites.update(links[lan].sites)
    for source, gateway in vpn:
        links[source].sites.update(links[gateway].sites)
    return links


def _membership_source(ref: str, links: dict[str, _Links]) -> _Links:
    """Nearest readable membership owner, as in query_network_path."""
    seen = set()
    while ref not in seen:
        seen.add(ref)
        entry = links[ref]
        if entry.networks or not entry.parent:
            return entry
        ref = entry.parent
    return links[ref]


def _endpoints(obj: CatalogObjectOut) -> list[dict[str, Any]]:
    if not obj.data.get("endpoints") and not obj.data.get("access_methods"):
        return []
    data = normalize_interface_data(
        obj.data, kind=obj.kind, object_id=obj.id, allow_legacy=True
    ).data
    rows = []
    for endpoint in data.get("endpoints", []):
        # The normalizer parses URL authorities, but explicit host and path
        # fields are free text. Never copy a URL, userinfo, query or fragment.
        host = endpoint.get("host", "")
        if re.search(r"[/\\@?#\s]", host):
            continue
        path = endpoint.get("path", "").partition("?")[0].partition("#")[0]
        if "://" in path or path.startswith("//"):
            path = ""
        rows.append({
            "id": endpoint["id"], "type": endpoint["type"], "host": host,
            "protocol": endpoint["protocol"], "transport": endpoint["transport"],
            "port": endpoint.get("port"), "path": path, "exposure": endpoint["exposure"],
        })
    # Resolve before filtering: a public entry can target an internal listener.
    # Only use the safe local endpoint projection, never follow a candidate.
    by_id = {row["id"]: dict(row) for row in rows}
    pairs: dict[str, list[dict[str, Any]]] = {}
    if obj.kind == "service":
        for rule in read_publications(obj.data):
            target = by_id.get(rule["backend_endpoint_id"])
            if target:
                pairs.setdefault(rule["public_endpoint_id"], []).append({
                    **rule, "backend": target,
                })
    for row in rows:
        row["publications"] = pairs.get(row["id"], [])
    return sorted(rows, key=lambda row: row["id"])


def _contains(query: str, *values: object) -> bool:
    return any(query in (normalize_search_text(str(v)) or "") for v in values if v is not None)


def _network_ref(value: str) -> str:
    return f"network:{value}" if value and ":" not in value else value


def home_inventory(
    session: Session,
    access: ReadAccess,
    *,
    role: str = "",
    room: str = "",
    choices: dict[str, set[str]] | None = None,
    site: str = "",
    network: str = "",
    exposure: str = "",
    protocol: str = "",
    port: int | None = None,
    endpoint_type: str = "",
    q: str = "",
    active_only: bool = True,
    kind: str = "",
) -> dict[str, list[dict[str, Any]]]:
    """Filter safe projections, requiring all endpoint predicates on the same row.

    Flags describe gaps in visible documentation, not availability. Neither
    physical adjacency nor a proxy candidate implies network reachability.
    """
    objects = {
        f"{obj.kind}:{obj.id}": obj
        for obj in list_catalog_objects(session, access)
        if obj.visibility == "detail" and obj.record_state == "valid" and is_asset_kind(obj.kind)
    }
    links = _index(session, access, objects)
    query = normalize_search_text(q)
    site, network = _network_ref(site), _network_ref(network)
    filters = {
        key: value.casefold()
        for key, value in (("exposure", exposure), ("protocol", protocol), ("type", endpoint_type))
        if value
    }
    assets = []
    endpoints = []
    for ref, obj in sorted(objects.items()):
        # A row filter must not change the nearest readable membership owner.
        if active_only and not is_operational(
            kind=obj.kind, status=obj.status, lifecycle=obj.lifecycle, data=obj.data
        ):
            continue
        asset_role, asset_room = _classification(obj)
        entry = links[ref]
        owner = _membership_source(ref, links)
        rows = _endpoints(obj)
        if choices is not None:
            choices.setdefault("kind", set()).add(obj.kind)
            if asset_role:
                choices.setdefault("role", set()).add(asset_role)
            if asset_room:
                choices.setdefault("room", set()).add(asset_room)
            choices.setdefault("site", set()).update(owner.sites)
            choices.setdefault("network", set()).update(owner.networks)
            for row in rows:
                for key in ("exposure", "protocol", "type", "port"):
                    if row[key]:
                        field_name = "endpoint_type" if key == "type" else key
                        choices.setdefault(field_name, set()).add(str(row[key]))
        if (kind and obj.kind != kind) or (role and asset_role != role):
            continue
        if room and asset_room != room:
            continue
        if (site and site not in owner.sites) or (network and network not in owner.networks):
            continue
        common = {
            "ref": ref, "kind": obj.kind, "label": obj.label,
            "role": asset_role, "room": asset_room,
            "sites": sorted(owner.sites), "networks": sorted(owner.networks),
            "network_source": owner.ref if owner.networks else None,
            "proxy_candidates": sorted(entry.proxies),
        }
        asset_match = not query or _contains(
            query, ref, obj.label, asset_role, asset_room, *owner.sites, *owner.networks,
            *(objects[key].label for key in owner.sites | owner.networks),
        )
        matches = [
            row for row in rows
            if (port is None or row["port"] == port)
            and all(row[key].casefold() == value for key, value in filters.items())
            and (asset_match or _contains(
                query, *(v for k, v in row.items() if k != "publications")
            ))
        ]
        if not matches and (not asset_match or filters or port is not None):
            continue
        flags = []
        if obj.kind == "host" and not entry.attached_to:
            flags.append("missing_attachment")
        if asset_role == "switch" and not rows and not obj.data.get("access_methods"):
            flags.append("missing_access")
        assets.append({
            **common, "id": obj.id, "status": obj.status, "lifecycle": obj.lifecycle,
            "flags": flags, "attached_to": sorted(entry.attached_to), "uses": sorted(entry.uses),
            "uplinks_to": sorted(entry.uplinks_to), "vpn_on": sorted(entry.vpn_on),
            "route_count": entry.route_count, "endpoint_count": len(matches),
        })
        endpoints.extend({**common, **row} for row in matches)
    return {"assets": assets, "endpoints": endpoints}
