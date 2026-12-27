"""Existing clients and new graph reads on the installed PostgreSQL schema."""

# ruff: noqa: F811
import json

import pytest
from catalog_root_support import _authorization, root_client, root_state  # noqa: F401
from sqlalchemy.orm import sessionmaker
from test_graph_baseline_clients import graph  # noqa: F401
from test_graph_transactions import graph_engine  # noqa: F401
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401
from test_postgresql_compat_regressions import migrated_pg_engine, pg_database_name  # noqa: F401
from test_project_records import project  # noqa: F401


@pytest.fixture
def alembic_session_factory(graph_engine):
    return sessionmaker(bind=graph_engine, autoflush=False)


def _get(client, state, prefix, **params):
    return client.get(
        f"/api/{prefix}/graph", params=params, headers=_authorization(state["scoped_token"])
    )


@pytest.mark.parametrize("prefix", ["v1", "agent"])
def test_graph_contract(graph, root_client, root_state, prefix):
    start = {"start_ref": "host:topology-host"}
    assert root_client.get(f"/api/{prefix}/graph", params=start).status_code == 401
    result = _get(root_client, root_state, prefix, **start, direction="impact", depth=1)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["observed"] is False
    assert data["truncated"] == ["depth"]
    assert {node["ref"] for node in data["nodes"]} == {"system:topology-system"}
    assert set(data["nodes"][0]) == {"ref", "revision"}
    assert all(not step["incoming"] for path in data["paths"] for step in path)
    assert not any(
        key in result.text for key in ("instance", "field", "mesh-node", "private-sensor")
    )
    for ref in ("device:private-sensor", "device:missing"):
        response = _get(root_client, root_state, prefix, start_ref=ref)
        assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"
        assert ref not in response.text
    for extra in (
        {"direction": "raw"},
        {"depth": 5},
        {"max_paths": 0},
        {"max_nodes": 513},
        {"relations": ["unknown"]},
        {"timeout_ms": 5001},
        {"sql": "invalid"},
    ):
        assert _get(root_client, root_state, prefix, **start, **extra).status_code == 422


@pytest.mark.anyio
async def test_equivalent_reads(graph, root_client, root_state, agent):
    for options in [
        {"start_ref": "host:topology-host", "direction": "impact", "depth": 1},
        {"start_ref": "host:topology-host", "direction": "both", "max_paths": 1},
        {
            "start_ref": "device:usb-hub",
            "direction": "incoming",
            "relations": ["catalog.attached_to", "catalog.hosts"],
        },
    ]:
        answer = await agent("query_graph", **options)
        assert "private-sensor" not in json.dumps(answer)
        for prefix in ("agent", "v1"):
            assert _get(root_client, root_state, prefix, **options).json() == answer
    for ref in ("device:missing", "device:private-sensor"):
        error = await agent("query_graph", start_ref=ref, error="not_found")
        assert ref not in json.dumps(error)


@pytest.mark.anyio
async def test_existing_views_after_migration(graph, root_client, root_state, agent):
    from test_graph_baseline_clients import test_device_chain, test_inherited_network_path

    await test_inherited_network_path(graph, root_client, root_state, agent)
    await test_device_chain(graph, root_client, root_state, agent)


@pytest.mark.anyio
async def test_two_equal_proofs_and_hidden_sibling(graph_engine, root_client, root_state, agent):
    from sqlalchemy.orm import Session
    from test_graph_transactions import _asset

    from blockwart.domain.auth import GrantScope, Role
    from blockwart.services.access import create_object_grant
    from blockwart.services.catalog import create_relationship, upsert_object

    with Session(graph_engine) as session, session.begin():
        for key in ("entry", "left", "right", "secret", "end"):
            upsert_object(session, _asset(key), write_audit=False)
            if key != "secret":
                create_object_grant(
                    session,
                    principal_id=root_state["scoped_id"],
                    object_id=key,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )
        for key in ("left", "right", "secret"):
            for src, dst in (("entry", key), (key, "end")):
                create_relationship(
                    session,
                    from_ref="service:" + src,
                    to_ref="service:" + dst,
                    relation_type="depends_on",
                )
    params = {"start_ref": "service:entry", "relations": ["catalog.depends_on"]}
    result = await agent("query_graph", **params)
    assert len(result["nodes"]) == 3
    assert len(result["paths"]) == 4
    assert [p[-1]["source"]["ref"] for p in result["paths"] if len(p) == 2] == [
        "service:left",
        "service:right",
    ]
    assert "secret" not in json.dumps(result) and not result["truncated"]
    for prefix in ("agent", "v1"):
        assert _get(root_client, root_state, prefix, **params).json() == result


