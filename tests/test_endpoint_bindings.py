"""Stable endpoint bindings in normalized reads and interface migrations."""

import json

import pytest

from blockwart.db.session import transaction
from blockwart.domain.interfaces import InterfaceContractError, normalize_interface_data
from blockwart.domain.monitoring import resolve_monitoring_target
from blockwart.models import CatalogObject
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
