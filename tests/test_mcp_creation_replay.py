"""Original creation facts and current object state across MCP retries."""

import json

import pytest
from catalog_root_support import _authorization
from catalog_root_support import root_client as root_client
from catalog_root_support import root_state as root_state
from sqlalchemy import select

from blockwart.mcp.server import UpstreamError, call_tool
from blockwart.models import AuditEvent


@pytest.fixture
def create(root_client, root_state):
    auth = _authorization(root_state["owner_mcp_token"])

    def requester(method, path, body, headers):
        response = root_client.request(method, path, json=body, headers={**auth, **headers})
        assert response.status_code == 201, response.text
        return response.json()

    def fetcher(path, params):
        response = root_client.get(path, params=params, headers=auth)
        assert response.status_code == 200, response.text
        return response.json()

    def invoke(tool, args):
        result = call_tool(tool, args, requester=requester, fetcher=fetcher)
        return json.loads(result["content"][0]["text"])

    return invoke


def test_root_replay_after_placement(create, root_client, root_state):
    auth = _authorization(root_state["owner_token"])
    args = {
        "idempotency_key": "place-after-create",
        "object": {
            "id": "placed",
            "kind": "system",
            "label": "System",
            "data": {"schema_version": 1},
        },
    }
    first = create("blockwart.create_root", args)
    assert not first["replayed"] and first["catalog_object"]["parent_path"] == []
    path = "/api/v1/objects/placed"
    placed = root_client.post(
        path + "/relationships",
        headers={**auth, "If-Match": first["etag"]},
        json={
            "from_ref": "host:existing-object",
            "relation_type": "hosts",
            "to_ref": "system:placed",
        },
    )
    assert placed.status_code == 200, placed.text
    current = root_client.get(path, headers=auth)
    assert [item["ref"] for item in current.json()["parent_path"]] == ["host:existing-object"]
    replay = create("blockwart.create_root", args)
    assert replay["replayed"] is True and replay["parent_ref"] is None
    assert replay["revision"] == current.json()["revision"]
    assert replay["etag"] == current.headers["etag"]
    for field in ("id", "kind", "label", "revision", "data", "placement_state", "parent_path"):
        assert replay["catalog_object"][field] == current.json()[field]
    assert root_client.get(path, headers=auth).json() == current.json()
    with root_state["session_factory"]() as session:
        events = session.scalars(
            select(AuditEvent).filter_by(object_id="placed", action="create_root")
        )
        assert len(events.all()) == 1


@pytest.mark.parametrize("replayed", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        {"id": "wrong"},
        {"kind": "device"},
        {"revision": True},
        {"revision": 2},
        {"parent_path": None},
    ],
)
def test_root_proof_checks_on_create_and_replay(replayed, change):
    obj = {"id": "placed", "kind": "system", "label": "System"}
    response = {
        "catalog_object": {**obj, "revision": 1, "parent_path": [], **change},
        "changed": True,
        "etag": '"rev-1"',
        "replayed": replayed,
    }
    with pytest.raises(UpstreamError) as exc:
        call_tool(
            "blockwart.create_root",
            {"idempotency_key": "place-after-create", "object": obj},
            requester=lambda *_: response,
        )
    assert exc.value.code == "upstream_invalid_response"


def test_attachment_replay_after_metadata_edit(create, root_client, root_state):
    auth = _authorization(root_state["owner_token"])
    args = {
        "idempotency_key": "attach-before-edit",
        "parent_id": "existing-object",
        "device": {
            "id": "sensor",
            "kind": "device",
            "label": "Sensor",
            "data": {"schema_version": 1, "device": {"category": "sensor"}},
        },
        "metadata": {
            "link_kind": "ethernet",
            "primary": True,
            "source_interface": " eth0 ",
            "note": "  wired  ",
        },
    }
    path = "/api/v1/objects/sensor"
    edge = {
        "from_ref": "device:sensor",
        "relation_type": "attached_to",
        "to_ref": "host:existing-object",
        "metadata": {
            "link_kind": "ethernet",
            "primary": True,
            "source_interface": "eth0",
            "note": "wired",
        },
    }

    def edges():
        return root_client.get(path + "/device-graph", headers=auth).json()["edges"]

    first = create("blockwart.create_attached_device", args)
    assert first["replayed"] is False
    assert [first["relationship"]] == edges() == [edge]
    replay = create("blockwart.create_attached_device", args)
    assert replay["replayed"] is True and [replay["relationship"]] == edges() == [edge]

    edited = {**edge, "metadata": {**edge["metadata"], "note": "replaced"}}
    result = root_client.post(
        path + "/relationships", headers={**auth, "If-Match": first["etag"]}, json=edited
    )
    assert result.status_code == 200, result.text
    later = create("blockwart.create_attached_device", args)
    assert later["replayed"] is True and later["relationship"] == edge
    assert edges() == [edited]
