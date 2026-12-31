"""Synthetic inventory: only readable evidence, no probes or per-asset queries."""

import json
from dataclasses import replace

import pytest
from network_sites_support import add_sites
from sqlalchemy import event

from blockwart.domain.auth import Permission
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.home_inventory import home_inventory
from blockwart.services.policy import PolicySnapshot
from blockwart.services.queries import query_network_path


@pytest.fixture
def session(alembic_session_factory):
    with alembic_session_factory() as session:
        yield session


def _add(session, key, kind="service", lifecycle="active", **data):
    upsert_object(session, CatalogObjectIn(
        id=key, kind=kind, label=key.title(), lifecycle=lifecycle, health="unknown",
        data={"schema_version": 1, **data},
    ))


def _link(session, source, relation, target, **metadata):
    create_relationship(
        session, from_ref=source, relation_type=relation, to_ref=target, metadata=metadata,
    )


def test_classification_filters_and_gaps(session, unrestricted_read_access):
    _add(session, "panel", "device", device={"category": "controller"},
         labels=[1, "role:bad role", "role:living_room_tv", "role:tv", "room: Hörsaal 1 "])
    _add(session, "probe", "device", device={"category": "sensor"})
    _add(session, "computer", "host", labels=["role:desktop"])
    _add(session, "old", "host", lifecycle="retired")
    _add(session, "fabric", "network", network={"category": "switch"})
    _add(session, "managed", "network", network={"category": "switch"},
         access_methods=[{"type": "ssh"}])
    access = unrestricted_read_access(session)
    result = home_inventory(session, access)
    assets = {row["id"]: row for row in result["assets"]}
    assert list(assets) == ["panel", "probe", "computer", "fabric", "managed"]
    assert assets["panel"]["room"] == "Hörsaal 1"
    assert assets["probe"]["role"] == "sensor"
    assert assets["computer"]["flags"] == ["missing_attachment"]
    assert assets["fabric"]["flags"] == ["missing_access"]
    assert not assets["managed"]["flags"]
    assert home_inventory(session, access, q=" HÖRSAAL ", role="living_room_tv")["assets"] == [
        assets["panel"]
    ]
    assert len(home_inventory(session, access, active_only=False, kind="host")["assets"]) == 2


def test_membership_location_and_vpn_follow_documented_links(session, unrestricted_read_access):
    add_sites(session)
    _add(session, "vm", "system", lifecycle="planned")
    _add(session, "app")
    _add(session, "overlay-only")
    _link(session, "host:desk", "hosts", "system:vm")
    _link(session, "system:vm", "hosts", "service:app")
    _link(session, "system:vm", "hosts", "service:overlay-only")
    _link(session, "service:overlay-only", "member_of", "network:mesh",
          memberships=[{"interface": "vpn0", "kind": "overlay"}])
    _link(session, "network:mesh", "related_to", "network:hill")
    access = unrestricted_read_access(session)
    assets = {row["id"]: row for row in home_inventory(session, access)["assets"]}
    assert "vm" not in assets  # A row filter, not a break in the readable placement chain.
    for key in ("desk", "app", "overlay-only", "relay"):
        path = query_network_path(session, key, access)
        assert assets[key]["networks"] == sorted({m["network_ref"] for m in path["memberships"]})
    assert assets["desk"]["attached_to"] == ["network:switch"]
    assert not assets["desk"]["flags"]
    assert assets["desk"]["route_count"] == 2
    assert assets["switch"]["uplinks_to"] == ["network:gate"]
    assert assets["app"]["route_count"] == 0
    assert assets["app"]["network_source"] == "host:desk"
    assert assets["remote"]["vpn_on"] == ["network:gate"]
    assert assets["remote"]["network_source"] is None
    assert assets["app"]["sites"] == assets["switch"]["sites"] == ["network:coast"]
    assert assets["relay"]["sites"] == ["network:hill"]
    assert not assets["overlay-only"]["sites"]
    assert not assets["mesh"]["sites"]
    assert assets["remote"]["role"] == "vpn_access"
    assert assets["remote"]["uses"] == ["network:gate"]
    assert assets["remote"]["sites"] == ["network:coast"]
    assert home_inventory(
        session, access, site="coast", network="network:mesh", kind="service"
    )["assets"] == [assets["app"]]


