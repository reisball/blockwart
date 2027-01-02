"""Independent MCP checks for all advertised tools, with loopback-only test services."""

import http.server, json, os, subprocess, sys, threading, time, urllib.error, urllib.request, uuid
from pathlib import Path

assert __debug__
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents"))
from blockwart_memory import refresh, Stop

root = Path("test-runtime") / ("mcp-" + uuid.uuid4().hex)
root.mkdir(parents=True)


class Local(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path != "/health":
            assert (
                self.path == "/v1/secret/data/blockwart/credential"
                and self.headers["X-Vault-Token"] == "test"
            )
        self.send_response(200)
        self.end_headers()
        self.wfile.write(
            b'{"data":{"data":{"value":"fixture-only"},"metadata":{"version":1}}}'
        )


mock = http.server.HTTPServer(("127.0.0.1", 0), Local)
threading.Thread(target=mock.serve_forever, daemon=True).start()
host = f"http://127.0.0.1:{mock.server_port}"
base = "http://127.0.0.1:39765/"
proc = subprocess.Popen(
    ["./bin/blockwart-mcp"],
    env=dict(
        os.environ,
        BW_PORT="39765",
        BW_DIR=str(root),
        BAO_TOKEN="test",
        BAO_ADDR=host,
        BW_ALLOWED_HOSTS="127.0.0.1",
    ),
)
client = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(path, data, tok=""):
    req = urllib.request.Request(
        base + path,
        data=json.dumps(data).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + tok,
        },
    )
    with client.open(req, timeout=10) as res:
        return json.load(res)


def rpc(token, method, **params):
    return request(
        "mcp", {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}, token
    )


def tool(op, **args):
    res = rpc(master, "tools/call", name="blockwart." + op, arguments=args)["result"]
    assert not res.get("isError"), (op, res["content"][0]["text"][:24])
    assert len(res["content"]) == 1 and "structuredContent" not in res
    passed.add("blockwart." + op)
    return json.loads(res["content"][0]["text"])


def save(i, k, n, **extra):
    return tool(
        "save_object",
        data={"id": i, "kind": k, "name": n, **extra},
        rev=0,
        key=uuid.uuid4().hex,
    )


def account(name, role, mode, **extra):
    return request(
        "api/account",
        {
            "name": name,
            "kind": "agent",
            "role": role,
            "token": {
                "days": 1,
                "mode": mode,
                "label": "fixture",
                "confirmed": True,
                "safe": mode == "full",
            },
            **extra,
        },
        session,
    )


