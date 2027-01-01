"""Run only on an isolated fresh UI fixture under test-runtime/suite."""

import json, uuid, urllib.request, urllib.error, concurrent.futures, sys
from pathlib import Path

assert __debug__
assert (
    Path("test-runtime/suite/running").read_text() == "OK"
    and not Path("test-runtime/suite/done").exists()
)
url = "http://127.0.0.1:39764/"
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(op, args=None, auth="", expect=200):
    req = urllib.request.Request(
        url + ("mcp" if op == "mcp" else "api/" + op),
        data=json.dumps(args or {}).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + auth,
            "Accept": "application/json, text/event-stream",
        },
    )
    try:
        rsp = client.open(req, timeout=10)
    except urllib.error.HTTPError as ex:
        rsp = ex
    result = json.load(rsp)
    if expect is None:
        return rsp.status, result
    assert rsp.status == expect, (op, rsp.status, result.get("error"))
    return result


admin = request("login", {"name": "Admin", "password": "Example-only-admin-123"})[
    "session"
]
key = lambda: uuid.uuid4().hex
prefix = key()[:6]


def api(op, **args):
    return request(op, args, admin)


def put(i, kind, name, rev=0, **details):
    return api(
        "save_object",
        data=dict(id=i, kind=kind, name=name, **details),
        rev=rev,
        key=key(),
    )


def patch_object(item, revision, **fields):
    return request(
        "save_object",
        dict(id=item, rev=revision, key=key(), fields=fields),
        admin,
        expect=None,
    )[0]


agent = api(
    "account",
    name="QA-" + prefix,
    kind="agent",
    role="editor",
    token=dict(mode="write", label="QA", days=1),
)["token"]["value"]


def mcp(method, **params):
    return request(
        "mcp", dict(jsonrpc="2.0", id=4, method=method, params=params), agent
    )["result"]


tools = {t["name"].split(".")[1]: t["inputSchema"] for t in mcp("tools/list")["tools"]}


def tool(op, **params):
    result = mcp("tools/call", name="blockwart." + op, arguments=params)
    assert not result.get("isError"), (op, result["content"][0]["text"][:24])
    return json.loads(result["content"][0]["text"])


log = {}


def record(key, value):
    log[key] = value
    print(key, value)


id1, id2 = "alpha-" + prefix, "beta-" + prefix
put(
    id1,
    "host",
    "QA-Alphastelle",
    fields={"address_mode": "reserved", "address": "192.0.2.13"},
)
put(id2, "network", "QA-Router")
h = tool("inspect", id=id1, sections=["base"])["base"]
types = tools["link"]["properties"]["add"]["items"]["properties"]["kind"]["enum"]
link = {"kind": "reserved_by", "from": id1, "to": id2}
actual = api("link", add=[link], remove=[], bases={id1: h}, key=key())["ok"]
record("reserved_by", dict(rest=actual, mcp_schema="reserved_by" in types))
record(
    "alias_search",
    {
        "api": api("find", q="QAAlphastelle")["count"],
        "mcp": tool("find", q="QAAlphastelle")["count"],
    },
)
with concurrent.futures.ThreadPoolExecutor(2) as pool:
    statuses = sorted(
        pool.map(lambda value: patch_object(id1, 1, version=value), ["1.2", "1.3"])
    )
assert statuses == [200, 409]
record("concurrent_save_http", statuses)
doc = "doc-" + prefix
for rev in [0, 1]:
    put(
        doc,
        "document",
        "QA-Handbuch",
        rev,
        text="Anleitung " + str(rev),
        fields={"verified": "2026-03-04"},
    )
data = api("inspect", id=doc)
record("document_verified_after_change", data["data"]["fields"].get("verified"))
old = tool("inspect", id=doc, rev=1)
assert old["data"]["text"] == "Anleitung 0"
record("read_previous_revision", True)
srv = "web-" + prefix
put(
    srv,
    "service",
    "QA-Web-" + prefix,
    endpoints=[
        dict(id="wan1", uri="https://app.example/a", scope="public"),
        dict(id="wan2", uri="https://app.example/b", scope="public"),
        dict(id="inside", uri="http://app.example:8080/", scope="internal"),
    ],
)
counts = [
    tool("find", q="QA-Web-" + prefix, unit="web", **opts)["count"]
    for opts in (
        dict(scope="public"),
        dict(scope="intranet"),
        dict(scope="public", port=8080),
        dict(scope="public", scheme="http"),
    )
]
assert counts == [2, 1, 0, 0]
record("endpoint_hits_public_internal_public8080_publicHTTP", counts)
project = "pr-" + prefix
put(project, "project", "QA-Projekt", fields={"summary": "Test brief"})
chron = "chron-" + prefix
put(chron, "chronicle", "Eintrag", parent=project)
res = request(
    "save_object",
    dict(id=chron, rev=1, fields=dict(source="changed"), key=key()),
    admin,
    None,
)
assert res[0] == 400 and res[1]["error"] == "immutable"
record("chronicle_immutable", True)
field = dict(
    kind="task",
    id="task-" + prefix,
    parent=project,
    name="Test",
    status="kein-definierter-status",
)
invalid_status = request(
    "save_object", dict(key=key(), data=field, rev=0), admin, None
)[0]
assert invalid_status == 400
record("unrecognised_task_status_http", invalid_status)
req = "req-" + prefix
evid = "ev-" + prefix
put(req, "requirement", "Ziel", parent=project)
put(evid, "evidence", "Probe", parent=project)


