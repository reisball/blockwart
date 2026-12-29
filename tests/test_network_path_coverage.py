"""Post-upgrade coverage exercise (#752), using the authenticated #419 test catalog."""

import json

from test_network_path_api import (
    TOOL,
    client,  # noqa: F401
    device_command_client,  # noqa: F401
    device_command_state,  # noqa: F401
)
from test_network_topology import _network_payload

from blockwart.db.session import transaction
from blockwart.domain.auth import GrantScope, Role
from blockwart.mcp.server import call_tool
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object

SOURCE = "host:demo-client"
GATEWAY = "network:demo-gateway"
ALTERNATIVE = "network:demo-alternative"
ADDRESS = "192.0.2.42"
ADJACENT = "192.0.2.43"


def _read(api, destination=None, *, source="demo-client", tool=TOOL):
    def fetch(path, query):
        response = api.get(path, params=query)
        assert response.status_code == 200, response.text
        return response.json()

    args = {"object_id": source}
    if destination is not None:
        args["destination"] = destination
    result = call_tool(tool, args, fetcher=fetch)
    assert not result["isError"]
    return json.loads(result["content"][0]["text"])


def _record(api, relation_type, target, **metadata):
    source = "/api/v1/objects/demo-client"
    response = api.post(
        f"{source}/relationships",
        headers={"If-Match": api.get(source).headers["etag"]},
        json={
            "from_ref": SOURCE,
            "relation_type": relation_type,
            "to_ref": target,
            "metadata": metadata,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True


def _grant(session, principal_id, object_id, role=Role.VIEWER):
    create_object_grant(
        session,
        principal_id=principal_id,
        object_id=object_id,
        role=role,
        scope=GrantScope.SELF,
    )


def test_physical_path_then_documented_coverage(client, device_command_state):  # noqa: F811
    factory, reader, _ = device_command_state
    switch = "network:net-device-parent"
    with factory() as session, transaction(session):
        for kind, key in (("host", "demo-client"), ("service", "demo-child")):
            upsert_object(
                session,
                CatalogObjectIn(id=key, kind=kind, label=key, data={"schema_version": 1}),
            )
        upsert_object(session, _network_payload("demo-gateway", "gateway"))
        _grant(session, reader, "demo-client", Role.EDITOR)
        _grant(session, reader, "demo-child")
        _grant(session, reader, "demo-gateway")
        create_relationship(session, from_ref=SOURCE, relation_type="attached_to", to_ref=switch)
        create_relationship(session, from_ref=switch, relation_type="uplinks_to", to_ref=GATEWAY)

    topology = _read(client, tool="blockwart.get_network_topology")
    assert topology["paths"] == [{"refs": [SOURCE, switch, GATEWAY], "status": "complete"}]
    inventory = _read(client)
    assert inventory["object_ref"] == topology["object_ref"] == SOURCE
    assert inventory["status"] == "inventory"
    assert inventory["memberships"] == inventory["routes"] == []
    # No visible documented route, not a reachability verdict.
    assert _read(client, ADDRESS)["status"] == "no_match"

    # Independent synthetic plan: lan0 on the segment, .42 via the demo gateway.
    membership = {"kind": "segment", "interface": "lan0"}
    segment = "network:net-segment-parent"
    host_route = {"destination": "192.0.2.42/32"}
    with factory() as session, transaction(session):
        create_relationship(
            session, from_ref=SOURCE, relation_type="hosts", to_ref="service:demo-child"
        )
    _record(client, "member_of", segment, memberships=[membership])
    _record(client, "routes_via", GATEWAY, routes=[host_route])

    direct = {**membership, "network_ref": segment, "source_ref": SOURCE, "inherited": False}
    expected = {**host_route, "source_ref": SOURCE, "via_ref": GATEWAY}
    inventory = _read(client)
    assert inventory["status"] == "inventory"
    assert inventory["memberships"] == [direct]
    assert inventory["routes"] == [expected]
    match = _read(client, ADDRESS)
    assert match["status"] == "matched"
    assert match["routes"] == [expected]
    assert _read(client, ADJACENT)["status"] == "no_match"
    child = _read(client, ADDRESS, source="demo-child")
    assert child["memberships"] == [{**direct, "inherited": True}]
    assert child["routes"] == []
    assert child["status"] == "no_match"

    # Replace the whole list, deliberately putting the broader prefix first.
    subnet = {"destination": "192.0.2.0/24"}
    _record(client, "routes_via", GATEWAY, routes=[subnet, host_route])
    inventory = _read(client)
    assert len(inventory["routes"]) == 2
    assert _read(client, ADDRESS) == match
    adjacent = _read(client, ADJACENT)
    assert adjacent["status"] == "matched"
    assert adjacent["routes"] == [{**subnet, "source_ref": SOURCE, "via_ref": GATEWAY}]

    # A concealed tie must not change even the shape of either response.
    with factory() as session, transaction(session):
        upsert_object(session, _network_payload("demo-alternative", "gateway"))
        create_relationship(
            session,
            from_ref=SOURCE,
            relation_type="routes_via",
            to_ref=ALTERNATIVE,
            metadata={"routes": [host_route]},
        )
    assert _read(client) == inventory
    assert _read(client, ADDRESS) == match

    with factory() as session, transaction(session):
        _grant(session, reader, "demo-alternative")
    tie = _read(client, ADDRESS)
    assert tie["status"] == "ambiguous"
    assert len(tie["routes"]) == 2
    assert {(r["via_ref"], r["destination"]) for r in tie["routes"]} == {
        (GATEWAY, "192.0.2.42/32"),
        (ALTERNATIVE, "192.0.2.42/32"),
    }
    assert _read(client, ADJACENT) == adjacent
