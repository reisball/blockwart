"""Graph client contracts before changing the read path (#426)."""

# ruff: noqa: F811 -- pytest injects imported fixtures by name.
import json

import pytest
from catalog_root_support import _authorization, _login, root_client, root_state  # noqa: F401
from sqlalchemy.orm import sessionmaker
from test_device_commands import _device
from test_mcp_agent_workflows import agent, anyio_backend  # noqa: F401
from test_network_topology import _install_topology
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object


@pytest.fixture(params=["sqlite", pytest.param("postgresql", marks=PG_SKIP)])
def alembic_session_factory(request):
    if request.param == "sqlite":
        return request.getfixturevalue("alembic_database").sessions
    return sessionmaker(bind=request.getfixturevalue("migrated_pg_engine"), autoflush=False)


@pytest.fixture
def graph(root_state):
    # The scoped API/MCP account and the browser account see the same subset.
    # Only the direct uplink is visible; the primary path goes through mesh-node.
    state = root_state
    with state["session_factory"]() as session, transaction(session):
        _install_topology(session)
        for device, parent in (
            ("usb-hub", "host:topology-host"),
            ("visible-sensor", "device:usb-hub"),
            ("private-sensor", "device:usb-hub"),
        ):
            upsert_object(session, _device(device))
            create_relationship(
                session,
                from_ref=f"device:{device}",
                relation_type="attached_to",
                to_ref=parent,
                metadata={"link_kind": "usb", "note": f"Link for {device}"},
            )
        for principal in (state["scoped_id"], state["human_admin_id"]):
            for object_id in (
                "topology-host",
                "topology-system",
                "topology-service",
                "edge-switch",
                "core-router",
                "usb-hub",
                "visible-sensor",
            ):
                create_object_grant(
                    session,
                    principal_id=principal,
                    object_id=object_id,
                    role=Role.VIEWER,
                    scope=GrantScope.SELF,
                )


async def _read_graph(client, agent, state, endpoint, anchor, hidden):
    headers = _authorization(state["scoped_token"])
    tool = "get_" + endpoint.replace("-", "_")
    path = f"objects/{anchor}/{endpoint}"
    # Positive control: the concealed branch really exists in the same graph.
    owner = client.get(f"/api/v1/{path}", headers=_authorization(state["owner_token"]))
    assert owner.status_code == 200
    assert hidden in {node["id"] for node in owner.json()["nodes"]}

    payload = await agent(tool, object_id=anchor)
    assert hidden not in json.dumps(payload)
    assert all(node["visibility"] == "detail" for node in payload["nodes"])
    # Both MCP tools use v1; only network topology has a separate agent route.
    prefixes = ("v1", "agent") if endpoint == "network-topology" else ("v1",)
    for prefix in prefixes:
        response = client.get(f"/api/{prefix}/{path}", headers=headers)
        assert response.status_code == 200
        assert response.json() == payload
        denied = client.get(f"/api/{prefix}/objects/{hidden}/{endpoint}", headers=headers)
        assert denied.status_code == 404
        assert denied.json()["error"]["code"] == "not_found"
        assert hidden not in denied.text
    error = await agent(tool, object_id=hidden, error="not_found")
    assert hidden not in json.dumps(error)
    return payload


@pytest.mark.anyio
async def test_inherited_network_path(graph, root_client, root_state, agent):
    network = await _read_graph(
        root_client, agent, root_state, "network-topology", "topology-service", "mesh-node"
    )
    refs = [
        "service:topology-service",
        "system:topology-system",
        "host:topology-host",
        "network:edge-switch",
        "network:core-router",
    ]
    assert [node["ref"] for node in network["nodes"]] == sorted(refs)
    assert len(network["edges"]) == 4
    assert {key: value for key, value in network.items() if key not in ("nodes", "edges")} == {
        "object_ref": refs[0],
        "resolution": "inherited",
        "resolution_source": "placement_host",
        "resolution_source_ref": refs[2],
        "placement_path": [refs[2], refs[1]],
        "status": "complete",
        "truncated": False,
        "paths": [{"refs": refs, "status": "complete"}],
    }

    _login(root_client, root_state["admin_session"])
    page = root_client.get(
        "/?view=topology&topology_mode=network&q=topology-service&kind=service&services=1"
    )
    assert page.status_code == 200
    assert "Inherited attachment" in page.text
    assert page.text.index("Core Router") < page.text.index("Topology Service")
    assert "Mesh Node" not in page.text and "mesh-node" not in page.text
    assert "Alternative path 2" not in page.text


@pytest.mark.anyio
async def test_device_chain(graph, root_client, root_state, agent):
    chain = await _read_graph(
        root_client, agent, root_state, "device-graph", "usb-hub", "private-sensor"
    )
    assert set(chain) == {"object_ref", "nodes", "edges", "upstream_path", "downstream_refs"}
    assert chain["object_ref"] == "device:usb-hub"
    assert chain["upstream_path"] == ["host:topology-host", "network:edge-switch"]
    assert chain["downstream_refs"] == ["device:visible-sensor"]
    assert [node["ref"] for node in chain["nodes"]] == [
        "device:usb-hub",
        "device:visible-sensor",
        "host:topology-host",
        "network:edge-switch",
    ]
    assert len(chain["edges"]) == 3
    assert chain["edges"][1] == {
        "from_ref": "device:visible-sensor",
        "to_ref": "device:usb-hub",
        "relation_type": "attached_to",
        "metadata": {"link_kind": "usb", "note": "Link for visible-sensor"},
    }

    _login(root_client, root_state["admin_session"])
    page = root_client.get("/?view=topology&kind=device")
    assert page.status_code == 200
    assert page.text.index("Usb Hub") < page.text.index("Visible Sensor")
    assert "Link for visible-sensor" in page.text
    assert "Private Sensor" not in page.text and "private-sensor" not in page.text
