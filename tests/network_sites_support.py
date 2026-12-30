"""Two synthetic locations sharing only explicitly recorded associations."""

from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object


def add_sites(session):
    for key, label, role in (
        ("coast", "Harbor", "site"),
        ("hill", "Hillside", "site"),
        ("blue", "Home LAN", "lan"),
        ("red", "Studio LAN", "lan"),
        ("guest", "Guest LAN", "lan"),
        ("mesh", "Shared overlay", "overlay"),
        ("remote", "Remote access", "vpn_access"),
        ("gate", "Gateway", "router"),
        ("switch", "Switch", "switch"),
        ("legacy", "Unclassified", "segment"),
    ):
        profile = role in ("site", "lan", "overlay", "vpn_access")
        network = {"category": "segment" if profile else role}
        if profile:
            network["topology_v1"] = {"role": role}
        upsert_object(session, CatalogObjectIn(
            id=key, label=label, kind="network", data={"schema_version": 1, "network": network},
        ))
    for key, label in (("desk", "Desktop"), ("relay", "Relay"), ("storage", "Storage")):
        data = {"schema_version": 1}
        if key == "storage":
            data["network"] = {"addresses": [{"ip": "192.0.2.42"}]}
        upsert_object(session, CatalogObjectIn(id=key, label=label, kind="host", data=data))

    def link(source, kind, target, metadata=None):
        create_relationship(
            session, from_ref=source, relation_type=kind, to_ref=target, metadata=metadata,
        )

    for source, target in (("blue", "coast"), ("red", "hill"), ("guest", "hill"),
                           ("gate", "blue"), ("switch", "blue")):
        link("network:" + source, "related_to", "network:" + target)
    link("network:remote", "uses", "network:gate")
    link("network:switch", "uplinks_to", "network:gate")
    link("host:desk", "attached_to", "network:switch")
    for key, segment, interface in (
        ("desk", "blue", "lan0"), ("desk", "mesh", "vpn0"),
        ("relay", "red", "lan0"), ("relay", "guest", "lan1"),
        ("relay", "mesh", "vpn0"), ("storage", "red", "lan0"),
    ):
        link("host:" + key, "member_of", "network:" + segment, {"memberships": [
            {"kind": "overlay" if segment == "mesh" else "segment", "interface": interface}
        ]})
    link("host:desk", "routes_via", "network:gate", {
        "routes": [{"destination": "192.0.2.42/32"}, {"destination": "198.51.100.0/24"}]
    })
