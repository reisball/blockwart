"""Form defaults must not turn sparse interface rows into unintended edits."""

import json
import re
from html import unescape

import pytest
import test_ui as ui

from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn

client = ui.client
session_factory = ui.session_factory


def _edit_one_row(client, session_factory, data, section, row_list, **changes):
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))

    page = client.get(f"/objects/app?edit={section}")
    assert page.status_code == 200
    before, after = page.text.split(f'data-row-list="{row_list}"', 1)
    controls = before.rsplit("<form", 1)[1] + after.split("</tbody>", 1)[0]
    action = unescape(re.search(r'action="([^"]+)"', controls)[1])
    submitted = {
        name: unescape(value)
        for name, value in re.findall(r'<input [^>]*name="([^"]+)" value="([^"]*)"', controls)
    }
    if section == "network":
        submitted["endpoint_type"] = re.search(r'<option value="([^"]+)" selected', controls)[1]
        assert submitted["endpoint_type"] == "Web"
    else:
        assert submitted["method_type"] == "other"
        assert submitted["method_endpoint"] == "https://app.example:443"
    assert changes.keys() <= submitted.keys()
    response = client.post(action, data={**submitted, **changes}, follow_redirects=False)
    assert response.status_code == 303
    with session_factory() as session:
        return json.loads(session.get(CatalogObject, "app").data_json)


@pytest.mark.parametrize("source", [{"name": "Web", "label": "Console"}, {"label": "Web UI"}])
@pytest.mark.parametrize("address", [{"host": "app.example"}, {"url": "app.example"}])
def test_port_edit_preserves_endpoint_with_display_type(client, session_factory, source, address):
    endpoint = {**source, **address, "protocol": "https", "path": "/admin", "port": 443}
    data = {"schema_version": 1, "endpoints": [endpoint]}
    stored = _edit_one_row(
        client, session_factory, data, "network", "network-endpoints", endpoint_port="8443"
    )
    assert stored["endpoints"] == [{**endpoint, "port": 8443}]


@pytest.mark.parametrize(
    "binding", [{"endpoint_id": "console"}, {"endpoint": "https://app.example:443"}]
)
def test_auth_edit_preserves_untyped_method(client, session_factory, binding):
    endpoint = {
        "id": "console",
        "type": "Web",
        "host": "app.example",
        "protocol": "https",
        "port": 443,
    }
    data = {"schema_version": 1, "endpoints": [endpoint], "access_methods": [binding]}
    stored = _edit_one_row(
        client, session_factory, data, "access", "access-methods", method_auth_mode="token"
    )
    assert stored["endpoints"] == [endpoint]
    assert stored["access_methods"] == [{**binding, "auth_mode": "token"}]


def test_explicit_type_edits_override_display_defaults(client, session_factory):
    endpoint = {
        "id": "console",
        "name": "Web",
        "host": "app.example",
        "protocol": "https",
        "port": 443,
    }
    data = {
        "schema_version": 1,
        "endpoints": [endpoint],
        "access_methods": [{"endpoint_id": "console"}],
    }
    stored = _edit_one_row(
        client, session_factory, data, "access", "access-methods", method_type="admin_web"
    )
    assert stored["access_methods"][0]["type"] == "admin_web"
    stored = _edit_one_row(
        client, session_factory, stored, "network", "network-endpoints", endpoint_type="REST API"
    )
    assert stored["endpoints"][0]["type"] == "REST API"


@pytest.mark.parametrize("address", [{"host": "app.example"}, {"url": "app.example"}])
@pytest.mark.parametrize("source", [{"name": "Web"}, {"type": "Web"}])
@pytest.mark.parametrize("port", [443, 8443])
def test_type_edit_preserves_origin_and_binding(client, session_factory, address, source, port):
    endpoint = {
        **source,
        **address,
        "id": "console",
        "protocol": "https",
        "port": 443,
        "path": "/admin",
    }
    data = {
        "schema_version": 1,
        "monitoring": {"enabled": True},
        "endpoints": [endpoint],
        "access_methods": [{"endpoint_id": "console"}],
    }
    stored = _edit_one_row(
        client,
        session_factory,
        data,
        "network",
        "network-endpoints",
        endpoint_type="REST API",
        endpoint_port=str(port),
    )
    assert stored["endpoints"] == [{**endpoint, "type": "REST API", "port": port}]
    assert stored["access_methods"] == data["access_methods"]
    origin = "https://app.example" + (f":{port}" if port != 443 else "")
    assert resolve_monitoring_target(stored).target.url == f"{origin}/health"
