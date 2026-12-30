from pathlib import Path

import pytest
from api_client_support import client as client
from fastapi.testclient import TestClient
from ownership_support import ensure_seed_owner

from blockwart.db.session import transaction
from blockwart.models import CatalogObject, Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.seeds import import_seed_file

SEED_PATH = Path(__file__).resolve().parents[1] / "seeds" / "pilot_objects.yaml"


@pytest.fixture
def session_factory(alembic_session_factory):
    with alembic_session_factory() as session:
        with transaction(session):
            import_seed_file(session, SEED_PATH, owner_principal_id=ensure_seed_owner(session))
    return alembic_session_factory


@pytest.fixture
def resolved_asset_graph(session_factory) -> None:
    objects = [
        CatalogObject(
            id="baremetal-01",
            kind="host",
            label="Bare Metal 01",
            status="active",
            lifecycle="active",
            health="unknown",
            summary="Physical host.",
            data_json=(
                '{"schema_version": 1, "network": {'
                '"hostnames": ["baremetal-01"], '
                '"addresses": [{"ip": "10.20.0.10"}]}, '
                '"source_references": [{"label": "CMDB", "uri": "cmdb://baremetal-01"}]}'
            ),
        ),
        CatalogObject(
            id="runtime-01",
            kind="system",
            label="Runtime 01",
            status="active",
            lifecycle="active",
            health="healthy",
            summary="Runtime hosted on bare metal.",
            data_json=(
                '{"schema_version": 1, "network": {"hostnames": ["runtime-01"], '
                '"addresses": [{"ip": "10.20.0.20"}]}}'
            ),
        ),
        CatalogObject(
            id="runtime-api",
            kind="service",
            label="Runtime API",
            status="active",
            lifecycle="active",
            health="healthy",
            summary="Service on the runtime.",
            data_json=(
                '{"schema_version": 1, "endpoints": [{"type": "REST API", '
                '"url": "https://10.20.0.20:8443/api", '
                '"host": "10.20.0.20", "port": 8443, "protocol": "https"}]}'
            ),
        ),
        CatalogObject(
            id="auth",
            kind="service",
            label="Auth",
            status="active",
            lifecycle="active",
            health="unknown",
            summary="Authentication dependency.",
            data_json='{"schema_version": 1}',
        ),
        CatalogObject(
            id="hardware-console",
            kind="service",
            label="Hardware Console",
            status="active",
            lifecycle="active",
            health="unknown",
            summary="Service running directly on hardware.",
            data_json=(
                '{"schema_version": 1, '
                '"endpoints": [{"type": "Web", "url": "https://10.20.0.10:9443", '
                '"host": "10.20.0.10", "port": 9443}]}'
            ),
        ),
        CatalogObject(
            id="unassigned-service",
            kind="service",
            label="Unassigned Service",
            status="inactive",
            lifecycle="planned",
            health="unknown",
            summary="Inventory item without placement.",
            data_json=(
                '{"schema_version": 1, "placement": {'
                '"state": "unassigned", "reason": "Pending decision"}}'
            ),
        ),
    ]
    relationships = [
        Relationship(
            from_ref="host:baremetal-01",
            relation_type="hosts",
            to_ref="system:runtime-01",
        ),
        Relationship(
            from_ref="system:runtime-01",
            relation_type="hosts",
            to_ref="service:runtime-api",
        ),
        Relationship(
            from_ref="host:baremetal-01",
            relation_type="hosts",
            to_ref="service:hardware-console",
        ),
        Relationship(
            from_ref="service:runtime-api",
            relation_type="depends_on",
            to_ref="service:auth",
        ),
    ]
    with session_factory() as session:
        session.add_all([*objects, *relationships])
        session.commit()


def test_agent_search_returns_summaries_only(client: TestClient) -> None:
    response = client.get("/api/agent/search?q=brieftraeger&kind=system")

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] >= 1
    first = payload["results"][0]
    assert first["ref"] == "system:brieftraeger"
    assert first["label"] == "Brieftraeger"
    assert "data" not in first
    assert "relationships" not in first
    assert not {"decision_status", "applies_to"} & set(first)


