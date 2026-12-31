"""One site hierarchy over the already authorized catalog, never a reachability graph."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from ipaddress import ip_address, ip_network
from typing import Any

from blockwart.domain.network_profiles import association, network_role


def topology_order(label: str, ref: str) -> tuple:
    """Compare visible names naturally, then break ties by canonical identity."""
    name = "".join(
        char for char in unicodedata.normalize("NFKD", label.casefold())
        if not unicodedata.combining(char)
    )
    # Compare digit runs without converting arbitrarily long names to integers.
    parts = re.split(r"([0-9]+)", name)
    return tuple(
        (len(part.lstrip("0")), part.lstrip("0")) if index % 2 else part
        for index, part in enumerate(parts)
    ), ref


@dataclass
class Branch:
    """An occurrence, not an object. Multiple branches may select the same ref."""

    ref: str
    children: list[Branch] = field(default_factory=list)
    group: str = ""
    interfaces: str = ""
    via: str = ""


@dataclass
class NetworkSites:
    roots: list[Branch]
    roles: dict[str, str]
    refs: set[str]
    connections: list[dict[str, str]]
    routes: list[dict[str, str]]


def network_sites(
    objects: Mapping[str, Any],
    edges: Sequence[Mapping[str, Any]],
    *,
    matches: set[str] | None = None,
) -> NetworkSites:
    """Project only explicit, readable endpoints. No per-asset queries or ID joins."""
    readable = {
        ref: obj for ref, obj in objects.items()
        if obj.visibility == "detail" and obj.record_state == "valid"
    }
    networks = {ref for ref, obj in objects.items() if obj.kind == "network"}
    roles = {
        ref: role for ref, obj in readable.items()
        if obj.kind == "network" and (role := network_role(obj.data))
    }
    children: dict[str, set[str]] = defaultdict(set)
    nested: set[str] = set()
    interfaces: dict[tuple[str, str], str] = {}
    membership_kinds: dict[str, set[str]] = defaultdict(set)
    parents: dict[str, str] = {}
    members: set[str] = set()
    inherited: dict[str, str] = {}
    participants = set(networks)
    connections = []
    routes = []
    destinations: dict[str, set[str]] = defaultdict(set)
    for ref, obj in readable.items():
        if obj.kind not in {"network", "device", "host", "system", "service"}:
            continue
        network = obj.data.get("network")
        if not isinstance(network, Mapping):
            continue
        addresses = network.get("addresses")
        if not isinstance(addresses, list):
            continue
        for address in addresses:
            if isinstance(address, Mapping) and isinstance(address.get("ip"), str):
                try:
                    destinations[str(ip_address(address["ip"]))].add(ref)
                except ValueError:
                    continue

    for edge in edges:
        source, target = edge["from_ref"], edge["to_ref"]
        if source not in readable or target not in readable:
            continue
        kind = edge["relation_type"]
        metadata = edge["metadata"]
        note = ""
        if source in networks and target in networks and kind in {"related_to", "uses"}:
            kind = association(readable[source].data, kind, readable[target].data)
        if kind == "hosts":
            parents[target] = source
            continue
        if kind == "member_of":
            members.add(source)
            entries = metadata["memberships"]
            membership_kinds[target].update(entry["kind"] for entry in entries)
            note = ", ".join(entry["interface"] for entry in entries)
            interfaces[target, source] = note
        elif kind == "routes_via":
            for entry in metadata["routes"]:
                # An exact address match is a label, NOT a further routing hop.
                prefix = ip_network(entry["destination"])
                owners = destinations.get(str(prefix.network_address), set())
                destination = ""
                if prefix.num_addresses == 1 and len(owners) == 1:
                    destination = next(iter(owners))
                    participants.add(destination)
                routes.append({
                    "source": source, "via": target, "prefix": str(prefix),
                    "destination": destination,
                    "ingress": entry.get("ingress_interface") or "",
                    "egress": entry.get("egress_interface") or "",
                })
            participants.update((source, target))
            continue
        elif kind in {"attached_to", "uplinks_to"}:
            if target not in networks:
                continue
            note = metadata.get("source_interface") or ""
        elif kind not in {"at_site", "on_lan", "vpn_on"}:
            continue
        if kind in {"member_of", "at_site", "on_lan", "vpn_on"}:
            children[target].add(source)
            nested.add(source)
        participants.update((source, target))
        connections.append({"source": source, "target": target, "kind": kind, "note": note})

    # A route can point to a service rather than to a gateway appliance.
    # Show that exact participant below the nearest readable membership owner,
    # just like the path lookup. No route is inherited or expanded to siblings.
    for ref in participants - networks - members:
        parent = parents.get(ref)
        seen = {ref}
        while parent and parent not in seen:
            if parent in members:
                children[parent].add(ref)
                nested.add(ref)
                inherited[ref] = parent
                break
            seen.add(parent)
            parent = parents.get(parent)

    # Existing unprofiled overlays are identified only by explicit overlay evidence.
    # A mixed segment stays unclassified. Physical links never imply membership.
    for ref, kinds in membership_kinds.items():
        if kinds == {"overlay"} and ref not in roles and ref not in nested:
            roles[ref] = "overlay"

    if matches is not None:
        # Keep a matching route together even when another endpoint belongs to
        # a different site. Do not follow a second hop.
        routes = [route for route in routes if matches.intersection(
            (route["source"], route["via"], route["destination"])
        )]
        matches = matches.union(
            route[key] for route in routes for key in ("source", "via", "destination")
        )

    def order(ref: str) -> tuple:
        priority = {"lan": 0, "overlay": 0, "vpn_access": 1}.get(
            roles.get(ref, ""), 1 if ref in networks else 2
        )
        return priority, topology_order(objects[ref].label, ref)

    visible: set[str] = set()

    def branch(ref: str, parent: str = "", *, context: bool = False) -> Branch | None:
        # Site > LAN > appliance > VPN, or site > LAN > member > participant.
        keep = context or matches is None or ref in matches
        items = [
            item for child in sorted(children.get(ref, ()), key=order)
            if (item := branch(child, ref, context=keep)) is not None
        ]
        if not keep and not items:
            return None
        visible.add(ref)
        return Branch(
            ref, items, interfaces=interfaces.get((parent, ref), ""), via=inherited.get(ref, "")
        )

    groups: dict[str, list[Branch]] = {"cross": [], "unassigned": []}
    roots = []
    for ref in sorted(participants - nested, key=order):
        item = branch(ref)
        if item is None:
            continue
        if roles.get(ref) == "site":
            roots.append(item)
        else:
            group = "cross" if roles.get(ref) == "overlay" else "unassigned"
            groups[group].append(item)
    roots.extend(Branch("", items, group) for group, items in groups.items() if items)
    return NetworkSites(
        roots, roles, visible,
        [edge for edge in connections if {edge["source"], edge["target"]} <= visible],
        routes,
    )