passed = set()
try:
    for _ in range(90):
        assert proc.poll() is None
        if (root / "setup.key").exists():
            break
        time.sleep(0.2)
    time.sleep(0.4)
    assert proc.poll() is None
    session = request(
        "api/login",
        {
            "name": "Fixture",
            "password": "Fixture-test-1234",
            "setup": (root / "setup.key").read_text(),
        },
    )["session"]
    master = account("Boss", "admin", "full", vault="manage")["token"]["value"]
    viewer = account("Viewer", "reader", "read")["token"]
    editor = account("Editor", "editor", "write")["token"]
    metrics = {}
    for role, token, total in (
        ("reader", viewer["value"], 4),
        ("editor", editor["value"], 8),
        ("admin", master, 21),
    ):
        listing = rpc(token, "tools/list")["result"]
        assert len(listing["tools"]) == total
        metrics[role] = listing
    assert listing["tools"] == json.loads(Path("agents/tools.json").read_text())
    spec = next(t for t in listing["tools"] if t["name"] == "blockwart.link")
    assert (
        "reserved_by"
        in spec["inputSchema"]["properties"]["add"]["items"]["properties"]["kind"][
            "enum"
        ]
    )
    for op in ("account", "token", "safe", "backup", "source", "save_object", "retire"):
        assert (
            rpc(viewer["value"], "tools/call", name="blockwart." + op, arguments={})[
                "error"
            ]["code"]
            == -32602
        )
    payload = json.loads(Path("examples/beispiel.json").read_text())
    plan = tool("import", file=payload)["plan"]
    tool("import", file=payload, plan=plan, apply=True)
    metrics["full"] = tool("inspect", id="photos")
    metrics["compact"] = tool("find", q="Fotodienst", limit=1)
    metrics["names"] = tool("find", q="Fotodienst", limit=1, names_only=True)
    metrics["repeat"] = tool(
        "find", q="Fotodienst", limit=1, if_none_match=metrics["compact"]["etag"]
    )
    assert metrics["repeat"]["unchanged"]
    assert (
        metrics["names"]["rows"][0]["id"]
        == metrics["compact"]["rows"][0]["id"]
        == "photos"
    )
    keys = ["photos", "doc", "run", "project"]
    metrics["batch"] = tool("inspect", ids=keys, sections=["name", "kind"])
    assert [r["id"] for r in metrics["batch"]["rows"]] == keys
    assert all(
        set(r) == {"name", "kind", "id", "rev"} for r in metrics["batch"]["rows"]
    )
    assert tool("trace", id="run", to="doc")["path"][1]["id"] == "photos"
    save("work1", "task", "Check", parent="project")
    assert (
        tool(
            "save_object", id="work1", fields={"version": "2"}, rev=1, key="work-patch"
        )["rev"]
        == 2
    )
    save("long", "document", "Reference", text="x" * 5000)
    tool(
        "save_object",
        data={
            "id": "long",
            "name": "Reference",
            "kind": "document",
            "text": "y" * 5000,
        },
        rev=1,
        key="rev-2",
    )
    metrics["history"] = tool("history", id="long", limit=1)
    metrics["historyFull"] = tool("history", id="long", limit=1, compact=False)
    assert (
        metrics["history"]["events"][0]["truncated"]
        and len(metrics["historyFull"]["events"][0]["detail"]["text"]) == 5000
    )
    field = {
        "label": "Fixture",
        "key": "x_fixture",
        "kind": "device",
        "widget": "vlans",
    }
    tool(
        "define_field",
        field=field,
        plan=tool("define_field", field=field, preview=True)["plan"],
    )
    basehash = tool("inspect", id="long", sections=["base"])["base"]
    assert tool(
        "link",
        add=[{"from": "long", "to": "photos", "kind": "documents"}],
        remove=[],
        bases={"long": basehash},
        key="links",
    )["ok"]
    tool("comment", id="long", text="ok", key="message")
    tool(
        "reference",
        id="photos",
        key="reference",
        rev=0,
        store="openbao",
        method="api",
        locator="test/alias",
    )
    tool("safe", mode="list", id="photos")
    tool("source", mode="list")
    save("credential", "credential", "Fixture")
    assert tool("vault", id="credential", mode="read")["value"] == "fixture-only"
    save("checks", "service", "Fixture", fields={"monitor": host + "/health"})
    args = {
        "id": "checks",
        "field": "monitor",
        "rev": 1,
        "url": host + "/health",
        "confirmed": True,
    }
    assert tool("probe", **args)["state"] == "ok"
    tool("schedule", **args, seconds=300, previous=0)
    tool("schedule", **args, seconds=0, previous=300)
    uid = tool("account", kind="agent", role="reader", name="Lab")["id"]
    issued = tool("token", id=uid, days=1, mode="read", label="Fixture")
    assert tool("accounts", id=uid)["accounts"][0]["tokens"][0]["id"] == issued["id"]
    metrics["users"] = tool("accounts")
    assert len(tool("accounts", q="Lab")["accounts"]) == 1 and "tokens" not in str(
        metrics["users"]
    )
    assert tool("export")["items"] and (root / tool("backup")["file"]).exists()
    save("node1", "host", "Alpha")
    save("node2", "host", "Beta")
    save("node3", "host", "Gamma")
    save("node4", "host", "Delta")
    memory = root / "MEMORY.md"
    memory.write_text("# Unrelated\nKeep this.\n")
    grants = [
        {"target": f"node{n}", "level": "read", "tree": False} for n in range(1, 5)
    ]
    a = account("Private", "scoped", "read", grants=grants)
    tok = a["token"]
    os.environ["BLOCKWART_BW_PRIVATE_TOKEN"] = tok["value"]

    def sync(pins=None, apply=True):
        return refresh(root, "private", base + "mcp", tok["id"], pins, apply)

    pins = ["node1", "node2", "node3", "node4", "photos", "credential"]
    assert sync(pins, False)["count"] == 4 and "Alpha" not in memory.read_text()
    sync(pins)
    with memory.open("a") as f:
        f.write("End of notes\n")
    tool("retire", id="node2", rev=1, key="retire")
    tool(
        "save_object",
        rev=1,
        key="rename",
        data={"id": "node1", "name": "Renamed", "kind": "host"},
    )
    tool(
        "account",
        id=a["id"],
        name="Private",
        kind="agent",
        role="scoped",
        rev=1,
        grants=[grants[0], grants[3]],
    )
    assert sync()["count"] == 2
    text = memory.read_text()
    assert all(
        t in text for t in ("Renamed", "node1", "Delta", "End of notes", "Keep this.")
    ) and not any(
        t in text
        for t in (
            "Beta",
            "node2",
            "node3",
            "Alpha",
            "Gamma",
            "photos",
            "credential",
            tok["value"],
        )
    )
    del os.environ["BLOCKWART_BW_PRIVATE_TOKEN"]
    try:
        sync()
    except Stop:
        pass
    else:
        raise AssertionError()
    assert "STALE" in memory.read_text() and "Delta" in memory.read_text()
    os.environ["BLOCKWART_BW_PRIVATE_TOKEN"] = tok["value"]
    sync()
    assert "STALE" not in memory.read_text()
    tool("token", id=a["id"], old=tok["id"], revoke=True)
    try:
        sync()
    except Stop:
        pass
    else:
        raise AssertionError()
    assert "node1" not in memory.read_text() and "End of notes" in memory.read_text()
    expected = {t["name"] for t in listing["tools"]}
    assert passed == expected, expected - passed
    print(
        "OK",
        len(passed),
        "MCP tools via HTTP incl. task edits, filtered accounts, compact diffs, Memory sync, rename, delete, grants, failure, recovery and revoke",
    )
    for excluded in (master, tok["value"], issued["value"], "fixture-only"):
        assert excluded not in str(metrics)
    Path("test-runtime/catalog-metrics.json").write_text(json.dumps(metrics))
finally:
    proc.terminate()
    proc.wait(15)
    mock.shutdown()
