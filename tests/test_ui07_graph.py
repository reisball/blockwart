"""Visible, version-bound network annotations on the explorer's existing proofs."""

# ruff: noqa: F811
import json
from html import unescape

import pytest
from catalog_root_support import _login, root_client, root_state  # noqa: F401
from starlette.requests import Request

from blockwart.domain.auth import GrantScope, Role
from blockwart.models import CatalogObject, Relationship
from blockwart.services.access import create_object_grant, revoke_object_grant
from blockwart.services.graph import Node
from blockwart.services.graph_walk import Step
from blockwart.services.identity import create_human_principal, issue_browser_session
from blockwart.ui.graph_explorer import _network_labels
from blockwart.ui.i18n import translation_context


@pytest.fixture
def networks(root_state, root_client):
    with root_state["session_factory"]() as session, session.begin():
        viewer = create_human_principal(
            session, login="site.viewer", display_name="Reader", password="synthetic-site-test"
        )
        browser = issue_browser_session(session, principal_id=viewer.id, ttl_seconds=3600)
        visible = {}
        for key, role in (
            ("edge", ""),
            ("local", "lan"),
            ("office", "site"),
            ("old", ""),
            ("remote", "vpn_access"),
            ("fabric", "overlay"),
            ("hidden", "site"),
        ):
            network = {"category": "router" if key == "edge" else "segment"}
            if role:
                network["topology_v1"] = {"role": role}
            session.add(
                CatalogObject(
                    id=key,
                    kind="network",
                    label="LAN" if key == "old" else f"Label {key}",
                    status="active",
                    lifecycle="active",
                    health="unknown",
                    data_json=json.dumps({"schema_version": 1, "network": network}),
                    summary="not-in-the-graph",
                )
            )
            session.flush()
            if key != "hidden":
                grant = create_object_grant(
                    session,
                    principal_id=viewer.id,
                    object_id=key,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
                visible[key] = grant.id
        for source, relation, target in (
            ("edge", "related_to", "local"),
            ("edge", "related_to", "office"),
            ("edge", "related_to", "old"),
            ("edge", "related_to", "hidden"),
            ("local", "related_to", "office"),
            ("remote", "uses", "edge"),
        ):
            session.add(
                Relationship(
                    from_ref="network:" + source,
                    relation_type=relation,
                    to_ref="network:" + target,
                )
            )
    _login(root_client, browser)
    return visible


def _translator(lang):
    request = Request({"type": "http", "headers": [], "query_string": f"lang={lang}".encode()})
    return translation_context(request)["t"]


def _graph(client, key="edge", **params):
    response = client.get(
        "/objects/graph/explore", params={"start_ref": "network:" + key, **params}
    )
    assert response.status_code == 200
    return unescape(response.text)


@pytest.mark.parametrize("lang", ["en", "de"])
def test_profiled_and_legacy_networks_share_one_visible_graph(networks, root_client, lang):
    t = _translator(lang)
    page = _graph(root_client, lang=lang)
    for role in ("lan", "site", "vpn_access"):
        assert f'class="graph-role">{t("sites.role." + role)}<' in page
    assert page.count('class="graph-role"') == 3
    assert 'data-caption="Label local"' in page and 'data-caption="LAN"' in page
    assert "network:hidden" not in page and "Label hidden" not in page
    assert "not-in-the-graph" not in page and "topology_v1" not in page
    for meaning in ("at_site", "on_lan", "vpn_on"):
        assert f'data-association="{meaning}"' in page
        assert f'<strong>{t("sites.link." + meaning)}</strong>' in page
    assert f'<strong>{t("graph.catalog.related_to")}</strong>' in page
    assert "/?view=catalog&kind=network&selected=network%3Alocal" in page
    assert (
        "/?view=topology&topology_mode=network&network_view=sites&selected=network%3Aedge" in page
    )
    assert t("sitegraph.map") in page and t("sitegraph.table") in page
    isolated = _graph(root_client, "fabric", lang=lang)
    assert f'class="graph-role">{t("sites.role.overlay")}<' in isolated
    assert t("graph.empty") in isolated


def test_reverse_proof_and_revoke(networks, root_state, root_client):
    page = _graph(root_client, "office", layout="list", direction="incoming")
    t = _translator("en")
    meaning = t("sites.link.at_site")
    assert "Recorded edge: network:local" in page and "(Reverse)" in page
    assert f"<strong>{meaning}</strong> (catalog.related_to) network:office" in page
    with root_state["session_factory"]() as session, session.begin():
        assert revoke_object_grant(session, grant_id=networks["office"])
    after = _graph(root_client)
    assert "office" not in after and 'data-association="at_site"' not in after
    assert 'data-association="on_lan"' in after


def test_changed_revisions_and_reused_ids_are_not_ordinary_segments(networks, root_state):
    with root_state["session_factory"]() as session, session.begin():
        local = session.get(CatalogObject, "local")
        office = session.get(CatalogObject, "office")
        site = Node(office.instance_id, "network:office", office.revision)
        for stale in (
            Node(local.instance_id, "network:local", local.revision + 1),
            Node("previous-instance", "network:local", local.revision),
        ):
            step = Step(stale, "catalog.related_to", site, True, stale, None)
            roles, links = _network_labels(session, (site, stale), ((step,),))
            assert roles == {site: "site"} and not links
        local.data_json = json.dumps(
            {"network": {"category": "segment", "topology_v1": {"role": "unsupported"}}}
        )
        session.flush()
        node = Node(local.instance_id, "network:local", local.revision)
        roles, _ = _network_labels(session, (node,), ())
        assert not roles.get(node)
