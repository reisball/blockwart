"""Browser forms for network profiles and their directed catalog links."""

# ruff: noqa: F811
import json
import re

import pytest
from catalog_root_support import (  # noqa: F401
    _asset,
    _login,
    _ui_root_form,
    root_client,
    root_state,
)
from test_relationship_ui import _actor, _correction, _forms, _state

from blockwart.domain.auth import Role
from blockwart.models import CatalogObject
from blockwart.services.catalog import upsert_object


def _network(state, key):
    with state["session_factory"]() as session:
        return json.loads(session.get(CatalogObject, key).data_json)["network"]


def test_direct_and_guided_profile_creation_and_retry(root_client, root_state):
    _login(root_client, root_state["owner_session"])
    for url, site, vpn in (
        ("/?create_root=1&kind=network&lang=en", "Site", "VPN access"),
        ("/?add=1&kind=network&lang=de", "Standort", "VPN-Zugang"),
    ):
        options = (
            root_client.get(url).text.split('name="new_network_category"')[1].split("</select>")[0]
        )
        for role, label in (
            ("site", site),
            ("lan", "LAN"),
            ("overlay", "Overlay"),
            ("vpn_access", vpn),
        ):
            assert re.search(f'value="segment:{role}" *>{label}</option>', options)
    for role, url in (("site", "/roots"), ("vpn_access", "/roots?add=1")):
        data = _ui_root_form(
            root_state,
            object_id=role,
            kind="network",
            new_network_category=f"segment:{role}",
            idempotency_key=f"test-create-profile-{role}",
        )
        invalid = root_client.post(url, data=data | {"object_id": "bad id"})
        assert invalid.status_code == 422
        assert f'value="segment:{role}" selected' in invalid.text
        assert root_client.post(url, data=data, follow_redirects=False).status_code == 303
        assert _network(root_state, role) == {"category": "segment", "topology_v1": {"role": role}}


@pytest.fixture
def catalog(root_client, root_state):
    with root_state["session_factory"].begin() as session:
        for key in (
            "site",
            "lan",
            "overlay",
            "vpn_access",
            "plain",
            "router",
            "switch",
            "gateway",
            "firewall",
        ):
            network = {"category": "segment", "location": "Example"}
            if key in {"router", "switch", "gateway", "firewall"}:
                network["category"] = key
            elif key != "plain":
                network["topology_v1"] = {"role": key}
            upsert_object(
                session, _asset(key, kind="network", data={"schema_version": 1, "network": network})
            )
    _login(root_client, root_state["owner_session"])
    return root_client


def _overview(client, key):
    path = "/objects/" + key
    page = client.get(path + "?edit=overview")
    return next(_forms(page, path))


def test_profile_opt_in_change_clear_and_stale_write(catalog, root_state):
    before = _network(root_state, "plain")
    path, fields, form = _overview(catalog, "plain")
    assert 'name="network_role"' in form
    assert catalog.post(path, data=fields | {"network_role": "invalid"}).status_code == 422
    assert (
        catalog.post(
            path, data=fields | {"network_role": "lan"}, follow_redirects=False
        ).status_code
        == 303
    )
    assert catalog.post(path, data=fields | {"network_role": ""}).status_code == 412
    for current, following in (("lan", "overlay"), ("overlay", "")):
        assert _network(root_state, "plain") == before | {"topology_v1": {"role": current}}
        path, fields, form = _overview(catalog, "plain")
        assert f'value="{current}" selected' in form
        assert (
            catalog.post(
                path, data=fields | {"network_role": following}, follow_redirects=False
            ).status_code
            == 303
        )
    assert _network(root_state, "plain") == before
    path, fields, form = _overview(catalog, "router")
    assert 'name="network_role"' not in form
    assert catalog.post(path, data=fields | {"network_role": "site"}).status_code == 422


def test_sites_defaults_to_network_creation_without_filtering_other_views(catalog):
    sites = "/?view=topology&topology_mode=network&network_view=sites"
    for action in ("add", "create_root"):
        page = catalog.get(f"{sites}&{action}=1")
        assert page.status_code == 200
        options = page.text.split('name="kind" data-kind-select', 1)[1].split("</select>", 1)[0]
        assert 'value="network" selected' in options


