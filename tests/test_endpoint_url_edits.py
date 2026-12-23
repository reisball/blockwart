"""Network edits must keep stored, agent and monitoring origins aligned."""

import json

import pytest
import test_ui as ui

from blockwart.domain.interfaces import (
    InterfaceContractError,
    normalize_endpoint,
    normalize_interface_data,
)
from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.agent import get_agent_object_context
from blockwart.services.catalog import get_object
from blockwart.ui.object_forms import _apply_endpoint_rows, _endpoint_payload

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


@pytest.mark.parametrize("with_url", [False, True])
@pytest.mark.parametrize(
    ("protocol", "old_port", "submitted_port", "new_type", "expected_protocol", "expected_port"),
    [
        ("https", 443, 443, "REST API", "http", 80),
        ("http", 80, 80, "SSH", "ssh", 22),
        ("https", 8443, 8443, "REST API", "http", 8443),
        ("http", 80, 2222, "SSH", "ssh", 2222),
    ],
)
def test_new_host_and_type_recompute_only_inherited_ports(
    with_url, protocol, old_port, submitted_port, new_type, expected_protocol, expected_port
):
    source = {"type": "Web", "host": "old.example", "protocol": protocol, "port": old_port}
    if with_url:
        source["url"] = source["host"]
    before = normalize_endpoint(source)
    updated = _endpoint_payload(before, new_type, "new.example", submitted_port)
    assert updated == {
        **before,
        "type": new_type,
        "url": "new.example",
        "host": "new.example",
        "protocol": expected_protocol,
        "port": expected_port,
    }
    if new_type == "REST API":
        target = resolve_monitoring_target({"endpoints": [updated]}).target
        suffix = "" if expected_port == 80 else f":{expected_port}"
        assert target.url == f"http://new.example{suffix}/health"


