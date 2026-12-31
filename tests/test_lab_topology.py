"""Synthetic browser projections: placement, local network evidence and graph provenance."""

# ruff: noqa: F811
import re
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from network_sites_support import add_sites

from blockwart.domain.auth import GrantScope, Role
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object

PLACEMENT = "/?view=topology"
NETWORK = PLACEMENT + "&topology_mode=network"
SITES = NETWORK + "&network_view=sites"


@pytest.fixture
def lab(root_state, root_client):
    with root_state["session_factory"].begin() as session:
        add_sites(session)
        for key, kind, label in [
            ("ten", "host", "Rack 10"),
            ("two", "host", "Rack 2"),
            ("vm-a", "system", "Node 10"),
            ("vm-z", "system", "Node 2"),
            ("api", "service", "API <example>"),
            ("cache", "service", "Cache"),
            ("retired", "service", "Old"),
        ]:
            upsert_object(session, CatalogObjectIn(
                id=key, kind=kind, label=label,
                lifecycle="retired" if key == "retired" else "active",
                data={"schema_version": 1},
            ))
        for parent, child in (
            ("host:two", "system:vm-a"),
            ("host:two", "system:vm-z"),
            ("system:vm-a", "service:api"),
            ("system:vm-z", "service:cache"),
            ("host:two", "service:retired"),
        ):
            create_relationship(session, from_ref=parent, relation_type="hosts", to_ref=child)
        create_relationship(
            session, from_ref="service:api", relation_type="member_of", to_ref="network:blue",
            metadata={"memberships": [
                {"kind": "segment", "interface": "port-1"},
                {"kind": "segment", "interface": "port-2"},
            ]},
        )
    _login(root_client, root_state["owner_session"])
    return root_client


def scene(client, url):
    response = client.get(url)
    assert response.status_code == 200
    return response.text.split('id="topology-scene"', 1)[1].split('class="topology-zoom"', 1)[0]


def test_natural_placement_counts_and_matching_ancestors(lab):
    page = scene(lab, PLACEMENT)
    assert page.index("Rack 2") < page.index("Rack 10")
    assert page.index("Node 2") < page.index("Node 10")
    assert "Hosts: 2" in page and "Services: 3" in page
    assert 'data-asset-ref="service:retired" data-historical' in page
    assert not re.search(r'data-placement-fold="[^"]+" open', page)
    assert "API &lt;example&gt;" in page and "API <example>" not in page
    search = scene(lab, PLACEMENT + "&q=api&kind=service")
    assert 'data-placement-fold="host:two" open' in search
    assert 'data-placement-fold="system:vm-a" open' in search
    assert "system:vm-z" not in search and "service:cache" not in search
    assert "Hosts: 1" in search and "Services: 1" in search


def test_logical_members_are_not_paths_or_implicitly_inherited(lab):
    url = NETWORK + "&q=blue&kind=network"
    members = scene(lab, url)
    assert "Direct members (2)" in members
    assert "host:desk" in members and "service:api" in members
    assert "port-1" in members and "port-2" in members and "lan0" in members
    for unrelated in ("vm-a", "relay", "network:mesh", "vpn0", "No network path", "Unconnected"):
        assert unrelated not in members
    assert "Direct members (0)" in scene(lab, NETWORK + "&q=legacy")
    membership = scene(lab, NETWORK + "&q=relay")
    assert "Direct segment memberships (3)" in membership and "vpn0" in membership
    assert "No direct or inherited physical attachment" in membership
    assert "No network path" not in membership


def test_switch_separates_upstream_and_downstream_and_keeps_facet_counts(lab):
    url = NETWORK + "&q=switch&kind=network"
    switch = scene(lab, url)
    upstream, downstream = switch.split('data-peers="downstream"')
    assert "network:gate" in upstream and "host:desk" not in upstream
    assert "host:desk" in downstream and "network:gate" not in downstream
    assert "member_of" not in downstream
    filtered = lab.get(url + "&network_category=firewall").text
    assert "No authorized network paths" in filtered
    assert filtered.index("Switch <b>1</b>") < filtered.index("Firewall <b>0</b>")
    for item in ("Firewall <b>0</b>", "Switch <b>1</b>", "Router <b>1</b>"):
        assert item in filtered


def test_site_fallback_uses_ordinary_authorized_connection_targets(lab, root_state):
    owner = unescape(lab.get(SITES + "&q=legacy").text)
    assert "No visible site assignment" in owner
    assert "No site profile is visible" in owner and "/?view=catalog&kind=network" in owner
    assert "No site profile is visible" not in lab.get(SITES).text
    assert "/objects/legacy?" in owner and "&edit=relationship-add#relationship-editor" in owner
    with root_state["session_factory"].begin() as session:
        for key, role in (("legacy", Role.VIEWER), ("blue", Role.VIEWER),
                          ("desk", Role.DISCOVERER)):
            create_object_grant(
                session, principal_id=root_state["human_admin_id"], object_id=key, role=role,
                scope=GrantScope.SELF,
            )
    _login(lab, root_state["admin_session"])
    viewer = unescape(lab.get(SITES + "&q=legacy").text)
    assert "/objects/legacy?" in viewer and "#relationships" in viewer
    assert "&edit=relationship-add" not in viewer
    restricted = scene(lab, NETWORK + "&q=blue")
    assert "Direct members (0)" in restricted
    assert "lan0" not in restricted and "port-1" not in restricted
    assert "host:desk" not in restricted and "service:api" not in restricted


def test_focus_limits_and_current_source_follow_the_recorded_direction(lab):
    page = lab.get("/objects/graph/explore", params={
        "start_ref": "network:switch", "layout": "list", "direction": "incoming",
    }).text
    assert "Focus:" in page and "Shortest visible paths from the focus" in page
    assert "13 nodes including start" in page.split('class="graph-scope"', 1)[1]
    assert "Documented by: host:desk" in page
    assert 'class="graph-source" data-detail-trigger href="/objects/desk"' in page
    assert 'class="graph-source" data-detail-trigger href="/objects/switch"' not in page


def test_logical_detail_links_to_members_and_source_routes_stay_separate(lab):
    detail = unescape(lab.get("/objects/blue").text)
    assert "Logical network" in detail and "/?inventory=assets&network=blue" in detail
    assert "No network path" not in detail
    members = unescape(lab.get("/?inventory=assets&network=blue").text)
    assert 'data-asset-ref="service:api"' in members and 'data-asset-ref="host:desk"' in members
    assert 'data-asset-ref="host:storage"' not in members
    assert "Uplink:" in members and "Routes: 2" in members and "#network-path" in members
    assert "VPN on" in lab.get("/?inventory=assets&role=vpn_access").text
