import json
from pathlib import Path
import uuid
from flow import call, password

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]


def req(op, data=None, status=200):
    return call(op, data, admin, status)


suffix = uuid.uuid4().hex[:6]
full = {"mode": "full", "days": 1, "label": "admin"}
agent = {"name": "Root-" + suffix, "role": "admin", "active": True, "kind": "agent"}
req("account", {**agent, "token": full}, 400)
issued = req("account", {**agent, "token": dict(full, confirmed=True)})
token = issued["token"]["value"]


def tool(operation, **args):
    res = call(
        "mcp",
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "blockwart." + operation, "arguments": args},
        },
        token,
    )
    assert "error" not in res and not res["result"].get("isError"), (
        operation,
        res.get("result", {}).get("content"),
    )
    return json.loads(res["result"]["content"][0]["text"])


assert tool("accounts")["accounts"]
other = tool(
    "account",
    kind="agent",
    role="scoped",
    schema=True,
    name="Fields-" + suffix,
    active=True,
)
special = tool("token", id=other["id"], mode="schema", days=1, label="schema")["value"]
assert (
    len(call("mcp", {"id": 2, "method": "tools/list"}, special)["result"]["tools"]) == 5
)
call("accounts", token=special, status=403)
defn = {
    "kind": "hardware",
    "role": "Switch",
    "key": "x_test_" + suffix,
    "label": "VLAN test",
    "widget": "vlans",
}
draft = call("define_field", {"field": defn, "preview": True}, special)
assert draft["field"]["rev"] == 1
call("define_field", {"field": defn, "plan": draft["plan"]}, special)
call(
    "define_field",
    {"field": dict(defn, required=True, rev=1), "preview": True},
    special,
    403,
)
call(
    "save_object",
    {"key": suffix, "data": {"kind": "device", "name": "device"}},
    special,
    403,
)
assert defn["key"] in tool("inspect", schema=True)["definitions"]
sw = {
    "id": "sw-" + suffix,
    "kind": "device",
    "name": "Test Switch",
    "fields": {"role": "Switch", defn["key"]: "10, 20-23"},
}
bad = dict(sw, fields={"role": "Switch", defn["key"]: "10, 10-12"})
bad_file = {"format": "blockwart/1", "items": [bad]}
req("import", {"file": bad_file}, 400)
req("save_object", {"key": suffix, "data": bad}, 400)
tool("save_object", key=suffix, data=sw)
assert sw["id"] in [e["id"] for e in tool("find", vlan=22)["rows"]]
assert sw["id"] not in [e["id"] for e in tool("find", vlan=24)["rows"]]
print(
    "OK explicit admin access, schema token, restricted writes, VLAN validation for import and save, VLAN range search"
)
for file in ["kontext", "netz"]:
    data = json.loads(Path("examples/" + file + ".json").read_text(encoding="utf-8"))
    preview = tool("import", file=data)
    tool("import", file=data, plan=preview["plan"], apply=True)
results = tool("find", q="Rechenmaschine", compact=False)["rows"]
ctx = results[0]["context"]
assert ctx["start"]["facts"]["os"] == "Windows"
assert any(n["name"] == "OpenCloud" for n in ctx["nodes"])
assert tool("find", q="desktop labor")["rows"][0]["id"] == "pc"
assert tool("find", q="Open Cloud")["rows"][0]["id"] == "client"
assert any(
    l["kind"] == "registered_with" for l in tool("inspect", id="client")["links"]
)
assert tool("find", q="Bewegungssensor")["ambiguous"]
path = tool("trace", id="motion-a", depth=4)
assert {"ha", "stick", "bridge", "server"} <= {n["id"] for n in path["nodes"]}
assert "MQTT" not in str(path)
assert any(
    e["kind"] == "passed_through_to" and e["interface"] == "USB 2"
    for e in path["edges"]
)
proxy = tool("inspect", id="rp")["publications"]
assert len(proxy) == 2
rule = next(x for x in proxy if x["kind"] == "rule")
assert rule["public"]["uri"] == "https://logs.example/api/events" and rule["backend"][
    "uri"
].endswith("/collector")
assert rule["service"]["name"] == "Splunk"
assert "backend" not in next(x for x in proxy if x["kind"] == "association_only")
web = tool("find", unit="web", scope="intranet")["rows"]
assert {"logs", "wiki"} <= {x["id"] for x in web}
assert all(
    x["summary"] and x["placement"][0]["item"]["facts"]["role"] == "LXC"
    for x in web
    if x["id"] in ["logs", "wiki"]
)
assert tool("inspect", id="lxc1")["networks"] is None
assert tool("inspect", id="compute")["networks"] == {"source": "compute", "ids": ["wlan"]}
assert tool("trace", id="lxc1", ip="203.0.113.1")["routes"] == []
assert tool("trace", id="edge", ip="203.0.113.1")["routes"][0]["to"] == "node"
assert tool("trace", id="edge", ip="198.51.100.1")["routes"] == []
assert {"cam1", "cam2"} <= {n["id"] for n in tool("trace", id="edge", depth=3)["nodes"]}
print(
    "OK alias, host facts, registration, ambiguous sensors, USB pass-through, proxy paths, placement, memberships and routes"
)
scoped = tool(
    "account",
    kind="agent",
    role="scoped",
    name="Links-" + suffix,
    grants=[
        {"target": k, "level": "read", "tree": False}
        for k in ("logs", "motion-a", "ha")
    ],
    token={"mode": "read", "label": "test", "days": 1},
)
limited = scoped["token"]["value"]
assert "Caddy" not in str(call("find", {"q": "splunk"}, limited))
assert not call("inspect", {"id": "logs"}, limited)["publications"]
assert not call("trace", {"id": "motion-a", "depth": 8}, limited)["nodes"]
req("account", {**agent, **{"id": issued["id"], "rev": 1, "role": "reader"}})
call("snapshot", token=token, status=401)
print("OK hidden intermediates, no proxy leak, full token revoked on downgrade")