class TestBeforeMigration:
    @pytest.fixture
    def alembic_session_factory(self, migrated_pg_engine):
        return sessionmaker(bind=migrated_pg_engine, autoflush=False)

    def test_graph_requires_installation(self, root_client, root_state):
        for prefix in ("agent", "v1"):
            response = _get(root_client, root_state, prefix, start_ref="host:existing-object")
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "service_unavailable"


@pytest.mark.anyio
@pytest.mark.parametrize("direction", ["impact", "incoming"])
@pytest.mark.parametrize("binding", ["parent", "evidence"])
async def test_filtered_project_lookahead(
    graph_engine, project, root_client, root_state, agent, direction, binding
):
    """A filtered-out link back to a frontier record must not lose the first hop."""
    from sqlalchemy.orm import Session
    from test_graph_transactions import _asset
    from test_project_management import make, requirement

    from blockwart.domain.auth import GrantScope, Role
    from blockwart.services.access import create_object_grant
    from blockwart.services.catalog import create_relationship, upsert_object

    with Session(graph_engine) as session, session.begin():
        for key in ("consumer", "provider"):
            upsert_object(session, _asset(key), write_audit=False)
        create_relationship(
            session,
            from_ref="service:consumer",
            to_ref="service:provider",
            relation_type="depends_on",
        )
        for key in (project, "consumer", "provider"):
            create_object_grant(
                session,
                principal_id=root_state["scoped_id"],
                object_id=key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
    first = requirement(root_client, root_state, related_objects=["service:provider"])
    link = {"parent_id": first["id"]}
    if binding == "evidence":
        link = {
            "item_type": "evidence",
            "evidence": {
                "requirement_id": first["id"],
                "requirement_revision": first["requirement_revision"],
                "criteria": ["component"],
                "outcome": "pass",
                "subject": "Build 42",
                "scope": "Component only",
                "source_url": "https://example.org/runs/7",
                "observed_at": "2026-10-23T10:00:00Z",
            },
        }
    second = make(
        root_client, root_state, "Linked item", related_objects=["service:consumer"], **link
    )
    params = {
        "start_ref": "service:provider",
        "direction": direction,
        "relations": ["catalog.depends_on", "project.references"],
    }
    for depth in (1, 2):
        response = _get(root_client, root_state, "v1", **params, depth=depth)
        assert response.status_code == 200, response.text
        result = response.json()
        expected = {("service:consumer", None), ("project:work", first["id"])}
        if depth == 2:
            expected.add(("project:work", second["id"]))
        assert {(n["ref"], n.get("record_id")) for n in result["nodes"]} == expected
        assert result["truncated"] == (["depth"] if depth == 1 else [])
        assert _get(root_client, root_state, "agent", **params, depth=depth).json() == result
        assert await agent("query_graph", **params, depth=depth) == result


def test_internal_graph_lookup_is_not_a_missing_start(graph, root_client, root_state, monkeypatch):
    def broken_lookup(*args, **kwargs):
        raise KeyError("internal-record-id")

    monkeypatch.setattr("blockwart.api.routes.graph.query_graph", broken_lookup)
    for prefix in ("v1", "agent"):
        response = _get(root_client, root_state, prefix, start_ref="host:topology-host")
        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        assert "internal-record-id" not in response.text
