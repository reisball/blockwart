"""Exercise the existing REST/MCP commands with synthetic network profiles."""

import json

import pytest
from catalog_root_support import _authorization
from catalog_root_support import root_client as root_client
from catalog_root_support import root_state as root_state

from blockwart.mcp.server import call_tool

ROOTS = "/api/v1/roots"
OBJECTS = "/api/v1/objects"


def network(object_id, role=None, *, category="segment"):
    info = {"category": category, "inventory": {"rack": "A"}}
    if role:
        info["topology_v1"] = {"role": role}
    return {
        "id": object_id,
        "kind": "network",
        "label": "Example",
        "data": {"schema_version": 1, "network": info},
    }


@pytest.fixture
def client(root_client, root_state):
    root_client.headers.update(_authorization(root_state["owner_token"]))
    return root_client


@pytest.fixture
def mcp(root_client, root_state):
    auth = _authorization(root_state["owner_mcp_token"])

    def request(method, path, body, headers):
        assert headers["X-Blockwart-Channel"] == "mcp"
        reply = root_client.request(method, path, json=body, headers={**auth, **headers})
        assert reply.is_success, reply.text
        return reply.json()

    def fetch(path, params):
        reply = root_client.get(path, params=params, headers={**auth, "X-Blockwart-Channel": "mcp"})
        assert reply.status_code == 200, reply.text
        return reply.json()

    def invoke(tool, **args):
        result = call_tool(f"blockwart.{tool}", args, requester=request, fetcher=fetch)
        assert not result["isError"]
        return json.loads(result["content"][0]["text"])

    return invoke


def create(client, payload):
    response = client.post(
        ROOTS, headers={"Idempotency-Key": f"network-create-{payload['id']}"}, json=payload
    )
    assert response.status_code == 201, response.text
    return response.headers["etag"]


def test_rest_mcp_network_roundtrip_and_existing_access_controls(client, mcp, root_state):
    site = network("north", "site")
    lan = network("local", "lan")
    vpn = network("entry", "vpn_access")
    create(client, site)
    create(client, network("gw", category="firewall"))
    for obj in (lan, vpn, network("tunnel", "overlay")):
        result = mcp("create_root", object=obj, idempotency_key=f"mcp-create-{obj['id']}")
        assert result["catalog_object"]["data"] == obj["data"]
        assert result["owner_assignment"]["scope"] == "self"
        stored = client.get(f"{OBJECTS}/{obj['id']}")
        assert stored.json()["data"] == obj["data"]
        assert stored.headers["etag"] == result["etag"]

    path = f"{OBJECTS}/north"
    current = mcp("get_object_context", object_id="north")["objects"][0]
    assert current["data"] == site["data"]
    site["label"] = "North"
    saved = mcp("update_object", object_id="north", object=site, if_match=current["etag"])
    assert saved["catalog_object"]["revision"] == current["revision"] + 1
    assert client.put(path, headers={"If-Match": current["etag"]}, json=site).status_code == 412
    headers = {"If-Match": saved["etag"]}
    site["summary"] = "North office"
    assert client.put(path, headers=headers, json=site).status_code == 200

    restricted = _authorization(root_state["scoped_token"])
    assert client.get(path, headers=restricted).status_code == 404
    assert (
        client.post(
            ROOTS,
            headers={**restricted, "Idempotency-Key": "scoped-network-create"},
            json=network("south", "site"),
        ).status_code
        == 403
    )

    edge = {"from_ref": "network:local", "relation_type": "related_to", "to_ref": "network:north"}
    local = f"{OBJECTS}/local"
    headers = {"If-Match": client.get(local).headers["etag"]}
    assert client.post(f"{local}/relationships", headers=headers, json=edge).status_code == 200
    assert client.post(f"{local}/relationships", headers=headers, json=edge).status_code == 412
    reread = mcp("get_object_context", object_id="north")["objects"][0]
    assert reread["label"] == "North" and reread["summary"] == "North office"
    assert edge in reread["relationships"]

    for source, relation, target in [
        ("gw", "related_to", "local"),
        ("gw", "related_to", "north"),
        ("entry", "uses", "gw"),
    ]:
        edge = {
            "from_ref": f"network:{source}",
            "relation_type": relation,
            "to_ref": f"network:{target}",
        }
        path = f"{OBJECTS}/{source}"
        linked = mcp(
            "create_relationship",
            object_id=source,
            if_match=client.get(path).headers["etag"],
            **edge,
        )
        assert linked["changed"]
        assert edge in client.get(path).json()["relationships"]


def test_profile_validation_errors_name_public_paths_not_bad_values(client):
    for profile, suffix, code in [
        ("bad-shape", "", "type_mismatch"),
        ({}, ".role", "required_field_missing"),
        ({"role": "bad-role"}, ".role", "value_not_allowed"),
        ({"role": "lan", "bad-extra": True}, "", "field_not_allowed"),
    ]:
        payload = network("invalid")
        payload["data"]["network"]["topology_v1"] = profile
        reply = client.post(ROOTS, headers={"Idempotency-Key": "invalid-profile"}, json=payload)
        assert reply.status_code == 422, reply.text
        detail = reply.json()["error"]["details"][0]
        assert detail["path"] == f"data.network.topology_v1{suffix}"
        assert detail["code"] == code
        assert "bad-" not in reply.text


def test_membership_creation_replacement_batch_and_role_edits_are_consistent(client):
    source = f"{OBJECTS}/existing-object"
    for role in ("site", "vpn_access", "lan", "overlay"):
        create(client, network(role, role))

    def member(role, *kinds):
        return {
            "from_ref": "host:existing-object",
            "relation_type": "member_of",
            "to_ref": f"network:{role}",
            "metadata": {
                "memberships": [
                    {"kind": kind, "interface": f"eth{i}"} for i, kind in enumerate(kinds)
                ]
            },
        }

    def link(role, *kinds):
        headers = {"If-Match": client.get(source).headers["etag"]}
        return client.post(f"{source}/relationships", headers=headers, json=member(role, *kinds))

    for role, kind in [("site", "segment"), ("vpn_access", "overlay"), ("overlay", "segment")]:
        assert link(role, kind).status_code == 409
    assert link("lan", "segment").status_code == 200
    assert link("overlay", "overlay").status_code == 200
    assert link("lan", "segment", "overlay").status_code == 409
    operation = {
        "object_id": "existing-object",
        **member("overlay", "segment"),
    }
    preview = client.post(
        "/api/v1/relationship-batch", json={"action": "preview", "operations": [operation]}
    )
    assert preview.status_code == 409, preview.text

    target = f"{OBJECTS}/lan"
    before = client.get(target)
    headers = {"If-Match": before.headers["etag"]}
    for role in ("overlay", "site", "vpn_access"):
        conflict = client.put(target, headers=headers, json=network("lan", role))
        assert conflict.status_code == 409 and "existing-object" not in conflict.text
    assert client.get(target).headers["etag"] == before.headers["etag"]
    assert client.put(target, headers=headers, json=network("lan")).status_code == 200
    assert link("lan", "segment", "overlay").status_code == 200
