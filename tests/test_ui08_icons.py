"""An explorer icon conveys authorized facts, never inferred names or hidden data."""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest
from starlette.requests import Request

from blockwart.schemas.catalog import CatalogObjectOut, CatalogObjectStubOut
from blockwart.services.graph import Node
from blockwart.services.queries import CatalogBrowseReadModel, build_explorer_read_model
from blockwart.services.read_access import ReadAccess
from blockwart.ui.graph_explorer import _network_labels
from blockwart.ui.object_icons import icon_key, object_icon_key
from blockwart.ui.rendering import templates
from blockwart.ui.routes import _empty_form, _index_template_context


@pytest.mark.parametrize(
    ("kind", "data", "expected"),
    [
        ("network", {"network": {"category": "router"}}, "router"),
        ("network", {"network": {"category": "switch"}}, "switch"),
        ("network", {"network": {"category": "access_point"}}, "access_point"),
        (
            "network",
            {"network": {"category": "segment", "topology_v1": {"role": "vpn_access"}}},
            "vpn",
        ),
        ("network", {"network": {"category": "segment"}}, "network"),
        ("host", {"hardware": {"model": "Raspberry Pi 5"}}, "raspberry_pi"),
        ("host", {"hardware": {"manufacturer": "Synology", "model": "DS224+"}}, "nas"),
        ("host", {"hardware": {"model": "Rack server"}}, "host"),
        ("system", {"platform": "VM", "tags": ["docker"]}, "vm"),
        ("system", {"type": "lxc", "labels": ["docker"]}, "lxc"),
        ("system", {"platform": "Docker"}, "docker"),
        ("system", {"type": "device", "tags": ["raspberry-pi"]}, "raspberry_pi"),
        ("service", {"labels": ["nas"]}, "service"),
        ("device", {"device": {"model": ["Raspberry Pi"]}}, "device"),
        ("network", {"network": {"category": ["switch"]}}, "network"),
    ],
)
def test_object_icon(kind, data, expected):
    obj = SimpleNamespace(visibility="detail", label="Docker router NAS", kind=kind, data=data)
    assert object_icon_key(obj) == expected
    icon = templates.get_template("_object_icon.html").module.object_icon(obj)
    svg = ElementTree.fromstring(icon)
    assert svg.tag == "svg" and svg.get("data-icon") == expected
    assert svg.get("width") == svg.get("height") == "17"
    assert svg.get("aria-hidden") == "true" and svg.get("focusable") == "false"
    assert svg.find("path").get("d") and "Docker router NAS" not in icon


def test_stub_and_unknown_fallbacks_do_not_depend_on_names_or_render_untrusted_paths():
    stub = CatalogObjectStubOut(id="router", kind="network", label="Router")
    draw = templates.get_template("_object_icon.html").module.object_icon
    assert draw(stub) == draw("network")
    assert draw('"><script>') == draw("unknown")
    assert icon_key("host", {"summary": "NAS", "labels": ["NAS backup"]}) == "host"


@pytest.mark.parametrize(
    ("view", "sites"), [("catalog", False), ("topology", False), ("topology", True)]
)
def test_icon_in_existing_name_slot_across_views(view, sites):
    request = Request(
        dict(type="http", method="GET", headers=[], path="/", query_string=b"lang=en")
    )
    request.state.read_access = Mock(spec=ReadAccess)
    request.state.read_access.principal = Mock()
    request.state.read_access.principal.may_create_root_kind.return_value = False
    objects = [
        CatalogObjectOut.model_construct(
            id="edge",
            kind="network",
            label="Edge",
            data={"network": {"category": "router"}},
            revision=1,
        ),
        CatalogObjectStubOut(id="other", kind="network", label="Switch"),
    ]
    model = CatalogBrowseReadModel(
        objects=objects,
        all_objects=objects,
        systems=[],
        relation_targets=objects,
        create_parent_instances={},
        display_names={obj.id: obj.label for obj in objects},
        object_counts=Counter(network=2),
        health_counts=Counter(unknown=1),
        total_objects=2,
        explorer=build_explorer_read_model(objects, [], include_sites=sites),
        _relationships=[],
    )
    context = _index_template_context(
        request,
        model,
        q="",
        kind="",
        view=view,
        form=_empty_form(),
        error=None,
        show_create_form=False,
        can_write_enabled=False,
        topology_mode="network" if sites else "placement",
    )
    html = templates.TemplateResponse(request, "index.html", context=context).body.decode()
    assert "/static/object_icons.css?v=" in html
    assert 'data-icon="switch"' not in html
    row = html.split('data-asset-ref="network:edge"', 1)[1]
    assert row.index('data-icon="router"') < row.index("<strong>Edge")
    if view == "catalog":
        assert row.index('class="node-icon network"') < row.index('data-icon="router"')
        assert row.index('class="asset-name"') < row.index("</td>")


def test_graph_icons_share_the_revision_bound_profile_lookup():
    switch = Node("a", "network:edge", 3)
    machine = Node("b", "system:guest", 5)
    stale = Node("c", "host:old", 2)
    record = Node("d", "project:one", 1, "record", "item")
    session = Mock()
    session.execute.return_value = [
        SimpleNamespace(instance_id="a", revision=3, category="switch", profile=None),
        SimpleNamespace(
            instance_id="b",
            revision=5,
            platform="LXC",
            type=None,
            labels=[],
            tags=[],
            manufacturer=None,
            model=None,
            hardware_category=None,
            device_manufacturer=None,
            device_model=None,
            device_category=None,
        ),
    ]
    icons = {}
    roles, _ = _network_labels(session, (switch, machine, stale, record), (), icon_keys=icons)
    session.execute.assert_called_once()
    assert roles == {switch: ""}
    assert icons == {switch: "switch", machine: "lxc"}
