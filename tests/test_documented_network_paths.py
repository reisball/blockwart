"""Issue #419: evidence is directional and independent of physical attachments."""

from __future__ import annotations

import json

import pytest

from blockwart.domain.auth import Permission, PrincipalContext, PrincipalType
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    validate_relationship_metadata,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.policy import PolicySnapshot
from blockwart.services.queries import query_network_path
from blockwart.services.read_access import ReadAccess


def _access(*ids: str) -> ReadAccess:
    return ReadAccess(
        principal=PrincipalContext(
            id="reader",
            principal_type=PrincipalType.SERVICE_ACCOUNT,
            login="reader",
            display_name="Reader",
        ),
        policy=PolicySnapshot(
            principal_id="reader",
            _permissions={key: frozenset({Permission.DISCOVER, Permission.READ}) for key in ids},
            _grants={},
        ),
    )


@pytest.fixture
def session(alembic_session_factory):
    with alembic_session_factory() as session:
        yield session


@pytest.fixture
def inventory(session):
    objects = {
        "vm": "system",
        "agent": "service",
        "router": "service",
        "client": "host",
        "other": "host",
        "backup": "service",
        "lan-a": "segment",
        "lan-b": "segment",
        "overlay": "segment",
        "gateway": "gateway",
    }
    for key, kind in objects.items():
        data = {"schema_version": 1}
        if kind in {"segment", "gateway"}:
            data["network"] = {"category": kind}
            kind = "network"
        upsert_object(
            session,
            CatalogObjectIn(
                id=key,
                kind=kind,
                label=key,
                lifecycle="active",
                health="healthy",
                data=data,
            ),
        )

    def link(source, relation, target, **metadata):
        create_relationship(
            session, from_ref=source, relation_type=relation, to_ref=target, metadata=metadata
        )

    for service in ("agent", "router"):
        link("system:vm", "hosts", f"service:{service}")
    link("host:client", "hosts", "service:backup")
    link("service:backup", "depends_on", "service:router")
    for network, interface in (("lan-a", "eth0"), ("lan-b", "eth1")):
        link(
            "system:vm",
            "member_of",
            f"network:{network}",
            memberships=[{"interface": interface, "kind": "segment"}],
        )
    for source in ("host:client", "host:other", "system:vm"):
        link(
            source,
            "member_of",
            "network:overlay",
            memberships=[
                {"interface": "vpn0", "kind": "overlay"},
                {"interface": "vpn1", "kind": "overlay"},
            ],
        )
    link(
        "host:client",
        "routes_via",
        "service:router",
        routes=[
            {
                "destination": "192.0.2.42/32",
                "ingress_interface": "vpn0",
                "egress_interface": "eth0",
                "snat": True,
            },
            {"destination": "2001:DB8::/32", "snat": False},
            {"destination": "2001:db8::1/128"},
        ],
    )
    return _access(*objects), link


def test_only_exact_source_and_host_route_use_the_routing_service(session, inventory):
    access, _ = inventory

    def resolve(key, ip):
        return query_network_path(session, key, access, destination=ip)

    path = resolve("client", "192.0.2.42")
    assert path["status"] == "matched"
    assert path["routes"] == [
        {
            "source_ref": "host:client",
            "via_ref": "service:router",
            "destination": "192.0.2.42/32",
            "snat": True,
            "ingress_interface": "vpn0",
            "egress_interface": "eth0",
        }
    ]
    assert "agent" not in json.dumps(path)
    for source, ip in (
        ("client", "192.0.2.43"),
        ("client", "198.51.100.1"),
        ("other", "192.0.2.42"),
        ("vm", "192.0.2.42"),
        ("backup", "192.0.2.42"),
        ("router", "192.0.2.42"),
    ):
        assert resolve(source, ip)["status"] == "no_match"
    router = query_network_path(session, "router", access)
    assert router["status"] == "inventory"
    assert {m["interface"] for m in router["memberships"]} == {"eth0", "eth1", "vpn0", "vpn1"}
    assert all(m["inherited"] and m["source_ref"] == "system:vm" for m in router["memberships"])
    assert not any(m["inherited"] for m in path["memberships"])
    assert resolve("client", "2001:db8::1")["routes"][0]["destination"] == "2001:db8::1/128"
    assert resolve("client", "2001:db8::2")["routes"][0]["snat"] is False


