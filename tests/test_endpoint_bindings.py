"""Stable endpoint bindings in normalized reads and interface migrations."""

import json

import pytest

from blockwart.db.session import transaction
from blockwart.domain.interfaces import InterfaceContractError, normalize_interface_data
from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.interface_migration import (
    apply_interface_migration_plan,
    build_interface_migration_plan,
)


def _service(capability, method, port):
    return {
        "schema_version": 1,
        "endpoints": [{"id": "listener", "type": capability, "host": "app.example", "port": port}],
        "access_methods": [{"type": method, "endpoint_id": "listener"}],
    }


@pytest.mark.parametrize(
    ("capability", "method", "port", "alias"),
    [
        ("SSH", "ssh", 2222, "ssh://app.example:2222"),
        ("HTTP", "admin_web", 8080, "http://app.example:8080"),
    ],
)
def test_host_port_binding_survives_normalization(capability, method, port, alias):
    first = normalize_interface_data(_service(capability, method, port), kind="service")
    assert first.data["access_methods"][0]["endpoint"] == alias
    repeated = normalize_interface_data(first.data, kind="service")
    assert [endpoint["id"] for endpoint in repeated.data["endpoints"]] == ["listener"]
    assert repeated.data["access_methods"][0]["endpoint_id"] == "listener"
    assert repeated.data == first.data
    assert repeated.diagnostics == ()
    if capability == "HTTP":
        assert resolve_monitoring_target(first.data).target.url == "http://app.example:8080/health"


@pytest.mark.parametrize(
    ("raw", "access", "capability", "url"),
    [
        ("ssh", "ssh", "SSH", "ssh://host.example"),
        ("SSH", "ssh", "SSH", "ssh://host.example"),
        (" ssh ", "ssh", "SSH", "ssh://host.example"),
        (" WEB ", "admin_web", "Web", "https://host.example"),
        (" Api ", "admin_api", "REST API", "https://host.example/api"),
        ("other", "other", "TCP", "tcp://host.example:1234"),
    ],
)
def test_promotion_uses_canonical_access_type(raw, access, capability, url):
    def promote(method):
        return normalize_interface_data(
            {"access_methods": [{"type": method, "endpoint": url}]}, kind="service"
        )

    first = promote(raw)
    assert first.data["access_methods"][0]["type"] == access
    assert first.data["endpoints"][0]["type"] == capability
    assert first.data == promote(access).data
    repeated = normalize_interface_data(first.data, kind="service")
    assert repeated.data == first.data
    assert not repeated.changed


@pytest.mark.parametrize(
    ("host", "port", "alias"),
    [
        ("2001:db8::1", 22, "ssh://[2001:db8::1]:22"),
        ("[2001:db8::1]", 22, "ssh://[2001:db8::1]:22"),
        ("2001:db8::1", None, "tcp://[2001:db8::1]"),
        ("192.0.2.1", 22, "ssh://192.0.2.1:22"),
        ("host.example", 22, "ssh://host.example:22"),
    ],
)
def test_generated_alias_round_trip(host, port, alias):
    data = _service("SSH" if port else "TCP", "ssh" if port else "other", port)
    data["endpoints"][0]["host"] = host
    first = normalize_interface_data(data, kind="service")
    assert first.data["access_methods"][0]["endpoint"] == alias
    repeated = normalize_interface_data(first.data, kind="service")
    assert repeated.data == first.data
    assert not repeated.changed
    data["access_methods"][0]["endpoint"] = alias
    assert normalize_interface_data(data, kind="service").data == first.data


@pytest.mark.parametrize(
    ("port", "legacy", "canonical"),
    [
        (22, "ssh://2001:db8::1:22", "ssh://[2001:db8::1]:22"),
        (None, "tcp://2001:db8::1", "tcp://[2001:db8::1]"),
    ],
)
def test_legacy_ipv6_alias_is_canonical_on_write(alembic_session_factory, port, legacy, canonical):
    data = _service("SSH" if port else "TCP", "ssh" if port else "other", port)
    data["endpoints"][0]["host"] = "2001:db8::1"
    if port is None:
        del data["endpoints"][0]["port"]
    data["access_methods"][0]["endpoint"] = legacy
    result = normalize_interface_data(data, kind="service")
    assert result.data["access_methods"][0]["endpoint"] == canonical
    assert not normalize_interface_data(result.data, kind="service").changed

    payload = CatalogObjectIn(id="app", kind="service", label="App", data=data)
    with alembic_session_factory() as session, transaction(session):
        upsert_object(session, payload)
    with alembic_session_factory() as session:
        stored = json.loads(session.get(CatalogObject, "app").data_json)
    assert stored["access_methods"] == [{**data["access_methods"][0], "endpoint": canonical}]


@pytest.mark.parametrize(
    ("alias", "url"),
    [
        ("ssh://2001:db8::1:2222", None),
        ("ssh://2001:db8::2:22", None),
        (" ssh://2001:db8::1:22 ", None),
        ("ssh://2001:db8::1:22", "ssh://[2001:db8::1]:22/path"),
    ],
)
def test_legacy_ipv6_alias_must_match_generated_value(alias, url):
    data = _service("SSH", "ssh", 22)
    data["endpoints"][0]["host"] = "2001:db8::1"
    if url:
        data["endpoints"][0]["url"] = url
    data["access_methods"][0]["endpoint"] = alias
    with pytest.raises(InterfaceContractError, match="endpoint_id does not match"):
        normalize_interface_data(data, kind="service")


def test_ipv6_alias_keeps_explicit_url_and_rejects_different_port():
    data = _service("SSH", "ssh", 22)
    endpoint = data["endpoints"][0]
    endpoint["host"] = "2001:db8::1"
    data["access_methods"][0]["endpoint"] = "ssh://[2001:db8::1]:2222"
    with pytest.raises(InterfaceContractError, match="endpoint_id does not match"):
        normalize_interface_data(data, kind="service")
    endpoint["url"] = data["access_methods"][0]["endpoint"] = "ssh://[2001:db8::1]/path"
    result = normalize_interface_data(data, kind="service")
    assert result.data["access_methods"][0]["endpoint"] == endpoint["url"]


def test_binding_disambiguates_identical_aliases():
    data = _service("Web", "admin_web", 8080)
    data["endpoints"].append({"id": "api", "type": "REST API", "url": "http://app.example:8080"})
    data["access_methods"].append({"type": "admin_api", "endpoint_id": "api"})
    first = normalize_interface_data(data, kind="service")
    assert normalize_interface_data(first.data, kind="service").data == first.data


def test_host_port_migration_converges(alembic_session_factory):
    with alembic_session_factory() as session:
        session.add(
            CatalogObject(
                id="app",
                kind="service",
                label="App",
                status="active",
                lifecycle="active",
                health="unknown",
                data_json=json.dumps(_service("HTTP", "admin_web", 8080)),
            )
        )
        session.commit()
        plan = build_interface_migration_plan(session)
        with transaction(session):
            assert apply_interface_migration_plan(session, plan) == 1

    with alembic_session_factory() as session:
        repeated = build_interface_migration_plan(session)
        assert repeated.changed_objects == 0
        assert repeated.diagnostics == ()


def test_conflicting_alias_cannot_silently_rebind_access():
    data = _service("SSH", "ssh", 2222)
    data["access_methods"][0]["endpoint"] = "ssh://other.example:2222"
    with pytest.raises(InterfaceContractError, match="endpoint_id does not match"):
        normalize_interface_data(data, kind="service")