def hasgap():
    return any(
        row["id"] == req and "evidence" in row["missing"]
        for row in tool("inspect", view="report")["gaps"]
    )


status = [hasgap()]
tool(
    "link",
    add=[
        dict(
            link,
            kind="evidence_for",
            source_rev=1,
            target_rev=1,
            note="test",
            **{"from": evid, "to": req},
        )
    ],
    remove=[],
    bases={evid: tool("inspect", id=evid, sections=["base"])["base"]},
    key=key(),
)
status.append(hasgap())
assert patch_object(req, 1, criteria="Neue Kriterien") == 200
status.append(hasgap())
assert status == [True, False, True]
record("missing_evidence_before_link_after_link_after_edit", status)
e_id = "imp-ev-" + prefix
r_id = "imp-req-" + prefix
payload = {
    "format": "blockwart/1",
    "items": [
        {"kind": "evidence", "id": e_id, "parent": project, "name": "Probe"},
        {"kind": "requirement", "id": r_id, "parent": project, "name": "Anforderung"},
    ],
    "edges": [
        {
            "id": "ev-edge-" + prefix,
            "kind": "evidence_for",
            "from": e_id,
            "to": r_id,
            "note": "Messung",
            "source_rev": 99,
            "target_rev": 88,
        }
    ],
}
response = request("import", dict(file=payload), admin, None)
record("nonexistent_evidence_revision_preview_http", response[0])
if response[0] == 200:
    st = request(
        "import", dict(file=payload, apply=True, plan=response[1]["plan"]), admin, None
    )
    record("nonexistent_evidence_revision_apply_http", st[0])
    record(
        "nonexistent_evidence_revision_read_http",
        request("inspect", dict(id=e_id, rev=99), admin, None)[0],
    )
for i in ("g1", "g2"):
    gid = i + "-" + prefix
    put(gid, "network", i)
    api(
        "link",
        add=[
            {"kind": "routes_via", "from": id1, "to": gid, "prefix": "2001:db8:31::/64"}
        ],
        remove=[],
        bases={id1: api("inspect", id=id1, sections=["base"])["base"]},
        key=key(),
    )
record("equal_ipv6_routes", len(tool("trace", id=id1, ip="2001:db8:31::1")["routes"]))
ret = "recycle-" + prefix
put(ret, "host", "Alt")
api("retire", id=ret, rev=1, key=key())
res = request(
    "save_object",
    dict(rev=0, key=key(), data=dict(id=ret, name="Neu", kind="host")),
    admin,
    None,
)
record("deleted_id_reuse_http", res[0])
list_payload = {
    "format": "blockwart/1",
    "items": [
        dict(kind="host", id=f"p-{prefix}-{i}", name=f"Paging{prefix}-{i}")
        for i in range(51)
    ],
}
plan = api("import", file=list_payload)
api("import", file=list_payload, apply=True, plan=plan["plan"])
page = tool("find", q="Paging" + prefix, names_only=True, limit=50)
tail = tool("find", q="Paging" + prefix, names_only=True, limit=50, offset=page["next"])
assert len({r["id"] for r in page["rows"] + tail["rows"]}) == 51
record("paging", [len(page["rows"]), len(tail["rows"])])
assert log["reserved_by"] == {"rest": True, "mcp_schema": True}
assert (
    log["alias_search"]["api"] == log["alias_search"]["mcp"]
    and log["alias_search"]["api"] >= 1
)
assert log["equal_ipv6_routes"] == 2
assert log["nonexistent_evidence_revision_preview_http"] == 400
Path("test-runtime/qa.json").write_text(json.dumps(log, indent=2))
Path("test-runtime/ui-id").write_text(id1)
