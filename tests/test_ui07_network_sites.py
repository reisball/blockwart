"""Projection tests for the site table, connection list and focusable routes."""

import json
import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from network_sites_support import add_sites

from blockwart.domain.auth import GrantScope, Role
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object

MAP = "/?view=topology&topology_mode=network&network_view=sites"
TABLE = "/?view=catalog&kind=network"


def visible_assets(page):
    assert page.status_code == 200
    payload = page.text.split("window.BLOCKWART_EXPLORER_ASSETS = ", 1)[1]
    return set(json.JSONDecoder().raw_decode(payload)[0])


@pytest.fixture
def inventory(root_client, root_state):  # noqa: F811
    with root_state["session_factory"].begin() as session:
        add_sites(session)
        for key in ("coast", "blue", "red", "guest", "hill", "gate", "mesh", "desk",
                    "relay", "storage", "switch", "remote", "legacy"):
            create_object_grant(
                session, principal_id=root_state["human_admin_id"], object_id=key,
                role=Role.VIEWER, scope=GrantScope.SELF,
            )
    _login(root_client, root_state["admin_session"])
    return root_client


def test_occurrences_and_route_semantics(inventory):
    table = inventory.get(TABLE)
    board = inventory.get(MAP)
    assert visible_assets(board) == visible_assets(table)
    assert table.text.count('data-asset-ref="host:relay"') == 3
    assert 'data-tree-parent="/network:coast/network:blue/network:gate"' in table.text
    assert 'data-tree-parent="/network:hill/network:red"' in table.text
    assert 'data-tree-parent="/unassigned"' in table.text
    assert 'data-edge-kind="uplinks_to"' in board.text
    assert 'data-edge-kind="attached_to"' in board.text
    assert 'data-edge-kind="vpn_on"' in board.text
    assert board.text.count('data-destination="host:storage"') == 1
    assert board.text.count('data-destination=""') == 1
    assert "198.51.100.0/24" in board.text and "192.0.2.42/32" in board.text
    assert 'data-site-board' not in inventory.get("/?view=topology&topology_mode=network").text


@pytest.mark.parametrize("mode", ["placement", "network"])
def test_site_switch_preserves_host_paths_without_implicit_type_filter(inventory, mode):
    board = inventory.get(MAP + "&q=Desktop")
    switcher = board.text.split('class="topology-mode-switch"', 1)[1].split("</nav>", 1)[0]
    href = next(
        unescape(link) for link in re.findall(r'href="([^"]+)"', switcher)
        if f"topology_mode={mode}" in link
    )
    assert "host:desk" in visible_assets(inventory.get(href))
    assert parse_qs(urlsplit(href).query) == {
        "view": ["topology"], "topology_mode": [mode], "q": ["Desktop"],
    }


@pytest.mark.parametrize("source", [TABLE, MAP])
def test_network_member_detail_keeps_site_context_and_graph_selection(inventory, source):
    page = inventory.get("/objects/relay" + source[1:])
    assert "host:relay" in visible_assets(page)
    assert 'selectedRef: "host:relay"' in page.text
    if source == MAP:
        assert 'data-lens="sites" aria-current="page"' in page.text
        assert 'class="network-filter-toolbar"' not in page.text
        assert 'class="topology-types"' not in page.text


def test_search_keeps_only_relevant_context(inventory):
    refs = visible_assets(inventory.get(TABLE + "&q=Relay"))
    assert "network:hill" in refs and "network:mesh" in refs
    assert "host:relay" in refs and "network:coast" not in refs
    assert not visible_assets(inventory.get(MAP + "&q=no-match-here"))
    assert "host:storage" in visible_assets(inventory.get(MAP + "&q=Desktop"))


def test_discovery_does_not_reveal_members_or_routes(root_client, root_state):  # noqa: F811
    with root_state["session_factory"].begin() as session:
        add_sites(session)
        for key, role in (("desk", Role.VIEWER), ("mesh", Role.DISCOVERER),
                          ("gate", Role.DISCOVERER), ("blue", Role.VIEWER)):
            create_object_grant(
                session, principal_id=root_state["human_admin_id"],
                object_id=key, role=role, scope=GrantScope.SELF,
            )
    _login(root_client, root_state["admin_session"])
    for url in (MAP, TABLE):
        page = root_client.get(url)
        assert "network:blue" in visible_assets(page)
        for hidden in ("network:coast", "host:relay", "network:remote", "network:hill",
                       "vpn0", "192.0.2.42", "data-site-route", "data-site-group=\"cross\""):
            assert hidden not in page.text


@pytest.mark.parametrize("visible_parent", [True, False])
def test_route_service_shows_only_authorized_placement_context(
    inventory, root_state, visible_parent,  # noqa: F811
):
    with root_state["session_factory"].begin() as session:
        for key, kind in (("virtual", "system"), ("tunnel", "service"), ("other", "service")):
            upsert_object(session, CatalogObjectIn(
                id=key, kind=kind, label=key, data={"schema_version": 1},
            ))
            if key != "virtual" or visible_parent:
                create_object_grant(
                    session, principal_id=root_state["human_admin_id"], object_id=key,
                    role=Role.VIEWER, scope=GrantScope.SELF,
                )
        for parent, child in (("host:relay", "system:virtual"),
                              ("system:virtual", "service:tunnel"),
                              ("system:virtual", "service:other")):
            create_relationship(session, from_ref=parent, to_ref=child, relation_type="hosts")
        create_relationship(
            session, from_ref="host:desk", relation_type="routes_via", to_ref="service:tunnel",
            metadata={"routes": [{"destination": "2001:db8::8/128"}]},
        )
    board = inventory.get(MAP + "&lang=en")
    assert 'data-via="service:tunnel"' in board.text
    assert "service:other" not in visible_assets(board)
    assert ("Network via Relay" in board.text) is visible_parent
    table = inventory.get(TABLE)
    assert table.text.count('data-asset-ref="service:tunnel"') == (3 if visible_parent else 1)
    if not visible_parent:
        assert "system:virtual" not in table.text


def test_detail_links_describe_both_ends_of_vpn_assignment(inventory):
    for obj in ("gate", "remote"):
        page = inventory.get(f"/objects/{obj}?lang=en")
        assert 'data-profile-link="vpn_on"' in page.text


def test_plain_segments_keep_members_without_claiming_physical_links(
    inventory, root_state,  # noqa: F811
):
    with root_state["session_factory"].begin() as session:
        upsert_object(session, CatalogObjectIn(
            id="extra", kind="host", label="Other",
            data={"network": {"addresses": [{"ip": "192.0.2.42"}]}},
        ))
        create_object_grant(
            session, principal_id=root_state["human_admin_id"], object_id="extra",
            role=Role.VIEWER, scope=GrantScope.SELF,
        )
        create_relationship(
            session, from_ref="host:extra", relation_type="member_of",
            to_ref="network:legacy",
            metadata={"memberships": [{"kind": "segment", "interface": "old0"}]},
        )
    board = inventory.get(MAP)
    assert "host:extra" in visible_assets(board)
    assert 'data-destination="host:storage"' not in board.text
    assert 'data-destination="host:extra"' not in board.text
    assert 'data-tree-parent="/unassigned/network:legacy"' in inventory.get(TABLE).text
