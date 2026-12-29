"""Atomic catalog edits through the same authenticated fixture as single writes."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import select
from test_device_commands import (
    _host,
    _network_device,
    _network_segment,
    device_command_client,  # noqa: F401
    device_command_state,  # noqa: F401
)

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.mcp.server import call_tool
from blockwart.models import AuditEvent, CatalogObject, ObjectGrant, Relationship
from blockwart.services import relationship_batch as batch
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object

pytestmark = pytest.mark.usefixtures("device_command_state")
PATH = "/api/v1/relationship-batch"
TOOL = "blockwart.relationship_batch"


@pytest.fixture
def catalog(device_command_client, device_command_state):  # noqa: F811
    factory, principal, token = device_command_state
    with factory() as s, transaction(s):
        for obj in [
            _network_segment("overlay"),
            *[_network_device("switch-" + str(i)) for i in range(5)],
            *[_host(f"{prefix}-{i}") for prefix in ("one", "many") for i in range(5)],
        ]:
            upsert_object(s, obj)
            create_object_grant(
                s, principal_id=principal, object_id=obj.id, role=Role.OWNER, scope=GrantScope.SELF
            )
        upsert_object(s, _network_device("invisible"))
    device_command_client.headers["Authorization"] = f"Bearer {token}"
    return device_command_client, factory


def operations(prefix="many"):
    return [
        {
            "object_id": f"{prefix}-{i}",
            "from_ref": f"host:{prefix}-{i}",
            "to_ref": target,
            "relation_type": relation,
            "metadata": data,
        }
        for i in range(5)
        for target, relation, data in (
            (
                "network:net-segment-parent",
                "member_of",
                {"memberships": [{"interface": "eth0", "kind": "segment"}]},
            ),
            (
                "network:overlay",
                "member_of",
                {"memberships": [{"interface": "wg0", "kind": "overlay"}]},
            ),
            (
                "service:service-device-parent",
                "routes_via",
                {"routes": [{"destination": "192.0.2.51/32", "egress_interface": "eth0"}]},
            ),
        )
    ] + [
        {
            "object_id": "service-device-parent",
            "from_ref": "service:service-device-parent",
            "to_ref": f"host:{prefix}-4",
            "relation_type": "related_to",
            "metadata": {},
        }
    ]


def snapshot(factory):
    with factory() as s:
        return (
            list(
                s.execute(
                    select(
                        CatalogObject.id,
                        CatalogObject.revision,
                        CatalogObject.updated_at,
                        CatalogObject.data_json,
                    ).order_by(CatalogObject.id)
                )
            ),
            list(
                s.execute(
                    select(
                        Relationship.from_ref,
                        Relationship.relation_type,
                        Relationship.to_ref,
                        Relationship.metadata_json,
                    ).order_by(Relationship.id)
                )
            ),
            list(s.scalars(select(AuditEvent.details_json).order_by(AuditEvent.id))),
        )


def post(client, ops, digest=None, expect=200):
    args = {"operations": ops, "action": "preview" if digest is None else "apply"}
    if digest is not None:
        args["preview_digest"] = digest
    response = client.post(PATH, json=args)
    assert response.status_code == expect, response.text
    return response.json()


def mcp(client, ops, digest=None):
    def send(method, path, body, headers):
        assert (method, path) == ("POST", PATH)
        assert headers["X-Blockwart-Channel"] == "mcp"
        reply = client.post(path, json=body, headers=headers)
        assert reply.status_code == 200, reply.text
        return reply.json()

    args = {"operations": ops, "action": "preview" if digest is None else "apply"}
    if digest is not None:
        args["preview_digest"] = digest
    result = call_tool(TOOL, args, requester=send)
    assert len(json.dumps(result).encode()) < 48000
    return json.loads(result["content"][0]["text"])


def test_preview_apply_and_equivalent_single_writes(catalog):
    client, factory = catalog
    ops = operations()
    before = snapshot(factory)
    plan = mcp(client, ops)
    assert plan == post(client, ops)
    assert snapshot(factory) == before
    assert [r["outcome"] for r in plan["outcomes"]] == ["add"] * 16
    digest = plan["preview_digest"]
    assert mcp(client, ops, digest) == {**plan, "action": "apply"}
    after = snapshot(factory)
    events = [json.loads(x) for x in after[2][len(before[2]) :]]
    assert [e["operation_index"] for e in events] == list(range(16))
    assert {e["batch_digest"] for e in events} == {digest}
    for key, rev in plan["revisions"].items():
        assert client.get("/api/v1/objects/" + key).headers["etag"] == rev["after"]
    post(client, ops, digest, 412)
    noop = post(client, ops)
    assert [r["outcome"] for r in noop["outcomes"]] == ["noop"] * 16
    post(client, ops, noop["preview_digest"])
    assert snapshot(factory) == after
    for op in operations("one"):
        path = "/api/v1/objects/" + op.pop("object_id")
        response = client.post(
            path + "/relationships", json=op, headers={"If-Match": client.get(path).headers["etag"]}
        )
        assert response.status_code == 200, response.text
    edges = snapshot(factory)[1]

    def subset(prefix):
        return sorted(
            tuple(value.replace(prefix + "-", "h-") for value in row)
            for row in edges
            if prefix + "-" in row[0] or prefix + "-" in row[2]
        )

    assert len(subset("one")) == 16
    assert subset("one") == subset("many")
    for i in range(5):
        for ip, status in [("192.0.2.51", "matched"), ("192.0.2.52", "no_match")]:

            def route(prefix, i=i, ip=ip, status=status):
                res = client.get(
                    f"/api/v1/objects/{prefix}-{i}/network-path", params={"destination": ip}
                )
                assert res.json()["status"] == status
                return res.text.replace(prefix + "-", "h-")

            assert route("one") == route("many")
    ops[0]["metadata"]["memberships"][0]["interface"] = "eth1"
    change = post(client, ops)
    assert change["outcomes"][0]["outcome"] == "replace"
    assert change["outcomes"][0]["previous_metadata"] == operations()[0]["metadata"]
    post(client, ops, change["preview_digest"])
    assert post(client, ops)["outcomes"][0]["outcome"] == "noop"


def link(a, b, primary=True):
    return {
        "object_id": a,
        "from_ref": "host:" + a,
        "relation_type": "attached_to",
        "to_ref": "network:" + b,
        "metadata": {"primary": primary},
    }


def test_rejections_do_not_write(catalog):
    client, factory = catalog
    ops = operations()
    before = snapshot(factory)
    digest = post(client, ops)["preview_digest"]
    post(client, ops[:-1], digest, 412)
    post(client, ops[::-1], digest, 412)
    post(client, ops + [ops[0]], digest, 422)
    post(client, ops + [dict(ops[0], metadata={})], digest, 422)
    post(client, ops + [link("many-0", "switch-1"), link("many-0", "switch-2")], digest, 409)
    for peer in ("invisible", "missing"):
        response = post(client, ops + [link("many-0", peer)], digest, 404)
        assert peer not in json.dumps(response)
    post(client, ops + [{**ops[-1], "to_ref": "system:system-device-parent"}], digest, 404)
    assert snapshot(factory) == before


def test_replace_primary_together(catalog):
    client, _ = catalog
    first = [link("many-0", "switch-1")]
    post(client, first, post(client, first)["preview_digest"])
    swap = [link("many-0", "switch-2"), link("many-0", "switch-1", False)]
    post(client, swap, post(client, swap)["preview_digest"])
    assert [r["outcome"] for r in post(client, swap)["outcomes"]] == ["noop", "noop"]


def test_bounds(catalog):
    client, factory = catalog
    before = snapshot(factory)
    post(client, [], expect=422)
    post(client, operations() * 3, expect=422)
    assert client.post(PATH, content=b" " * 32769).status_code == 413
    big = [
        {**link(f"{p}-{i}", f"switch-{j}", False), "metadata": {"note": "ä" * 200}}
        for p in ("many", "one")
        for i in range(5)
        for j in range(5)
        if p == "many" or i != j
    ][:32]
    reply = post(client, big, expect=409)
    assert "too large" in str(reply)
    assert snapshot(factory) == before


@pytest.mark.parametrize("change", ["permission", "peer_revision"])
def test_recheck_at_apply(catalog, change):
    client, factory = catalog
    ops = operations()
    digest = post(client, ops)["preview_digest"]
    with factory() as s, transaction(s):
        if change == "permission":
            grant = s.scalar(select(ObjectGrant).where(ObjectGrant.object_id == "many-4"))
            grant.role = "viewer"
        else:
            s.get(CatalogObject, "overlay").revision += 1
    before = snapshot(factory)
    post(client, ops, digest, 403 if change == "permission" else 412)
    after = snapshot(factory)
    assert after[:2] == before[:2]
    assert all("batch_digest" not in event for event in after[2])


def test_failure_after_last_audit_and_concurrent_reader(catalog, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    client, factory = catalog
    ops = operations()
    digest = post(client, ops)["preview_digest"]
    before = snapshot(factory)
    written, release = Event(), Event()
    audit = batch._write_command_audit

    def fail(*args, **kwargs):
        audit(*args, **kwargs)
        if kwargs["extra"]["operation_index"] == 15:
            written.set()
            assert release.wait(10)
            raise SQLAlchemyError("injected failure")

    monkeypatch.setattr(batch, "_write_command_audit", fail)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(
            client.post, PATH, json={"action": "apply", "operations": ops, "preview_digest": digest}
        )
        try:
            assert written.wait(10)
            assert snapshot(factory) == before
        finally:
            release.set()
        assert future.result().status_code >= 500
    assert snapshot(factory) == before


def test_two_writers_one_winner(catalog):
    client, factory = catalog
    gate = Barrier(2)
    ops = operations()
    first = post(client, ops)["preview_digest"]
    second = post(client, ops[::-1])["preview_digest"]

    def apply(pair):
        edits, digest = pair
        gate.wait(5)
        return client.post(
            PATH, json={"action": "apply", "operations": edits, "preview_digest": digest}
        ).status_code

    with ThreadPoolExecutor() as pool:
        assert sorted(pool.map(apply, [(ops, first), (ops[::-1], second)])) == [200, 412]
    assert sum("batch_digest" in row for row in snapshot(factory)[2]) == 16


def test_mcp_rejects_missing_digest_or_invalid_metadata_before_dispatch():
    from blockwart.mcp.tool_support import ToolInputError

    for args in [
        {"action": "apply", "operations": operations()},
        {"action": "preview", "operations": [{**operations()[0], "metadata": {"primary": True}}]},
    ]:
        with pytest.raises(ToolInputError):
            call_tool(TOOL, args, requester=lambda *_: pytest.fail("unexpected request"))


def test_placement_matches_single_assignment(catalog):
    client, factory = catalog
    ops = [
        {
            "object_id": "many-0",
            "from_ref": "host:many-0",
            "relation_type": "hosts",
            "to_ref": "service:service-device-parent",
        }
    ]
    before = snapshot(factory)
    plan = post(client, ops)
    assert snapshot(factory) == before
    post(client, ops, plan["preview_digest"])
    for key, rev in plan["revisions"].items():
        assert client.get("/api/v1/objects/" + key).headers["etag"] == rev["after"]
    assert post(client, ops)["outcomes"][0]["outcome"] == "noop"


def test_path_reader_does_not_mix_levels_across_commit(catalog, device_command_state, monkeypatch):  # noqa: F811
    from blockwart.models import Principal
    from blockwart.services.identity import principal_context
    from blockwart.services.policy import policy_for_principal
    from blockwart.services.queries import query_network_path
    from blockwart.services.read_access import ReadAccess

    client, factory = catalog
    _, principal_id, _ = device_command_state
    source = "service-device-parent"
    placement = [
        {
            "object_id": "many-0",
            "from_ref": "host:many-0",
            "relation_type": "hosts",
            "to_ref": "service:" + source,
        }
    ]
    post(client, placement, post(client, placement)["preview_digest"])
    direct, inherited, route = operations()[:3]
    for op in (direct, route):
        op.update(object_id=source, from_ref="service:" + source)
    route["to_ref"] = "service:gateway"
    from blockwart.schemas.catalog import CatalogObjectIn

    with factory() as s, transaction(s):
        upsert_object(
            s,
            CatalogObjectIn(
                id="gateway",
                kind="service",
                label="Gateway",
                health="healthy",
                lifecycle="active",
                data={"schema_version": 1},
            ),
        )
        create_object_grant(
            s,
            principal_id=principal_id,
            object_id="gateway",
            role=Role.VIEWER,
            scope=GrantScope.SELF,
        )
    ops = [direct, inherited, route]
    digest = post(client, ops)["preview_digest"]
    with factory() as reader:
        access = ReadAccess(
            principal=principal_context(reader.get(Principal, principal_id)),
            policy=policy_for_principal(reader, principal_id),
        )

        def read():
            return query_network_path(reader, source, access, destination="192.0.2.51")

        before = read()
        assert before["memberships"] == [] and before["status"] == "no_match"
        original = reader.scalars
        committed = False

        def interleave(stmt, *args, **kwargs):
            nonlocal committed
            result = original(stmt, *args, **kwargs)
            if not committed and stmt.column_descriptions[0]["entity"] is Relationship:
                post(client, ops, digest)
                committed = True
            return result

        monkeypatch.setattr(reader, "scalars", interleave)
        during = read()
        assert committed
        after = read()
        assert after["status"] == "matched" and not after["memberships"][0]["inherited"]
        assert during == before