@pytest.mark.parametrize("collision", [False, True])
@pytest.mark.parametrize("with_alias", [False, True])
def test_network_edit_preserves_generated_binding(client, session_factory, collision, with_alias):
    first = {"type": "Web", "host": "app.example", "protocol": "https", "port": 443}
    second = {**first, "host": "app-example"}
    endpoints = [first, second] if collision else [first]
    binding = {"endpoint_id": "web-443-app-example"}
    if with_alias:
        binding["endpoint"] = "https://app.example:443"
    data = {"schema_version": 1, "endpoints": endpoints, "access_methods": [binding]}
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))

    response = client.post(
        "/objects/app/network",
        data={
            "endpoint_type": ["REST API", "Web"] if collision else ["REST API"],
            "endpoint_url": [ep["host"] for ep in endpoints],
            "endpoint_port": ["443"] * len(endpoints),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with session_factory() as session:
        stored = json.loads(session.get(CatalogObject, "app").data_json)
    canonical = normalize_interface_data(stored, kind="service").data
    assert canonical["access_methods"][0]["endpoint"] == "https://app.example:443"
    assert canonical["endpoints"][0]["id"] == binding["endpoint_id"]
    assert stored["endpoints"] == [
        {**first, "type": "REST API", "id": binding["endpoint_id"]},
        *endpoints[1:],
    ]
    assert stored["access_methods"] == [binding]


@pytest.mark.parametrize(
    ("old_host", "new_host", "suffix"),
    [
        ("app.example", "new.example", "-2"),
        ("old.example", "app.example", ""),
        ("app.example", "app.example", "-2"),
    ],
)
def test_earlier_row_edit_cannot_shift_a_later_generated_binding(old_host, new_host, suffix):
    first = {"type": "Web", "host": old_host, "protocol": "https", "port": 443}
    second = {**first, "host": "app-example"}
    bound_id = f"web-443-app-example{suffix}"
    data = {"endpoints": [first, second], "access_methods": [{"endpoint_id": bound_id}]}
    rows = [{"type": "Web", "url": host, "port": "443"} for host in (new_host, second["host"])]
    _apply_endpoint_rows(data, rows, None)
    normalized = normalize_interface_data(data, kind="service").data
    assert normalized["endpoints"][1]["id"] == bound_id
    assert normalized["access_methods"][0]["endpoint"] == "https://app-example:443"
    if old_host == new_host:
        assert data["endpoints"] == [first, second]


def test_generated_binding_port_edit_refreshes_only_existing_bound_alias():
    endpoint = {"type": "Web", "host": "app.example", "protocol": "https", "port": 443}
    binding = {"endpoint_id": "web-443-app-example"}
    standalone = {"endpoint": "https://app.example:443"}
    data = {
        "endpoints": [endpoint],
        "access_methods": [{**binding, **standalone}, dict(binding), dict(standalone)],
    }
    _apply_endpoint_rows(data, [{"type": "Web", "url": "app.example", "port": "8443"}], None)
    assert data["access_methods"] == [
        {**binding, "endpoint": "https://app.example:8443"},
        binding,
        standalone,
    ]
    assert normalize_interface_data(data, kind="service").data["endpoints"][0]["port"] == 8443


def test_duplicate_urls_do_not_consume_a_generated_binding_suffix():
    first = {"type": "Web", "url": "https://app.example"}
    last = {"type": "Web", "url": "https://app-example"}
    binding = {"endpoint_id": "web-443-app-example-2"}
    data = {"endpoints": [first, dict(first), last], "access_methods": [binding]}
    rows = [{"type": "Web", "url": first["url"]}] * 2 + [{"type": "REST API", "url": last["url"]}]
    _apply_endpoint_rows(data, rows, None)
    assert data["endpoints"] == [
        first,
        first,
        {**last, "type": "REST API", "id": binding["endpoint_id"]},
    ]
    normalized = normalize_interface_data(data, kind="service").data
    assert normalized["access_methods"][0]["endpoint"] == last["url"]


def test_clearing_bound_row_cannot_transfer_binding_to_colliding_row():
    first = {"type": "Web", "host": "app.example"}
    second = {"type": "Web", "host": "app-example"}
    binding = {"endpoint_id": "web-80-app-example"}
    data = {"endpoints": [first, second], "access_methods": [binding]}
    _apply_endpoint_rows(data, [{}, {"type": "Web", "url": second["host"]}], None)
    with pytest.raises(InterfaceContractError, match="references a missing endpoint"):
        normalize_interface_data(data, kind="service")


@pytest.mark.parametrize(
    "submitted_urls",
    [
        ["https://app.example", "https://old.example", "https://app.example"],
        ["https://new.example", "https://old.example"],
    ],
)
def test_network_edit_rejects_rebinding_to_previously_duplicate_url(
    client, session_factory, submitted_urls
):
    old = {"type": "Web", "url": "https://old.example"}
    app = {"type": "Web", "url": "https://app.example"}
    bound_id = "web-443-app-example"
    # The duplicate URL hides the explicit ID, so the last row owns the binding.
    data = {
        "schema_version": 1,
        "endpoints": [old, {**old, "id": bound_id}, app],
        "access_methods": [{"endpoint_id": bound_id}],
    }
    canonical = normalize_interface_data(data, kind="service").data
    assert canonical["access_methods"][0]["endpoint"] == app["url"]
    with session_factory() as session:
        ui.upsert_object(session, CatalogObjectIn(id="app", kind="service", label="App", data=data))
        stored = session.get(CatalogObject, "app")
        before = (stored.revision, stored.data_json)

    response = client.post(
        "/objects/app/network",
        data={"endpoint_type": ["Web"] * len(submitted_urls), "endpoint_url": submitted_urls},
        follow_redirects=False,
    )
    assert response.status_code == 422
    with session_factory() as session:
        stored = session.get(CatalogObject, "app")
        assert (stored.revision, stored.data_json) == before


def test_suppressed_explicit_id_does_not_block_edit_of_bound_row():
    old = {"type": "Web", "url": "https://old.example"}
    app = {"type": "Web", "url": "https://app.example"}
    bound_id = "web-443-app-example"
    endpoints = [old, {**old, "id": bound_id}, app]
    data = {"endpoints": endpoints, "access_methods": [{"endpoint_id": bound_id}]}
    updated = {**app, "url": "https://new.example"}
    _apply_endpoint_rows(data, [old, old, updated], None)
    assert data["endpoints"] == [*endpoints[:2], {**updated, "id": bound_id}]
    canonical = normalize_interface_data(data, kind="service").data
    assert canonical["access_methods"][0]["endpoint"] == updated["url"]