@pytest.mark.parametrize(
    "path", ["/api/agent/search", "/api/agent/context", "/api/v1/objects", "/api/v1/context"]
)
def test_catalog_search_rejects_removed_decision_filters(client: TestClient, path: str) -> None:
    # Without a filter this seeded catalog returns results. An obsolete
    # constraint must never be treated as an unfiltered request.
    for params in (
        {"kind": "decision"},
        {"decision_status": "accepted"},
        {"applies_to": "system:brieftraeger"},
        {"related_object": "decision:example"},
    ):
        response = client.get(path, params=params)
        assert response.status_code == 422, params
        assert response.json()["error"]["code"] == "validation_error"


def test_agent_object_context_includes_relationships_and_credential_refs(
    client: TestClient,
) -> None:
    response = client.get("/api/agent/objects/brieftraeger")

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 1
    obj = payload["objects"][0]
    assert obj["ref"] == "system:brieftraeger"
    assert obj["etag"] == response.headers["etag"] == f'"rev-{obj["revision"]}"'
    assert obj["relationships"]
    assert "credential_reference:brieftraeger-ssh-login" in obj["credential_references"]


def test_agent_context_limit_and_kind_filter(client: TestClient) -> None:
    response = client.get("/api/agent/context?q=brieftraeger&kind=service&limit=2")

    assert response.status_code == 200
    payload = response.json()
    assert payload["count"] == 2
    assert all(obj["kind"] == "service" for obj in payload["objects"])