def test_safe_endpoint_projection_and_same_row_predicates(session, unrestricted_read_access):
    _add(session, "listener", endpoints=[
        {"type": "api", "url": "https://operator@api.example.test/v1?unused=omit#fragment",
         "exposure": "public", "health_url": "https://health.example.test/"},
        {"type": "SSH", "host": "192.0.2.3", "exposure": "lan"},
        {"type": "Web", "host": "admin.example.test", "path": "/admin?unused=omit"},
        {"type": "Web", "host": "https://invalid-host.example.test/"},
    ], network={"addresses": [{"ip": "192.0.2.123"}]}, summary_note="private-note")
    _add(session, "front")
    _link(session, "service:front", "exposes", "service:listener")
    _add(session, "legacy", access_methods=[
        {"type": "ssh", "endpoint": "ssh://[2001:db8::2]:2222", "purpose": "internal-note"}
    ])
    access = unrestricted_read_access(session)
    result = home_inventory(session, access)
    encoded = json.dumps(result)
    for omitted in ("operator", "unused", "fragment", "health.example", "invalid-host",
                    "192.0.2.123", "private-note", "internal-note", "://"):
        assert omitted not in encoded
    assert len(result["endpoints"]) == 4
    assert home_inventory(session, access, exposure="public", port=22) == {
        "assets": [], "endpoints": [],
    }
    assert not home_inventory(session, access, q="unused")["assets"]
    assert not home_inventory(session, access, q="admin.example", protocol="ssh")["assets"]
    matched = home_inventory(session, access, endpoint_type="rest api", protocol="HTTPS", port=443)
    assert matched["assets"][0]["endpoint_count"] == 1
    row, = matched["endpoints"]
    assert (row["ref"], row["type"], row["host"], row["path"], row["transport"]) == (
        "service:listener", "REST API", "api.example.test", "/v1", "tcp"
    )
    assert row["proxy_candidates"] == ["service:front"]
    legacy, = home_inventory(session, access, port=2222)["endpoints"]
    assert legacy["host"] == "2001:db8::2"


def test_no_stub_or_hidden_evidence_in_filters_or_placement(session, unrestricted_read_access):
    add_sites(session)
    _add(session, "middle", "system")
    _add(session, "child", endpoints=[{"host": "child.example.test", "type": "Web"}])
    _add(session, "front", endpoints=[{"host": "front.example.test", "type": "SSH"}])
    _link(session, "host:desk", "hosts", "system:middle")
    _link(session, "system:middle", "hosts", "service:child")
    _link(session, "service:front", "exposes", "service:child")
    access = unrestricted_read_access(session)
    read = frozenset({Permission.READ, Permission.DISCOVER})
    discover = frozenset({Permission.DISCOVER})
    access = replace(access, policy=PolicySnapshot(
        principal_id=access.principal.id, _grants={},
        _permissions={
            "child": read, "desk": read, "blue": read, "coast": read, "remote": read,
            "middle": discover, "switch": discover, "front": discover, "gate": discover,
        },
    ))
    result = home_inventory(session, access)
    assets = {row["id"]: row for row in result["assets"]}
    assert assets["desk"]["networks"] == ["network:blue"]
    assert assets["desk"]["flags"] == ["missing_attachment"]
    assert not assets["remote"]["uses"] and not assets["remote"]["sites"]
    assert not assets["remote"]["vpn_on"] and not assets["desk"]["route_count"]
    assert not assets["child"]["networks"] and not assets["child"]["proxy_candidates"]
    assert not home_inventory(session, access, network="blue", kind="service")["assets"]
    assert not home_inventory(session, access, port=22)["assets"]
    for hidden in ("mesh", "middle", "switch", "front", "gate"):
        assert hidden not in json.dumps(result).casefold()


def test_statement_count_does_not_scale_with_assets(session, unrestricted_read_access):
    def measure():
        access = unrestricted_read_access(session)
        statements = []

        def capture(_conn, _cursor, sql, *_):
            statements.append(sql)

        engine = session.get_bind()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = home_inventory(session, access)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        return len(result["endpoints"]), len(statements)

    _add(session, "parent", "host", endpoints=[{"type": "SSH", "host": "parent.example.test"}])
    count, queries = measure()
    assert count == 1
    for i in range(12):
        _add(session, f"app-{i}", endpoints=[{"type": "Web", "host": f"app-{i}.example.test"}])
        _link(session, "host:parent", "hosts", f"service:app-{i}")
    assert measure() == (13, queries)
