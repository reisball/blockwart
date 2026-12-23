"""A host displayed in the network URL field is not itself a URL edit."""

import json
import re
from html import unescape

import pytest
import test_ui as ui

from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import get_object
from blockwart.ui.object_forms import _endpoint_payload

client = ui.client
session_factory = ui.session_factory

HOST_ENDPOINT = {
    "id": "console",
    "type": "Web",
    "label": "Console",
    "host": "console.example",
    "protocol": "https",
    "port": 443,
    "transport": "tcp",
    "path": "/admin",
    "exposure": "vpn",
}


@pytest.mark.parametrize("bound", [False, True])
def test_network_host_roundtrip_preserves_origin_and_binding(client, session_factory, bound):
    data = {
        "schema_version": 1,
        "monitoring": {"enabled": True},
        "endpoints": [HOST_ENDPOINT],
    }
    if bound:
        data["access_methods"] = [
            {
                "type": "admin_web",
                "endpoint_id": "console",
                "endpoint": "https://console.example:443",
            }
        ]
    with session_factory() as session:
        ui.upsert_object(
            session, CatalogObjectIn(id="console-app", kind="service", label="App", data=data)
        )

    page = client.get("/objects/console-app?edit=network")
    assert page.status_code == 200
    controls = page.text.split('data-row-list="network-endpoints"', 1)[0].rsplit("<form", 1)[1]
    action = unescape(re.search(r'action="([^"]+)"', controls)[1])
    assert "/objects/console-app/network" in action
    row = page.text.split('data-row-list="network-endpoints"', 1)[1].split("</tbody>", 1)[0]
    submitted = {
        name: unescape(value)
        for name, value in re.findall(r'<input [^>]*name="([^"]+)" value="([^"]*)"', controls + row)
    }
    submitted["endpoint_type"] = re.search(r'<option value="([^"]+)" selected', row)[1]
    assert submitted["endpoint_url"] == "console.example"
    assert submitted["endpoint_port"] == "443"
    assert submitted["endpoint_type"] == "Web"
    assert submitted["if_match"]
    response = client.post(action, data=submitted, follow_redirects=False)
    assert response.status_code == 303

    with session_factory() as session:
        stored = get_object(session, "console-app").data
    assert resolve_monitoring_target(stored).target.url == "https://console.example/health"
    assert stored["endpoints"] == [HOST_ENDPOINT]
    assert stored.get("access_methods") == data.get("access_methods")


def test_host_fallback_keeps_sparse_fields_without_adding_url_or_port():
    endpoint = {"type": "Web", "host": "console.example", "protocol": "https", "path": "/admin"}
    assert _endpoint_payload(endpoint, "Web", endpoint["host"], "") == endpoint


def test_replacing_host_with_absolute_url_refreshes_parts():
    updated = _endpoint_payload(HOST_ENDPOINT, "Web", "http://new.example:8080/", "443")
    assert updated == {
        **{key: value for key, value in HOST_ENDPOINT.items() if key != "path"},
        "url": "http://new.example:8080/",
        "host": "new.example",
        "protocol": "http",
        "port": 8080,
    }


def test_host_fallback_still_rejects_invalid_port():
    with pytest.raises(ValueError, match="port"):
        _endpoint_payload(HOST_ENDPOINT, "Web", HOST_ENDPOINT["host"], "65536")


@pytest.mark.parametrize("with_url", [False, True])
@pytest.mark.parametrize("port", [443, 8443, None])
def test_network_independent_port_preserves_https_and_path(client, session_factory, with_url, port):
    endpoint = dict(HOST_ENDPOINT)
    if with_url:
        endpoint["url"] = endpoint["host"]
    method = {
        "type": "admin_web",
        "endpoint_id": "console",
        "endpoint": endpoint.get("url", "https://console.example:443"),
    }
    data = {
        "schema_version": 1,
        "monitoring": {"enabled": True},
        "endpoints": [endpoint],
        "access_methods": [method],
    }
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))

    response = client.post(
        "/objects/app/network",
        data={
            "endpoint_type": "Web",
            "endpoint_url": "console.example",
            "endpoint_port": str(port or ""),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with session_factory() as session:
        stored = json.loads(session.get(CatalogObject, "app").data_json)
    expected_origin = "https://console.example" + (":8443" if port == 8443 else "")
    assert resolve_monitoring_target(stored).target.url == expected_origin + "/health"
    expected = dict(endpoint)
    if port is None:
        del expected["port"]
    else:
        expected["port"] = port
    assert stored["endpoints"] == [expected]
    alias = endpoint.get("url", f"https://console.example:{port or 443}")
    assert stored["access_methods"] == [{**method, "endpoint": alias}]


@pytest.mark.parametrize("with_url", [False, True])
def test_bare_host_change_does_not_supersede_protocol_or_path(with_url):
    endpoint = dict(HOST_ENDPOINT)
    if with_url:
        endpoint["url"] = endpoint["host"]
    updated = _endpoint_payload(endpoint, "Web", "new.example", "443")
    assert updated["host"] == "new.example"
    assert updated["protocol"] == "https"
    assert updated["path"] == "/admin"
    assert updated["port"] == 443
