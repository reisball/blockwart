"""Two sites, independent uplinks and a dual-homed guest. Loopback only."""

import json, uuid
from pathlib import Path
from flow import call, password

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]


def key():
    return uuid.uuid4().hex


def api(op, http=200, **args):
    return call(op, {"key": key(), **args}, admin, http)


def inspect(i):
    return api("inspect", id=i)


def topo(i):
    return inspect(i)["topology"]


def ids(rows):
    return [r["id"] for r in rows]


def token(i, level="read"):
    return api(
        "account",
        name="Nic-" + key()[:8],
        kind="agent",
        active=True,
        role="scoped",
        grants=[dict(target=i, tree=False, level=level)],
        token=dict(mode="read" if level == "read" else "write", label="test", days=1),
    )["token"]["value"]


def mcp(t, i):
    reply = call(
        "mcp",
        dict(
            id=12,
            method="tools/call",
            params={
                "name": "blockwart.inspect",
                "arguments": {"id": i, "sections": ["topology"]},
            },
        ),
        t,
    )
    return json.loads(reply["result"]["content"][0]["text"])["topology"]


file = json.loads(Path("examples/interfaces.json").read_text())
plan = api("import", file=file)
api("import", file=file, plan=plan["plan"], apply=True)
assert len(topo("nw-a")["networks"]) == 1
site = topo("nw-b")
assert ids(site["networks"]) == ["nw-lan-a", "nw-lan-b"]
assert ids(site["uplinks"]) == ["nw-isp-a", "nw-isp-b"]
ports = [r for r in topo("nw-nas")["interfaces"] if r["nic"]["type"] == "physical"]
assert len(ports) == 4 and ports[2]["nic"]["connection"] == "unused"
assert ports[3]["nic"]["addresses"] is None and ports[2]["nic"]["addresses"] == []
vm = topo("nw-vm")["interfaces"]
assert ids(vm) == ["nw-v0", "nw-v1"] and not topo("nw-app")["interfaces"]
assert inspect("nw-app")["networks"] is None
for i, k in enumerate("ab"):
    net = site["networks"][i]
    assert ids(net["gateways"]) == ["nw-router-" + k]
    assert ids(net["uplinks"]) == ["nw-isp-" + k]
    members = [r for r in net["members"] if r["owner"]["id"] == "nw-vm"]
    assert ids(members) == ["nw-v" + str(i)]
    assert members[0]["nic"]["addresses"] == [
        f"10.{10+i*10}.0.7/24",
        f"2001:db8:{i+1}::7/64",
    ]
    assert vm[1 - i]["nic"]["addresses"][0] not in str(topo(net["id"]))
    assert ids(vm[i]["path"]) == [
        "nw-br-" + k,
        "nw-p" + str(i + 1),
        "nw-sw" + str(i + 1),
    ]
assert set(ids(api("find", kind="interface", vlan=20)["rows"])) == {"nw-v1", "nw-sw2"}
assert inspect("nw-vm")["compute"]["direct"] == ["nw-nas"]
assert ids(topo("nw-home")["tunnels"]) == ["nw-peer"]
assert inspect("nw-home")["links"][0]["interface"] == "legacy-label"


def routes(i):
    return api("trace", id=i, ip="10.20.0.7")["routes"]


assert not routes("nw-peer")
assert ids(topo("nw-peer")["incoming_tunnels"]) == ["nw-home"]


def link(source, add, remove):
    api("link", bases={source: inspect(source)["base"]}, add=add, remove=remove)


r = {
    "id": "nw-route",
    "from": "nw-peer",
    "to": "nw-lan-b",
    "kind": "routes_to",
    "prefix": "10.20.0.0/24",
}
link("nw-peer", [r], [])
assert routes("nw-peer")[0]["prefix"] == r["prefix"] and not routes("nw-lan-b")
assert topo("nw-peer")["routes"][0]["target"]["id"] == "nw-lan-b"
link("nw-peer", [], [r["id"]])
assert not routes("nw-peer") and ids(topo("nw-home")["tunnels"]) == ["nw-peer"]
assert topo("nw-vm")["interfaces"] == vm

reader = api(
    "account",
    name="Net-" + key()[:8],
    kind="agent",
    active=True,
    role="reader",
    token=dict(mode="read", label="test", days=1),
)["token"]["value"]
assert mcp(reader, "nw-b") == site
assert mcp(reader, "nw-vm")["interfaces"] == vm
# Port tagging needs no schema extension. Peers carry their own independent data.
assert ports[0]["nic"]["untagged"] == "plain" and ports[0]["nic"]["tagged"] == ""
assert vm[0]["path"][-1]["untagged"] == 10 and vm[0]["path"][-1]["pvid"] == 10
assert vm[1]["path"][-1]["tagged"] == "20,30-32"
assert set(ids(api("find", kind="interface", vlan=10)["rows"])) == {
    "nw-sw1",
    "nw-v0",
    "nw-home0",
}
assert not inspect("nw-p1")["data"]["nic"]["tagged"]
assert not topo("nw-sw3")["interfaces"][0]["networks"]
assert mcp(token("nw-lan-a"), "nw-lan-a")["networks"][0]["members"] == []
assert mcp(token("nw-p1"), "nw-p1")["interfaces"][0]["path"] == []
guest = token("nw-vm")
only = call("inspect", {"id": "nw-vm"}, guest)
assert mcp(guest, "nw-vm") == only["topology"] and not only["topology"]["interfaces"]
g = call("inspect", {"view": "graph"}, guest)
assert len(g["nodes"]) == 1 and not g["edges"]
snapshot = call("snapshot", {}, guest)
assert list(snapshot["items"]) == ["nw-vm"] and not snapshot["edges"]
assert not call("find", {"q": "Bridge B"}, guest)["count"]
for leak in [
    "nw-nas",
    "nw-lan",
    "Bridge B",
    "net1",
    "nw-v1",
    "10.20.0.7",
    "legacy-label",
]:
    assert leak not in str([g, snapshot, only, call("trace", {"id": "nw-vm"}, guest)])
