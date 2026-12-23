"""Synthetic #419 transport checks with the existing authenticated device catalog."""

import json

import pytest
from test_device_commands import (
    device_command_client,  # noqa: F401
    device_command_state,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.mcp.server import TOOL_DEFINITIONS, call_tool
from blockwart.mcp.tool_support import ToolInputError
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object

SOURCE = "host-device-parent"
TOOL = "blockwart.get_network_path"
PATH = f"/objects/{SOURCE}/network-path"


@pytest.fixture
def client(device_command_client, device_command_state):  # noqa: F811
    _, _, token = device_command_state
    device_command_client.headers["Authorization"] = f"Bearer {token}"
    return device_command_client


def _read(client, **params):
    def fetch(path, query):
        assert path == f"/api/v1{PATH}"
        assert query == params
        response = client.get(path, params=query)
        assert response.status_code == 200, response.text
        return response.json()

    mcp = call_tool(TOOL, {"object_id": SOURCE, **params}, fetcher=fetch)
    assert mcp["isError"] is False
    agent = client.get(f"/api/agent{PATH}", params=params)
    assert agent.status_code == 200
    assert agent.json() == json.loads(mcp["content"][0]["text"])
    return agent.json()


def test_network_path_contract_and_relationship_roundtrip(client):
    assert TOOL_DEFINITIONS[TOOL]["annotations"]["readOnlyHint"] is True
    assert _read(client) == {
        "object_ref": f"host:{SOURCE}",
        "destination": None,
        "status": "inventory",
        "memberships": [],
        "routes": [],
    }

    def request(method, path, body, headers):
        response = client.request(method, path, json=body, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    membership = {"kind": "overlay", "interface": "vpn0"}
    routes = [
        {"destination": "192.0.2.42/32", "egress_interface": "eth0", "snat": False},
        {"destination": "2001:db8::/32"},
    ]
    edges = {
        "member_of": ("network:net-segment-parent", {"memberships": [membership]}),
        "routes_via": ("service:service-device-parent", {"routes": routes}),
    }
    source_path = f"/api/v1/objects/{SOURCE}"
    for relation, (target, metadata) in edges.items():
        created = call_tool(
            "blockwart.create_relationship",
            {
                "object_id": SOURCE,
                "if_match": client.get(source_path).headers["etag"],
                "from_ref": f"host:{SOURCE}",
                "relation_type": relation,
                "to_ref": target,
                "metadata": metadata,
            },
            requester=request,
        )
        assert json.loads(created["content"][0]["text"])["metadata"] == metadata
    stored = client.get(f"{source_path}/relationships").json()["items"]
    for relation, (_, metadata) in edges.items():
        assert [r["metadata"] for r in stored if r["relation_type"] == relation] == [metadata]

    inventory = _read(client)
    assert inventory["destination"] is None
    assert inventory["memberships"] == [
        {
            **membership,
            "source_ref": f"host:{SOURCE}",
            "network_ref": "network:net-segment-parent",
            "inherited": False,
        }
    ]
    for ip, route in zip(("192.0.2.42", "2001:db8::1"), routes, strict=True):
        match = _read(client, destination=ip)
        assert match["status"] == "matched"
        assert match["destination"] == ip
        assert match["routes"] == [
            {**route, "source_ref": f"host:{SOURCE}", "via_ref": "service:service-device-parent"}
        ]
        assert match["routes"][0] in inventory["routes"]
    assert _read(client, destination="192.0.2.43")["status"] == "no_match"

    for relation, (target, metadata) in edges.items():
        deleted = call_tool(
            "blockwart.delete_relationship",
            {
                "object_id": SOURCE,
                "if_match": client.get(source_path).headers["etag"],
                "from_ref": f"host:{SOURCE}",
                "relation_type": relation,
                "to_ref": target,
            },
            requester=request,
        )
        assert json.loads(deleted["content"][0]["text"])["metadata"] == metadata
    assert _read(client)["routes"] == []
    assert _read(client)["memberships"] == []


def test_network_path_hides_unreadable_route_and_source(client, alembic_session_factory):
    with alembic_session_factory() as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="hidden-router",
                kind="service",
                label="Hidden router",
                data={"schema_version": 1},
            ),
        )
        create_relationship(
            session,
            from_ref=f"host:{SOURCE}",
            relation_type="routes_via",
            to_ref="service:hidden-router",
            metadata={"routes": [{"destination": "192.0.2.42/32"}]},
        )
    assert _read(client)["routes"] == []
    result = _read(client, destination="192.0.2.42")
    assert result["status"] == "no_match"
    assert result["routes"] == []
    for api in ("v1", "agent"):
        for key in ("hidden-router", "system-device-parent", "missing"):
            response = client.get(f"/api/{api}/objects/{key}/network-path")
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "not_found"
            assert key not in response.text


def test_network_path_rejects_bad_destinations_without_echo(client):
    for api in ("v1", "agent"):
        for value in ("not-a-host.invalid", "192.0.2.0/24", "fe80::1%scope", "x" * 46):
            response = client.get(f"/api/{api}{PATH}", params={"destination": value})
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "validation_error"
            assert value not in response.text
    for value in ("", "x" * 46, 42):
        with pytest.raises(ToolInputError):
            call_tool(
                TOOL,
                {"object_id": SOURCE, "destination": value},
                fetcher=lambda *_: pytest.fail("invalid argument forwarded"),
            )


@pytest.mark.parametrize(
    "relation,peer,metadata",
    [
        (
            "member_of",
            "network:net-segment-parent",
            {"memberships": [{"kind": "segment", "interface": "lan0"}]},
        ),
        (
            "routes_via",
            "service:service-device-parent",
            {"routes": [{"destination": "192.0.2.42/32"}]},
        ),
    ],
)
@pytest.mark.parametrize("operation", ["create", "replace", "delete"])
@pytest.mark.parametrize("anchor", ["source", "peer"])
def test_path_write_requires_source_anchor_and_readable_peer(
    client, alembic_session_factory, relation, peer, metadata, operation, anchor
):
    from sqlalchemy import select

    from blockwart.domain.auth import Role
    from blockwart.models import ObjectGrant

    edge = {"from_ref": f"host:{SOURCE}", "relation_type": relation, "to_ref": peer}
    peer_id = peer.split(":")[1]
    with alembic_session_factory() as session, transaction(session):
        if operation != "create":
            create_relationship(session, **edge, metadata=metadata)
        limited = peer_id if anchor == "source" else SOURCE
        session.scalar(select(ObjectGrant).where(ObjectGrant.object_id == limited)).role = (
            Role.DISCOVERER.value if anchor == "source" else Role.VIEWER.value
        )
    path = "/api/v1/objects/" + (SOURCE if anchor == "source" else peer_id)
    etag = client.get(path).headers["etag"]
    if operation != "delete":
        edge["metadata"] = (
            {"routes": [{"destination": "192.0.2.0/24"}]}
            if relation == "routes_via"
            else {"memberships": [{"kind": "segment", "interface": "lan1"}]}
        )
    response = client.request(
        "DELETE" if operation == "delete" else "POST",
        path + "/relationships",
        headers={"If-Match": etag},
        json=edge,
    )
    assert response.status_code == (404 if anchor == "source" else 409)
    assert "lan0" not in response.text and "192.0.2.42" not in response.text
    assert client.get(path).headers["etag"] == etag