def test_filter_before_selecting_longest_prefix_or_reporting_ties(session, inventory):
    access, link = inventory
    link(
        "host:client",
        "routes_via",
        "network:gateway",
        routes=[
            {"destination": "192.0.2.0/24"},
            {"destination": "2001:db8::1/128"},
        ],
    )

    def resolve(reader, ip):
        return query_network_path(session, "client", reader, destination=ip)

    assert resolve(access, "192.0.2.42")["routes"][0]["via_ref"] == "service:router"
    both = resolve(access, "2001:db8::1")
    assert both["status"] == "ambiguous"
    assert {r["via_ref"] for r in both["routes"]} == {"network:gateway", "service:router"}
    limited = _access("gateway", "client")
    for ip in ("192.0.2.42", "2001:db8::1"):
        visible = resolve(limited, ip)
        assert visible["status"] == "matched"
        assert visible["memberships"] == []
        assert "router" not in json.dumps(visible)
    assert resolve(_access("client"), "192.0.2.42")["status"] == "no_match"
    assert resolve(_access("gateway"), "192.0.2.42") is None
    assert not query_network_path(session, "router", _access("router", "lan-a"))["memberships"]


@pytest.mark.parametrize(
    "value",
    [
        [],
        [{"destination": "192.0.2.42"}],
        [{"destination": "192.0.2.42/24"}],
        [{"destination": "2001:db8::/129"}],
        [{"destination": "fe80::%eth0/64"}],
        [{"destination": "192.0.2.0/24", "snat": 1}],
        [{"destination": "::/0", "other": True}],
        [{"destination": "::/0", "egress_interface": " "}],
    ],
)
def test_bad_routes_are_rejected(value):
    with pytest.raises(RelationshipIntegrityError):
        validate_relationship_metadata("routes_via", {"routes": value})


def test_route_count_boundary_with_distinct_destinations():
    routes = [{"destination": f"192.0.2.{i}/32"} for i in range(129)]
    accepted = validate_relationship_metadata("routes_via", {"routes": routes[:128]})
    assert [item["destination"] for item in accepted["routes"]] == [
        item["destination"] for item in routes[:128]
    ]
    with pytest.raises(
        RelationshipIntegrityError, match=r"metadata\.routes requires 1 to 128 entries"
    ):
        validate_relationship_metadata("routes_via", {"routes": routes})


def test_equivalent_route_destinations_are_duplicates():
    routes = [{"destination": "::/0"}, {"destination": "0::/0"}]
    with pytest.raises(RelationshipIntegrityError, match=r"Duplicate entry in metadata\.routes"):
        validate_relationship_metadata("routes_via", {"routes": routes})


def test_endpoint_categories_and_references_are_validated(inventory):
    _, link = inventory
    for target in ("network:lan-a", "service:missing", "host:other"):
        with pytest.raises(RelationshipIntegrityError):
            link("host:other", "routes_via", target, routes=[{"destination": "::/0"}])
    with pytest.raises(RelationshipIntegrityError):
        link(
            "host:other",
            "member_of",
            "network:gateway",
            memberships=[{"interface": "vpn0", "kind": "overlay"}],
        )


def test_path_history_respects_endpoint_visibility(session, inventory):
    from blockwart.services.activity import query_activity_page
    from blockwart.services.audit import add_audit_event
    from blockwart.services.queries import query_catalog_detail

    access, _ = inventory
    add_audit_event(
        session,
        object_id="client",
        action="relationship_create",
        actor="example",
        details={
            "relation_type": "routes_via",
            "from_ref": "host:client",
            "to_ref": "service:router",
            "metadata": {"routes": [{"destination": "192.0.2.42/32"}]},
        },
    )
    session.flush()
    viewer = _access("client")
    detail = query_catalog_detail(session, "client", viewer)
    assert "service:router" not in str(detail.audit_events)
    assert "192.0.2.42" not in str(detail.audit_events)
    assert "service:router" in str(query_catalog_detail(session, "client", access).audit_events)
    activity = query_activity_page(session, viewer, object_id="client")
    assert "service:router" not in str(activity.items)


@pytest.mark.parametrize("reused", ["old-client", "old-service"])
def test_network_history_is_bound_to_both_original_instances(session, reused):
    from blockwart.services.audit import add_audit_event
    from blockwart.services.catalog import delete_object
    from blockwart.services.queries import query_catalog_detail

    items = {
        key: CatalogObjectIn(id=key, kind=kind, label=key, data={"schema_version": 1})
        for key, kind in [("old-client", "host"), ("old-service", "service")]
    }
    for item in items.values():
        upsert_object(session, item)
    reader = _access(*items)
    for action in ("relationship_create", "relationship_metadata_replace", "relationship_delete"):
        add_audit_event(
            session,
            object_id="old-client",
            actor="example",
            action=action,
            details={
                "relation_type": "routes_via",
                "from_ref": "host:old-client",
                "to_ref": "service:old-service",
                "metadata": {"routes": [{"destination": "192.0.2.42/32"}]},
            },
        )
    session.flush()

    def visible_events():
        return [
            event
            for event in query_catalog_detail(session, "old-client", reader).audit_events
            if "192.0.2.42" in str(event)
        ]

    assert len(visible_events()) == 3
    assert delete_object(session, reused)
    upsert_object(session, items[reused])
    session.flush()
    assert visible_events() == []