@pytest.mark.parametrize("key", ["plain", "lan"])
def test_change_segment_kind_with_empty_profile(catalog, root_state, key):
    path, fields, form = _overview(catalog, key)
    assert 'name="network_role"' in form
    # The browser submits the empty control even for an unprofiled segment.
    if key == "lan":
        rejected = catalog.post(path, data=fields | {"kind": "host", "network_role": "lan"})
        assert rejected.status_code == 422
        assert _network(root_state, key)["topology_v1"] == {"role": "lan"}
    converted = catalog.post(
        path, data=fields | {"kind": "host", "network_role": ""}, follow_redirects=False
    )
    assert converted.status_code == 303
    with root_state["session_factory"]() as session:
        assert session.get(CatalogObject, key).kind == "host"
    assert _network(root_state, key) == {"category": "segment", "location": "Example"}


def _assignments(client, key):
    path = "/objects/" + key
    page = client.get(path + "?edit=relationship-add")
    return {
        data["profile_link"]: (url, data, set(re.findall('<option value="network:([^"]+)"', form)))
        for url, data, form in _forms(page, path + "/relationships")
        if "profile_link" in data
    }


def test_assignment_targets_direction_etags_and_removal(catalog, root_state):
    assert set(_assignments(catalog, "plain")) == set(_assignments(catalog, "lan")) == {"at_site"}
    assert not _assignments(catalog, "overlay")
    assert not _assignments(catalog, "site")
    assert "edit=relationship-add#profile-on_lan" in catalog.get("/objects/router").text
    choices = _assignments(catalog, "router")
    assert choices["at_site"][2] == {"site"}
    assert choices["on_lan"][2] == {"lan"}
    url, stale, _ = choices["on_lan"]
    assert catalog.post(url, data=stale | {"target_ref": "network:plain"}).status_code == 422
    for source, code, target, relation in (
        ("router", "at_site", "site", "related_to"),
        ("router", "on_lan", "lan", "related_to"),
        ("vpn_access", "vpn_on", "gateway", "uses"),
    ):
        url, data, options = _assignments(catalog, source)[code]
        if code == "vpn_on":
            assert options == {"gateway", "firewall", "router"}
        assert data["direction"] == "outbound" and data["relation_type"] == relation
        assert (
            catalog.post(
                url, data=data | {"target_ref": "network:" + target}, follow_redirects=False
            ).status_code
            == 303
        )
        assert ("network:" + source, relation, "network:" + target, "{}") in _state(root_state)[1]
        assert f'data-profile-link="{code}"' in catalog.get("/objects/" + source).text
        if code == "at_site":
            assert catalog.post(url, data=stale | {"target_ref": "network:lan"}).status_code == 412
            assert code not in _assignments(catalog, source)
    url, data, _, _ = _correction(catalog, "network:vpn_access", "uses", "network:gateway")
    assert catalog.post(url, data=data, follow_redirects=False).status_code == 303
    assert "gateway" in _assignments(catalog, "vpn_access")["vpn_on"][2]


def test_assignment_requires_visible_target_and_writable_source(catalog, root_state):
    editor = _actor(
        root_state,
        {
            "router": Role.EDITOR,
            "site": Role.DISCOVERER,
            "lan": Role.VIEWER,
        },
    )
    _login(catalog, editor)
    assert 'name="network_role"' not in catalog.get("/objects/lan?edit=overview").text
    choices = _assignments(catalog, "router")
    assert set(choices) == {"on_lan"}
    url, data, _ = choices["on_lan"]
    denied = catalog.post(
        url, data=data | {"profile_link": "at_site", "target_ref": "network:site"}
    )
    assert denied.status_code == 404
    assert not _state(root_state)[1]


def test_assignment_rechecks_target_profile_and_preserves_omitted_role(catalog, root_state):
    url, fields, _ = _assignments(catalog, "router")["on_lan"]
    path, data, _ = _overview(catalog, "lan")
    updated = catalog.post(path, data=data | {"summary": "Example"}, follow_redirects=False)
    assert updated.status_code == 303
    assert _network(root_state, "lan")["topology_v1"] == {"role": "lan"}
    path, data, _ = _overview(catalog, "lan")
    changed = catalog.post(path, data=data | {"network_role": "site"}, follow_redirects=False)
    assert changed.status_code == 303
    assert catalog.post(url, data=fields | {"target_ref": "network:lan"}).status_code == 422
    assert not _state(root_state)[1]


def test_membership_editor_excludes_site_and_vpn_access(catalog):
    path = "/objects/existing-object"
    page = catalog.get(path + "?edit=relationship-add")
    (form,) = (
        form for _, data, form in _forms(page, path + "/relationships")
        if data["relation_type"] == "member_of"
    )
    assert set(re.findall('<option value="network:([^"]+)"', form)) == {"lan", "overlay", "plain"}
