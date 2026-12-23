"""Network edits must keep stored, agent and monitoring origins aligned."""

import json

import pytest
import test_ui as ui

from blockwart.domain.interfaces import normalize_endpoint, normalize_interface_data
from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.agent import get_agent_object_context
from blockwart.services.catalog import get_object
from blockwart.ui.object_forms import _endpoint_payload

client = ui.client
session_factory = ui.session_factory


@pytest.mark.parametrize(
    ("new_url", "port", "path", "bound"),
    [
        ("https://new.example/app", 443, "/app", False),
        ("https://new.example/", 443, None, False),
        ("https://new.example:9443/app", 9443, "/app", True),
        ("http://new.example", 80, None, True),
    ],
)
def test_network_edit_reconciles_origin(
    client, session_factory, unrestricted_read_access, new_url, port, path, bound
):
    data = normalize_interface_data(
        {
            "schema_version": 1,
            "monitoring": {"enabled": True},
            "endpoints": [
                {
                    "id": "console",
                    "type": "Web",
                    "label": "Console",
                    "url": "https://old.example/admin",
                    "exposure": "vpn",
                },
            ],
            "access_methods": [{"type": "admin_web", "endpoint_id": "console"}] if bound else [],
        },
        kind="service",
    ).data
    with session_factory() as session:
        ui.upsert_object(
            session, CatalogObjectIn(id="edited", kind="service", label="App", data=data)
        )

    response = client.post(
        "/objects/edited/network",
        data={"endpoint_type": "Web", "endpoint_url": new_url, "endpoint_port": "443"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with session_factory() as session:
        persisted = json.loads(session.get(CatalogObject, "edited").data_json)
        stored = get_object(session, "edited").data
        agent = get_agent_object_context(session, "edited", unrestricted_read_access(session))
    (endpoint,) = stored["endpoints"]
    assert endpoint["host"] == "new.example"
    assert endpoint.get("path") == path
    assert endpoint["url"] == new_url
    assert endpoint["protocol"] == new_url.split(":")[0]
    assert endpoint["port"] == port
    assert endpoint["label"] == "Console"
    assert endpoint["exposure"] == "vpn"
    assert endpoint["id"] == "console"
    if bound:
        assert stored["access_methods"] == [{**data["access_methods"][0], "endpoint": new_url}]
        assert persisted["access_methods"] == stored["access_methods"]
    assert agent.hostnames == ["new.example"]
    (projected,) = agent.endpoints
    assert projected.model_dump(exclude_none=True) == endpoint
    resolved = resolve_monitoring_target(stored)
    assert agent.monitoring.target.url == resolved.target.url
    assert resolved.target.host == "new.example"
    assert resolved.target.port == port
    assert resolved.target.path == "/health"
    assert resolved.target.endpoint_id == "console"


def test_absolute_url_controls_conflicting_parts_without_changing_explicit_health_url():
    source = {
        "type": "REST API",
        "url": "https://new.example:8443/v2",
        "host": "old.example",
        "path": "/v1",
        "port": 8080,
        "health_url": "https://status.example/ready",
    }
    canonical = normalize_endpoint(source)
    assert canonical["host"] == "new.example"
    assert canonical["path"] == "/v2"
    assert canonical["port"] == 8443
    assert normalize_endpoint({**source, "url": "https://new.example/"}).get("path") is None
    assert normalize_endpoint({**source, "url": "https://new.example"})["port"] == 8080
    assert resolve_monitoring_target({"endpoints": [source]}).target.url == source["health_url"]


@pytest.mark.parametrize(
    ("old_url", "expected_port"),
    [("https://old.example:8443", 443), ("https://old.example", 8443)],
)
def test_network_edit_distinguishes_inherited_and_separate_ports(old_url, expected_port):
    before = normalize_endpoint(
        {
            "url": old_url,
            "type": "Web",
            "name": "UI",
            "port": 8443,
            "health_url": "https://health.example/ready",
        }
    )
    updated = _endpoint_payload(before, "Web", "https://new.example/app", 8443)
    assert updated == {
        **before,
        "url": "https://new.example/app",
        "host": "new.example",
        "port": expected_port,
        "path": "/app",
    }