nic = "nw-v1"
writer = token(nic, "edit")
restricted = mcp(writer, nic)["interfaces"][0]
assert (
    restricted["owner"] is None
    and not restricted["path"]
    and not restricted["networks"]
)
before = inspect(nic)
d = before["data"]
rename = {**d, "name": "renamed-port"}
call("save_object", dict(key=key(), rev=1, data=rename), guest, 403)
call(
    "save_object",
    dict(
        key=key(),
        rev=1,
        data=rename,
        wiring={"base": call("inspect", {"id": nic}, writer)["base"], "member_of": ""},
    ),
    writer,
    409,
)
for change in [
    dict(addresses=["10.0.1.1"]),
    dict(addresses=["::1/129"]),
    dict(mac="ab:cd"),
    dict(untagged=0),
    dict(untagged=10, tagged="9-11"),
    dict(pvid=4095),
    dict(tagged="0,10"),
    dict(tagged="3-4,4"),
]:
    api("save_object", 400, data={**rename, "nic": {**d["nic"], **change}}, rev=1)
for target, http in [("nw-nas", 400), ("unknown-nic", 403), (nic, 400), ("nw-p3", 400)]:
    api(
        "save_object",
        http,
        data=rename,
        rev=1,
        wiring={"base": before["base"], "attached_to": target},
    )
api("save_object", 409, data=rename, rev=1, wiring={"base": "stale", "attached_to": ""})
api("retire", 400, id=nic, rev=1)
api("save_object", 400, data={**d, "parent": "nw-nas"}, rev=1)
assert inspect(nic) == before
api("save_object", data=rename, rev=1)
fresh = inspect(nic)
assert fresh["data"]["name"] == "renamed-port" and fresh["base"] == before["base"]
api(
    "save_object",
    data=fresh["data"],
    rev=2,
    wiring={"base": fresh["base"], "member_of": "nw-lan-a", "attached_to": "nw-br-a"},
)
after = topo("nw-vm")["interfaces"]
assert (
    after[0] == vm[0]
    and after[1]["id"] == nic
    and ids(after[1]["path"]) == ["nw-br-a", "nw-p1", "nw-sw1"]
)
assert sorted(ids(topo("nw-br-a")["interfaces"][0]["attached"])) == ["nw-v0", "nw-v1"]
assert nic not in ids(topo("nw-lan-b")["networks"][0]["members"])
assert nic in ids(topo("nw-lan-a")["networks"][0]["members"])
assert inspect(nic)["data"]["parent"] == "nw-vm" and inspect("nw-vm")["compute"][
    "direct"
] == ["nw-nas"]
assert call("inspect", {"id": nic}, writer)["level"] == 3
# A second physical attachment must be visible as a branch, never spliced into a linear path.
link(
    "nw-br-a",
    [{"id": "nw-extra", "from": "nw-br-a", "to": "nw-p2", "kind": "attached_to"}],
    [],
)
branch = topo(nic)["interfaces"][0]
assert branch["ambiguous"] and sorted(
    h["from"] for h in branch["path"] if h["depth"] <= 2
) == [
    "nw-br-a",
    "nw-br-a",
    nic,
]
link("nw-br-a", [], ["nw-extra"])
# An existing switch-wide field remains independent when editing its trunk.
definition = dict(
    key="x_vlans", kind="hardware", role="Switch", label="Switch VLANs", widget="vlans"
)
draft = api("define_field", field=definition, preview=True)
api("define_field", field=definition, plan=draft["plan"])
api("save_object", id="nw-switch", rev=1, fields={"x_vlans": "10,20,30-32"})
untouched = ["nw-p1", "nw-p2", "nw-sw1", "nw-sw3", "nw-switch"]


def original():
    return [(inspect(i)["data"], inspect(i)["rev"]) for i in untouched]


prior = original()
assert inspect("nw-sw3")["data"]["nic"]["tagged"] is None
trunk = inspect("nw-sw2")["data"]
trunk["nic"]["tagged"] = "20,30,32"
api("save_object", data=trunk, rev=1)
assert (
    prior == original()
    and inspect("nw-switch")["data"]["fields"]["x_vlans"] == "10,20,30-32"
)
assert not api("find", kind="interface", vlan=31)["count"]
assert mcp(reader, "nw-p2")["interfaces"][0]["path"][0]["tagged"] == "20,30,32"
assert (
    api("history", id="nw-sw2", field="nic")[0]["changes"]["nic"]["before"]["tagged"]
    == "20,30-32"
)
net = inspect("nw-lan-b")
api(
    "save_object",
    rev=1,
    data=net["data"],
    wiring={"base": net["base"], "uplinks_to": "nw-isp-a"},
)
assert [ids(n["uplinks"]) for n in topo("nw-b")["networks"]] == [
    ["nw-isp-a"],
    ["nw-isp-a"],
]
print(
    "OK two sites, uplinks, distinct interfaces, explicit routes, atomic wiring, restricted API/MCP, no inference"
)
