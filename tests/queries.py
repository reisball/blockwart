"""Pagination, projections, route evidence and safe previews. Synthetic catalog only."""

import json, uuid
from flow import call, password

assert __debug__
admin = call("login", dict(name="Admin", password=password))["session"]


def api(op, data, code=200):
    return call(op, data, admin, code)


def key():
    return uuid.uuid4().hex


def save(data, rev=0, code=200, **extra):
    return api("save_object", dict(key=key(), data=data, rev=rev, **extra), code)


def agent(role, **kwargs):
    return api(
        "account",
        dict(
            kind="agent",
            role=role,
            name=key(),
            token=dict(label="scoped", mode="read", days=1),
            **kwargs,
        ),
    )["token"]["value"]


def tool(token, op, **args):
    out = call(
        "mcp",
        dict(
            id=1,
            method="tools/call",
            params={"name": "blockwart." + op, "arguments": args},
        ),
        token,
    )["result"]
    assert not out.get("isError"), out
    return json.loads(out["content"][0]["text"])


items, edges = [], []


def item(i, k="service", **kw):
    items.append(dict(id=i, kind=k, status="active", **dict({"name": i}, **kw)))


def edge(f, t, k="runs_on", **kw):
    edges.append(
        {"id": "query-link-" + str(len(edges)), "from": f, "to": t, "kind": k, **kw}
    )


item("query-host", "host")
item("query-platform", "system", compute={"type": "platform"}, parent="query-host")
edge("query-platform", "query-host")
for j in range(65):
    item(f"qvm-{j}", "system", compute={"type": "vm"}, parent="query-platform")
    edge(f"qvm-{j}", "query-platform")
item("query-app", parent="qvm-64")
item("query-user")
edge("query-app", "qvm-64")
edge("query-user", "query-app", "uses")
edge("query-app", "query-user", "depends_on")
edge("query-user", "qvm-63", "uses")
for j in range(61):
    item(f"dep-{j}")
    edge(f"dep-{j}", "query-user", "uses")
    if j < 59:
        edge(f"dep-{j}", "query-app", "uses")
for j in [1, 2]:
    host = f"search-host-{j}"
    item(host, "host")
    item(f"search-{j}", name="Search", parent=host)
    edge(f"search-{j}", host)
    nic = f"query-nic-{j}"
    item(
        nic,
        "interface",
        parent=host,
        nic={
            "type": "physical",
            "assignment": "static",
            "addresses": [f"192.0.2.{j}0/24"],
        },
    )
    edge(nic, "query-lan", "member_of")
item("query-lan", "network", fields={"prefix": "192.0.2.0/24"})
item("query-alt", "network")
item("q-mismatch", "host")
item("q-wrong", "network", fields={"prefix": "203.0.113.0/24"})
item(
    "q-conflict",
    "interface",
    parent="q-mismatch",
    nic={"type": "physical", "assignment": "static", "addresses": ["192.0.2.11/24"]},
)
edge("q-conflict", "q-wrong", "member_of")
item("query-mention", name="Gateway", text="Search")
item("query-similar", name="Search Proxy")
item("query-unicode", name="ÄÖß  Test")
item("query-other", "system", name="Search", compute={"type": "system_container"})
item("query-parent", parent="search-host-1")
item("query-multi")
for j in [1, 2]:
    edge("query-multi", f"search-host-{j}")
file = {"format": "blockwart/1", "items": items, "edges": edges}
plan = api("import", dict(file=file))
api("import", dict(file=file, apply=True, plan=plan["plan"]))
reader = agent("reader")
query = dict(id="query-host", depth=5, direction="in")
first = api("trace", query)
assert first["limited"] and not first["complete"] and len(first["edges"]) == 60


def collect(**q):
    page = tool(reader, "trace", **q)
    found = set()
    nodes = {q["id"]}
    while True:
        assert len(page["edges"]) <= 60
        for n in page["nodes"]:
            assert n["id"] not in nodes
            nodes.add(n["id"])
        for e in page["edges"]:
            assert e["id"] not in found and {e["from"], e["to"]} <= nodes
            found.add(e["id"])
        if page["complete"]:
            assert not page["limited"] and "continuation" not in page
            break
        page = tool(reader, "trace", **q, continuation=page["continuation"])
    return found


links = edges + [
    {"id": "parent:" + i["id"], "from": i["parent"], "to": i["id"], "kind": "contains"}
    for i in items
    if i.get("parent")
]
for q in [query, dict(query, direction=""), dict(query, kind="runs_on")]:
    seen = {q["id"]}
    expected = set()
    for _ in range(q["depth"]):
        layer = [
            l
            for l in links
            if (l["to"] in seen or (not q["direction"] and l["from"] in seen))
            and l["kind"] == q.get("kind", l["kind"])
        ]
        expected.update(l["id"] for l in layer)
        for l in layer:
            seen.update([l["from"], l["to"]])
    assert collect(**q) == expected
    if q == query:
        assert "query-user" in seen and "query-app" in seen
for i, count in [("query-user", 61), ("query-app", 60), ("qvm-63", 1)]:
    res = api("trace", dict(id=i, depth=1, direction="in", kind="uses"))
    assert (
        res["complete"] == (count <= 60)
        and len(collect(id=i, depth=1, direction="in", kind="uses")) == count
    )