def test_agent_filters_and_returns_canonical_provenance(
    client: TestClient,
    session_factory,
) -> None:
    with session_factory() as session:
        upsert_object(
            session,
            CatalogObjectIn(
                id="stale-manual",
                kind="service",
                label="Stale Manual",
                data={"schema_version": 1},
                provenance={
                    "source_type": "manual",
                    "source_ref": "operator:Kai",
                    "verified_at": "2025-01-01T00:00:00Z",
                    "stale_after": "2025-02-01T00:00:00Z",
                    "manual_override": True,
                },
            ),
        )
        session.commit()

    response = client.get(
        "/api/agent/search",
        params={"source_type": "manual", "stale": "true"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["filters"]["source_type"] == "manual"
    assert payload["filters"]["stale"] is True
    result = next(item for item in payload["results"] if item["id"] == "stale-manual")
    assert result["provenance"]["source_ref"] == "operator:Kai"
    assert result["provenance"]["is_stale"] is True


def test_agent_namespace_is_read_only(client: TestClient) -> None:
    response = client.post(
        "/api/agent/objects/n8n",
        json={"label": "should not write"},
    )

    assert response.status_code == 405


def test_agent_output_redacts_secret_shaped_data(client: TestClient, session_factory) -> None:
    with session_factory() as session:
        session.add(
            CatalogObject(
                id="unsafe-import",
                kind="system",
                label="Unsafe Import",
                status="active",
                lifecycle="active",
                health="unknown",
                summary="Bypassed validation to prove agent output sanitization.",
                data_json='{"schema_version": 1, "password": "super-secret-value"}',
            )
        )
        session.commit()

    response = client.get("/api/agent/objects/unsafe-import")

    assert response.status_code == 200
    text = response.text
    assert "super-secret-value" not in text
    assert "[redacted-secret-field]" in text


def test_agent_context_resolves_host_system_service_path(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    response = client.get("/api/agent/objects/runtime-api")

    assert response.status_code == 200
    obj = response.json()["objects"][0]
    assert obj["parent"]["ref"] == "system:runtime-01"
    assert obj["placement_state"] == "assigned"
    assert [node["ref"] for node in obj["parent_path"]] == [
        "host:baremetal-01",
        "system:runtime-01",
    ]
    assert obj["ips"] == ["10.20.0.20"]
    assert obj["primary_endpoint"]["port"] == 8443
    assert obj["primary_endpoint"] == {
        "id": "rest-api-8443-10-20-0-20",
        "type": "REST API",
        "label": None,
        "url": "https://10.20.0.20:8443/api",
        "host": "10.20.0.20",
        "port": 8443,
        "path": "/api",
        "protocol": "https",
        "transport": "tcp",
        "exposure": "unknown",
        "health_url": None,
    }
    assert obj["lifecycle"] == "active"
    assert obj["health"] == "healthy"
    assert obj["dependencies"] == {
        "upstream": ["service:auth"],
        "downstream": [],
    }
    assert obj["updated_at"]


def test_catalog_rest_and_agent_api_return_the_same_canonical_parent_path(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    catalog_response = client.get("/api/objects/runtime-api")
    agent_response = client.get("/api/agent/objects/runtime-api")

    assert catalog_response.status_code == 200
    assert agent_response.status_code == 200
    catalog_path = [
        node["ref"] for node in catalog_response.json()["parent_path"]
    ]
    agent_path = [
        node["ref"]
        for node in agent_response.json()["objects"][0]["parent_path"]
    ]
    assert catalog_path == agent_path == [
        "host:baremetal-01",
        "system:runtime-01",
    ]


def test_agent_context_uses_canonical_seed_service_placement(client: TestClient) -> None:
    response = client.get("/api/agent/objects/n8n-web-ui")

    assert response.status_code == 200
    obj = response.json()["objects"][0]
    assert obj["parent"]["ref"] == "system:n8n"
    assert [node["ref"] for node in obj["parent_path"]] == ["system:n8n"]
    assert "system_id" not in obj["data"]
    assert any(
        relationship == {
            "from_ref": "system:n8n",
            "relation_type": "hosts",
            "to_ref": "service:n8n-web-ui",
        }
        for relationship in obj["relationships"]
    )


def test_agent_context_resolves_direct_hardware_service_and_children(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    service_response = client.get("/api/agent/objects/hardware-console")
    host_response = client.get("/api/agent/objects/baremetal-01")

    assert service_response.status_code == 200
    service = service_response.json()["objects"][0]
    assert service["parent"]["ref"] == "host:baremetal-01"
    assert [node["ref"] for node in service["parent_path"]] == ["host:baremetal-01"]

    assert host_response.status_code == 200
    host = host_response.json()["objects"][0]
    assert host["placement_state"] == "root"
    child_refs = {child["ref"] for child in host["children"]}
    assert child_refs == {"system:runtime-01", "service:hardware-console"}
    assert host["source_references"] == [
        {"label": "CMDB", "uri": "cmdb://baremetal-01"}
    ]


def test_agent_context_keeps_unassigned_asset_explicit(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    response = client.get("/api/agent/objects/unassigned-service")

    assert response.status_code == 200
    obj = response.json()["objects"][0]
    assert obj["placement_state"] == "unassigned"
    assert obj["parent"] is None
    assert obj["parent_path"] == []
    assert obj["children"] == []
    assert obj["ips"] == []
    assert obj["primary_endpoint"] is None


def test_agent_search_summaries_include_parent_ip_and_primary_endpoint(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    response = client.get("/api/agent/search?q=runtime-api&kind=service")

    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["parent"]["ref"] == "system:runtime-01"
    assert result["ips"] == ["10.20.0.20"]
    assert result["primary_endpoint"]["url"] == "https://10.20.0.20:8443/api"


def test_agent_search_supports_structured_asset_filters(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    response = client.get(
        "/api/agent/search",
        params={
            "kind": "service",
            "parent": "host:baremetal-01",
            "ip": "10.20.0.20",
            "port": 8443,
            "endpoint_type": "REST API",
            "protocol": "https",
            "exposure": "unknown",
            "status": "active",
            "lifecycle": "active",
            "health": "healthy",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["filters"] == {
        "parent": "host:baremetal-01",
        "ip": "10.20.0.20",
        "port": 8443,
        "endpoint_type": "REST API",
        "protocol": "https",
        "exposure": "unknown",
        "status": "active",
        "lifecycle": "active",
        "health": "healthy",
    }
    assert [result["ref"] for result in payload["results"]] == ["service:runtime-api"]
    assert client.get(
        "/api/agent/search",
        params={"lifecycle": "production"},
    ).status_code == 422


def test_agent_context_query_uses_the_same_structured_filters(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    response = client.get(
        "/api/agent/context",
        params={"kind": "host", "ip": "10.20.0.10", "status": "active"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["filters"]["ip"] == "10.20.0.10"
    assert [obj["ref"] for obj in payload["objects"]] == ["host:baremetal-01"]


def test_agent_routes_remain_get_only(
    client: TestClient,
    resolved_asset_graph: None,
) -> None:
    openapi = client.app.openapi()
    agent_paths = {
        path: methods for path, methods in openapi["paths"].items() if path.startswith("/api/agent")
    }

    assert agent_paths
    assert all(set(methods) == {"get"} for methods in agent_paths.values())
    assert client.put("/api/agent/objects/runtime-api", json={}).status_code == 405
    assert client.delete("/api/agent/objects/runtime-api").status_code == 405
