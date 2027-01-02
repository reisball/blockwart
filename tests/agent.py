"""Compare authorized capabilities and payload sizes on the isolated catalog."""

from flow import call, password, folder
import json, uuid, subprocess, sys, os
from pathlib import Path

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]


def api(op, data={}):
    return call(op, data, admin)


suffix = uuid.uuid4().hex[:8]


def agent(role, **params):
    return api(
        "account",
        {
            "name": "test-" + uuid.uuid4().hex[:7],
            "role": role,
            "kind": "agent",
            "active": True,
            **params,
        },
    )["token"]["value"]


full = agent(
    "admin",
    vault="manage",
    token={
        "mode": "full",
        "safe": True,
        "label": "admin",
        "confirmed": True,
        "days": 1,
    },
)
reader = agent(
    "scoped",
    grants=[{"target": "photos", "tree": False, "level": "read"}],
    token={"mode": "read", "label": "test", "days": 1},
)


def rpc(token, method, params={}):
    return call(
        "mcp", {"id": 1, "jsonrpc": "2.0", "method": method, "params": params}, token
    )["result"]


def tool(token, op, **kw):
    r = rpc(token, "tools/call", {"name": "blockwart." + op, "arguments": kw})
    assert not r.get("isError"), (op, r["content"][0]["text"][:24])
    return json.loads(r["content"][0]["text"])


def size(x):
    return len(json.dumps(x, separators=(",", ":"), ensure_ascii=False).encode())


tools = json.loads(Path("agents/tools.json").read_text(encoding="utf-8-sig"))
assert len({t["name"] for t in tools}) == len(tools) == 21
assert rpc(full, "tools/list")["tools"] == tools
assert len(rpc(reader, "tools/list")["tools"]) == 4
q = {"q": "Fotodienst", "limit": 1}
short = tool(full, "find", **q)
card = short["rows"][0]
assert card["id"] == "photos" and {r["id"] for r in card["work"]} >= {
    "doc",
    "run",
    "project",
}
assert {e["scope"] for e in card["endpoints"]} == {"public", "internal"}
assert (
    card["activity"]
    and not card.get("placement")
    and card["compute"]["placement"] == "unknown"
)  # grouping alone is not execution
tiny = tool(reader, "find", **q)
assert all(
    x not in str(tiny)
    for x in ["operations_runbook_for", "documents", "project", "proxy"]
)
assert tiny["rows"][0]["access"] == False
assert len(tool(reader, "inspect", ids=["photos", "doc", "run"])["rows"]) == 1
assert len(tool(full, "inspect", ids=["photos", "doc", "run"])["rows"]) == 3
only = tool(full, "inspect", id="photos", sections=["placement"])
assert set(only) == {"placement", "id", "etag", "rev"}
assert tool(
    full, "inspect", id="photos", sections=["placement"], if_none_match=only["etag"]
)["unchanged"]
base = tool(full, "inspect", id="photos")
assert tool(full, "inspect", view="report")["counts"]["service"] >= 2
assert len(tool(reader, "inspect", view="graph")["nodes"]) == 1
assert [x["id"] for x in tool(full, "trace", id="run", to="doc")["path"]] == [
    "run",
    "photos",
    "doc",
]
tool(full, "comment", id="doc", key=uuid.uuid4().hex, text="fixture")
cached = tool(reader, "find", **q, if_none_match=tiny["etag"])
assert cached == {"unchanged": True, "etag": tiny["etag"]}
q2 = {"q": "Dokument", "limit": 3}
assert "data" in base and "context" in base
assert size(short) < size(base) and size(cached) < 100
print(
    "OK cross-area card, sections, batch, graph, reports, path and visibility-safe cache. UTF-8 bytes:",
    size(short),
    "card /",
    size(base),
    "inspect /",
    size(cached),
    "unchanged",
)
item = (folder / "ops-id").read_text()
events = tool(full, "history", id=item, field="version", actor="Writer")["events"]
assert (
    events
    and events[0]["name"]
    and events[0]["via"] == "Client Writer"
    and events[0]["changes"]["fields.version"]["after"] == "0.4.3"
)
assert not tool(full, "history", id=item, field="version", since=events[0]["at"])[
    "events"
]
for file, text in [
    (suffix + ".md", "# Heading\nDoc"),
    (suffix + ".csv", "id,kind,name\ncsv-" + suffix + ",host,Demo"),
]:
    args = {"filename": file, "text": text}
    preview = tool(full, "import", **args)
    assert len(preview["new"]) == 1
    tool(full, "import", apply=True, plan=preview["plan"], **args)
    assert tool(full, "import", **args)["skipped"] == 1
tool(full, "safe", mode="lock", confirmed=True)
tool(
    full, "safe", mode="unlock", passphrase="only-for-isolated-fixtures", confirmed=True
)

lines = [
    {"jsonrpc": "2.0", "method": "tools/list", "id": 1},
    {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "id": 2,
        "params": {"name": "blockwart.find", "arguments": q},
    },
]


def run():
    p = subprocess.run(
        [sys.executable, "agents/mcp.py"],
        input="".join(json.dumps(x) + "\n" for x in lines),
        capture_output=True,
        check=True,
        text=True,
        env={
            **os.environ,
            "BW_PORT": os.environ.get("BW_TEST_PORT", "39742"),
            "BLOCKWART_TOKEN": reader,
            "BW_TOOLS": "find,history",
        },
    )
    assert reader not in p.stdout + p.stderr
    listing, result = [json.loads(line)["result"] for line in p.stdout.splitlines()]
    assert len(listing["tools"]) == 2
    return result


plain = run()
assert (
    json.loads(plain["content"][0]["text"]) == tool(reader, "find", **q)
    and "structuredContent" not in plain
)
print(
    "OK all 21 tools for opted-in full admin, 4 standard read tools, CSV and MD via MCP, audit cursor, safe lock/unlock, stdio selection and one payload. Bytes",
    size(plain),
)