assert (
    api("trace", dict(query, continuation=first["continuation"], depth=2), 400)["error"]
    == "continuation"
)
api("trace", dict(query, continuation="60.invalid"), 400)
restricted = agent(
    "scoped",
    grants=[
        dict(target=i, tree=False, level="read")
        for i in ["query-host", "search-1", "search-host-1", "query-lan"]
    ],
)
assert call("trace", query, restricted)["edges"] == []
call("trace", dict(query, continuation=first["continuation"]), restricted, 400)
api("save_object", dict(key=key(), id="qvm-64", patch=dict(text="changed"), rev=1))
api("trace", dict(query, continuation=first["continuation"]), 400)
q = dict(kind="service", exact_name="  seaRCh  ", select=["id", "rev"], limit=1)
res = api("find", q)
assert res["count"] == 2 and res["next"] == 1 and res["ambiguous"]
assert {x["id"] for x in res["rows"] + tool(reader, "find", **q, offset=1)["rows"]} == {
    "search-1",
    "search-2",
}
assert tool(restricted, "find", **q)["count"] == 1
for k in ["parent", "execution_host"]:
    assert api("find", dict(q, **{k: "search-host-2"}))["rows"] == [
        dict(id="search-2", rev=1)
    ]
assert api("find", dict(q, q="Gateway"))["count"] == 0
assert api("find", dict(exact_name="äöß  TEST"))["count"] == 1
assert api("find", dict(exact_name="äöß TEST"))["count"] == 0
assert api("find", dict(q, if_none_match=res["etag"]))["unchanged"]
assert api("find", dict(q, select=["id"], if_none_match=res["etag"]))["count"] == 2
assert (
    api(
        "find",
        dict(q="Search", kind="service", names_only=True, if_none_match=res["etag"]),
    )["count"]
    >= 4
)
for bad in [
    dict(select=["fields.secret"]),
    dict(select=[]),
    dict(select=["id", "id"]),
    dict(compact=True),
    dict(names_only=True),
    dict(unit="endpoint"),
]:
    assert api("find", dict(q, **bad), 400)["error"] == "selection"
assert tool(reader, "find", **dict(q, select=["external_id"]))["rows"] == [
    dict(external_id=None)
]
ip = "192.0.2.20"


def route(i, addr=ip):
    return api("trace", dict(id=i, ip=addr))


for origin in ["search-host-1", "query-nic-1", "search-1"]:
    lookup = route(origin)
    assert lookup == tool(reader, "trace", id=origin, ip=ip)
    assert (
        lookup["resolution"] == "connected"
        and lookup["routes"][0]["interface"] == "query-nic-1"
    )
    assert lookup["routes"][0]["to"] == "query-lan" and "gateway" not in str(lookup)
assert lookup["origin"] == "search-host-1" and lookup["placement"]
assert route("q-mismatch")["resolution"] == "conflicting_evidence"
assert route("query-multi")["resolution"] == "multiple_targets"
assert (
    route("query-parent")["resolution"]
    == route("query-app")["resolution"]
    == "missing_context"
)
assert route("search-1", "203.0.113.1")["resolution"] == "no_match"
assert "query-nic" not in str(tool(restricted, "trace", id="search-1", ip=ip))


def add(f, t, k, prefix):
    edge(f, t, k, prefix=prefix)
    api(
        "link",
        dict(key=key(), add=edges[-1:], remove=[], bases=api("snapshot", {})["bases"]),
    )


add("search-host-1", "query-alt", "routes_to", ip + "/32")
assert route("search-1")["resolution"] == "explicit"
add("search-host-1", "query-lan", "routes_to", ip + "/32")
assert route("search-1")["resolution"] == "ambiguous"
parent = dict(kind="system", name="Draft", text="first", fields=dict(summary="clear"))
draft = save(parent, preview=True)
assert (
    draft["preview"]["operation"] == "create" and not draft["preview"]["id_persisted"]
)
child = dict(kind="service", name="Child", parent=draft["id"])
error = save(child, code=403, preview=True)
assert error["error"] == "parent_unavailable" and "Save" in error["hint"]
p = save(parent)
scoped = api(
    "account",
    dict(
        kind="agent",
        role="scoped",
        name=key(),
        create=True,
        token=dict(label="scoped", mode="write", days=1),
    ),
)["token"]["value"]
for target in [p["id"], key()]:
    assert (
        call(
            "save_object",
            dict(key=key(), data=dict(child, parent=target), preview=True),
            scoped,
            403,
        )
        == error
    )
assert (
    save(dict(child, parent=p["id"]), preview=True)["preview"]["operation"] == "create"
)
patch = dict(
    key=key(),
    id=p["id"],
    rev=1,
    patch=dict(text="second"),
    fields=dict(summary=None, os="Linux", address="192.0.2.10"),
)
before = api("history", dict(id=p["id"]))
delta = api("save_object", dict(patch, preview=True))["preview"]
assert delta["proposed_rev"] == 2 and delta["base_rev"] == 1 and not delta["committed"]
assert {k: v["operation"] for k, v in delta["changes"].items()} == {
    "text": "change",
    "fields.summary": "remove",
    "fields.os": "add",
    "fields.address": "add",
}
assert before == api("history", dict(id=p["id"]))
api("save_object", patch)
changes = api("history", dict(id=p["id"]))[0]["changes"]
assert changes == {
    k: dict(before=v["before"], after=v["after"]) for k, v in delta["changes"].items()
}
api("save_object", dict(patch, key=key(), preview=True), 409)
assert (
    api("save_object", dict(patch, key=key(), rev=2, preview=True), 400)["error"]
    == "unchanged"
)
assert save(dict(parent, text="a" * 9000), preview=True)["preview"]["omitted"] > 0
print(
    "OK API/MCP trace paging, mixed dependencies, exact lookup, selectors, connected routes, previews"
)
