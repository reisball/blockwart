"""Run only on the synthetic catalog in test-runtime/suite."""

from pathlib import Path
import urllib.request as req, urllib.error, json, uuid, os, sys

assert __debug__
port = os.environ.get("BW_TEST_PORT", "39742")
assert port in ("39742", "39764")
base = f"http://127.0.0.1:{port}/api/"
folder = Path(os.environ.get("BW_TEST_ROOT", "test-runtime/suite"))
assert folder.resolve().parent == Path("test-runtime").resolve() and (
    folder.name == "suite" or folder.name.startswith("qa-")
)
password = "Example-only-admin-123"


def call(path, d=None, token="", status=200):
    if path == "mcp":
        d = {"jsonrpc": "2.0", **d}
    body = json.dumps(d or {}).encode()
    r = req.Request(
        (base[:-4] if path == "mcp" else base) + path,
        data=body,
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
        },
    )
    try:
        resp = req.urlopen(r, timeout=20)
    except urllib.error.HTTPError as ex:
        resp = ex
    if path == "mcp" and status == 401:
        assert resp.status == 401 and not resp.read()
        return {}
    data = json.load(resp)
    assert resp.status == status, (path, resp.status, data.get("error", ""))
    return data


if __name__ == "__main__":
    setup = call("status")["setup"]
    admin = call(
        "login",
        {
            "name": "Admin",
            "password": password,
            "setup": (folder / "setup.key").read_text() if setup else "",
        },
    )["session"]

    def run(op, data=None, status=200):
        return call(op, data, admin, status)

    assert run("snapshot")["me"]["admin"]
    owner = next(u for u in run("accounts") if u["name"] == "Admin")
    run("account", {**owner, "active": False}, 400)
    file = json.loads(Path("examples/beispiel.json").read_text(encoding="utf-8"))
    plan = run("import", {"file": file})
    if setup:
        assert len(plan["new"]) == 16 and not run("snapshot")["items"]
        broken = {
            **file,
            "edges": file["edges"]
            + [dict(id="invalid", kind="uses", **{"from": "photos", "to": "absent"})],
        }
        run("import", {"file": broken, "apply": True}, 400)
        assert not run("snapshot")["items"]
        run("import", {"file": file, "apply": True, "plan": "old"}, 409)
        run("import", {"file": file, "apply": True, "plan": plan["plan"]})
    assert run("import", {"file": file})["skipped"] == 24
    print(
        "OK setup, last admin, import validation, preview, stale plan, atomic apply, duplicate prevention"
    )
    token = {"label": "Desktop", "mode": "read", "days": 30}
    grant = {"target": "photos", "tree": False, "level": "read"}
    bot = run(
        "account",
        {
            "name": "Robot" + uuid.uuid4().hex[:5],
            "kind": "agent",
            "role": "scoped",
            "grants": [grant],
            "token": token,
        },
    )
    raw = bot["token"]["value"]
    assert raw not in str(run("accounts")) and raw not in str(
        run("history", {"audit": True})
    )
    assert call("accounts", token=raw, status=403)
    assert call("snapshot", token=raw)["items"].keys() == {"photos"}
    view = call("inspect", {"id": "photos"}, raw)
    assert (
        len(view["data"]["endpoints"]) == 2
        and "proxy" not in str(view)
        and not view["links"]
    )
    assert call("find", {"scope": "public", "scheme": "http"}, raw)["count"] == 0
    assert (
        call("find", {"scope": "public", "scheme": "https", "port": 443}, raw)["count"]
        == 1
    )
    assert (
        len(call("mcp", {"id": 1, "method": "tools/list"}, raw)["result"]["tools"]) == 4
    )
    call("comment", {"id": "photos", "text": "oops", "key": "abc"}, raw, 403)
    info = next(u for u in run("accounts") if u["id"] == bot["id"])
    run(
        "account",
        {**info, "grants": [{"target": "nas", "tree": True, "level": "edit"}]},
    )
    assert set(call("snapshot", token=raw)["items"]) == {"photos", "nas", "vm"}
    call("comment", {"id": "photos", "text": "oops", "key": "abc"}, raw, 403)
    second = run(
        "token", dict(token, id=bot["id"], old=bot["token"]["id"], mode="write")
    )
    call("snapshot", token=raw, status=401)
    agent = second["value"]
    assert (
        len(call("mcp", {"id": 1, "method": "tools/list"}, agent)["result"]["tools"])
        == 8
    )
    request = {
        "id": 3,
        "method": "tools/call",
        "params": {"name": "blockwart.find", "arguments": {"scope": "public"}},
    }
    assert (
        json.loads(call("mcp", request, agent)["result"]["content"][0]["text"])["count"]
        == 1
    )
    call("accounts", token=agent, status=403)
    command = {"id": "photos", "text": uuid.uuid4().hex, "key": uuid.uuid4().hex}
    call("comment", command, agent)
    call("comment", command, agent)
    assert (
        sum(
            e["action"] == "comment" and e["detail"]["text"] == command["text"]
            for e in call("history", {"id": "photos"}, agent)
        )
        == 1
    )
    call("comment", dict(command, text="other"), agent, 409)
    run("token", {"id": bot["id"], "old": second["id"], "revoke": True})
    call("snapshot", token=agent, status=401)
    print(
        "OK agent scope, read cap, subtree, token rotation, revoke, MCP, audit redaction, idempotency"
    )
    assert len(run("trace", {"id": "nas", "ip": "192.0.2.42"})["routes"]) == 1
    assert not run("trace", {"id": "nas", "ip": "192.0.2.43"})["routes"]
    o = {"kind": "document", "id": uuid.uuid4().hex, "name": "Test note"}
    run("save_object", {"data": o, "key": uuid.uuid4().hex})
    run(
        "save_object",
        {"data": dict(o, name="Changed"), "rev": 1, "key": uuid.uuid4().hex},
    )
    run("save_object", {"data": o, "rev": 1, "key": uuid.uuid4().hex}, 409)
    assert run("inspect", {"id": o["id"], "rev": 1})["data"]["name"] == "Test note"
    snap = run("snapshot")
    link = {
        "add": [
            {
                "id": "note" + o["id"],
                "from": o["id"],
                "to": "photos",
                "kind": "documents",
            }
        ],
        "remove": [],
        "bases": snap["bases"],
        "key": uuid.uuid4().hex,
    }
    run("link", link)
    run(
        "link", dict(link, key=uuid.uuid4().hex, add=[], remove=["note" + o["id"]]), 409
    )
    run("retire", {"id": o["id"], "rev": 2, "key": uuid.uuid4().hex})
    backup = run("backup")["file"]
    saved = json.loads((folder / backup).read_text(encoding="utf8"))
    assert not saved["tokens"] and raw not in str(saved)
    (folder / "restore-file").write_text(backup)
    print("OK routes, revisions, link conflict, retire, backup")
