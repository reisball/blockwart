"""Projection and URL contracts shared by both topology modes and the inspector."""

from html import unescape
from pathlib import Path
from urllib.parse import urlencode

from jinja2 import Environment, FileSystemLoader, StrictUndefined


def render(mode, **groups):
    templates = Path(__file__).parents[1] / "src/blockwart/ui/templates"
    template = Environment(
        autoescape=True, loader=FileSystemLoader(templates), undefined=StrictUndefined
    ).get_template("_topology.html")
    query = urlencode({"view": "topology", "q": "A & B", "topology_mode": mode})
    document = template.render(
        view="topology",
        topology_mode=mode,
        detail_mode=False,
        detail_query_string=query,
        selected_asset_ref="",
        q="A & B",
        kind="",
        object_kinds=("host", "system", "service", "device", "network"),
        health_counts={},
        network_categories=("switch",),
        network_category="",
        include_inherited_services=False,
        t=lambda key, **values: key,
        explorer={
            "standalone_systems": [],
            "standalone_services": [],
            "networks": [],
            "device_chains": [],
            **groups,
        },
    )
    assert document.count('id="main-content"') == 1
    assert document.count("data-inspect-body") == 1
    return unescape(document), query


def test_restricted_placement_requires_only_the_authorized_stub_fields():
    def stub(kind):
        return {
            "kind": kind,
            "id": kind,
            "ref": f"{kind}:{kind}",
            "label": kind,
            "visibility": "stub",
        }

    document, query = render(
        "placement",
        clusters=[
            {
                "host": stub("host"),
                "systems": [{"system": stub("system"), "services": []}],
                "direct_services": [stub("service")],
            }
        ],
    )
    for kind in ("host", "system", "service"):
        assert f'data-inspect-url="/objects/{kind}?{query}"' in document
    assert document.count("auth.restricted_short") >= 3
    assert "topology-components" not in document
    assert 'class="topology-children"' in document


def test_network_path_nodes_keep_inspection_context_and_resolution():
    def node(kind):
        return {
            "visibility": "detail",
            "kind": kind,
            "ref": f"{kind}:{kind}",
            "label": kind,
            "id": kind,
            "health": "healthy",
            "lifecycle": "active",
            "address": "",
            "endpoint": "",
            "summary": "",
        }

    group = {
        "anchor": node("service"),
        "status": "complete",
        "resolution": "inherited",
        "resolution_source_ref": "system:system",
        "truncated": False,
        "paths": [
            {
                "status": "complete",
                "rows": [
                    {"asset": node("network"), "relation_type": "", "metadata": {}},
                    {
                        "asset": node("system"),
                        "relation_type": "attached_to",
                        "metadata": {"source_interface": "eth0"},
                    },
                    {"asset": node("service"), "relation_type": "hosts", "metadata": {}},
                ],
            }
        ],
    }
    document, query = render("network", network_path_groups=[group])
    assert document.count(f'data-inspect-url="/objects/service?{query}"') == 2
    assert f'data-inspect-url="/objects/network?{query}"' in document
    assert "network_topology.resolution_inherited" in document
    assert "device.source_interface: eth0" in document
