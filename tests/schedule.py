"""Exercise the actual scheduler and HTTP transports, with only source time controlled.
Launched by the Rust test harness. The packaged binary has no test clock.
"""

from datetime import datetime, timezone
from pathlib import Path
import http.client, json, os, socket, subprocess, sys, tempfile, time
from pve_fixture import start, hits, secret, Fixture, key, rows, canary

assert __debug__
os.umask(0o077)
instant = 1800000000
login = dict(name="Operator", password=key())
phrase = key()
session = ""


def advance(t):
    tmp = root / "next-clock"
    tmp.write_text(str(t))
    tmp.replace(clock)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000Z")


def post(op, data=None, token=None, expected=200):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request(
            "POST",
            "/mcp" if op == "mcp" else "/api/" + op,
            json.dumps(data or {}),
            {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": "Bearer " + (session if token is None else token),
            },
        )
        response = connection.getresponse()
        payload = json.load(response)
        assert response.status == expected, (op, response.status, payload.get("error"))
        return payload
    finally:
        connection.close()


def boot():
    global process, session
    process = subprocess.Popen(
        [
            sys.argv[1],
            "--exact",
            "sources::schedule_test::restart_and_unlock",
            "--nocapture",
        ],
        cwd=root,
        env={
            "PATH": os.environ["PATH"],
            "NO_PROXY": "127.0.0.1",
            "BW_PORT": str(port),
            "BW_TEST_SOURCE_CLOCK": str(clock),
        },
    )
    for _ in range(150):
        assert process.poll() is None
        try:
            setup = post("status")["setup"]
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise AssertionError("startup")
    setup_key = (root / "runtime/setup.key").read_text() if setup else ""
    session = post("login", dict(login, setup=setup_key))["session"]


def source(mode, **kwargs):
    return post("source", dict(mode=mode, **kwargs))


def row():
    return source("list")["sources"][0]


def check_transport():
    direct = post("source", dict(mode="list"), agent)
    result = post(
        "mcp",
        dict(
            jsonrpc="2.0",
            id=4,
            method="tools/call",
            params={"name": "blockwart.source", "arguments": {"mode": "list"}},
        ),
        agent,
    )["result"]
    assert json.loads(result["content"][0]["text"]) == direct
    assert direct["sources"][0] == row()
    for value in (secret, canary, entry, phrase):
        assert value not in str(direct)
    return direct["sources"][0]


def wait_until(condition):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        current = row()
        if condition(current):
            return current
        time.sleep(0.1)
    raise AssertionError("scheduler did not transition")


def schedule(seconds):
    current = row()
    return source(
        "schedule",
        id=current["id"],
        rev=current["rev"],
        seconds=seconds,
        confirmed=True,
    )


def safe(mode):
    post("safe", dict(mode=mode, passphrase=phrase))


def state():
    return post("inspect", dict(id=guest))["compute"]


with tempfile.TemporaryDirectory() as path:
    root = Path(path)
    clock = root / "clock"
    advance(instant)
    fixture = start(path)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    process = None
    try:
        boot()
        safe("initialize")
        owner = post("accounts")[0]
        agent = post(
            "token",
            dict(
                id=owner["id"],
                label="source",
                mode="full",
                safe=True,
                confirmed=True,
                days=1,
            ),
        )["value"]
        limited = post(
            "token",
            dict(
                id=owner["id"],
                label="limited",
                mode="full",
                safe=False,
                confirmed=True,
                days=1,
            ),
        )["value"]
        host = post(
            "save_object",
            dict(
                key=key(),
                data=dict(kind="host", name="Node", compute=dict(type="physical_host")),
            ),
        )["id"]
        entry = post(
            "safe", dict(mode="write", id=host, rev=0, label="Fixture", value=secret)
        )["entry"]
        src = source(
            "register",
            name="Clock",
            provider="proxmox",
            base=f"https://127.0.0.1:{fixture.server_port}",
            ca=(root / "ca.pem").read_text(),
            target=host,
            entry=entry,
            confirmed=True,
        )
        assert not src["success"] and not src["schedule"]["enabled"] and not hits
        assert src == check_transport()
        args = dict(id=src["id"], rev=src["rev"])
        plan = source("preview", **args)
        source("apply", plan=plan["plan"], **args)
        guest = post("find", dict(q=rows[1]["name"], compact=True))["rows"][0]["id"]
        advance(instant + 1)
        first = schedule(900)
        assert first["schedule"] == dict(
            enabled=True, blocked_reason=None, due=True, overdue=False, due_at=None
        )
        ok = wait_until(lambda s: s["rev"] > first["rev"])
        due = instant + 901
        assert ok["success"] == iso(instant + 1) and ok["schedule"]["due_at"] == due
        process.terminate()
        process.wait(15)
        hits.clear()
        advance(due - 1)
        boot()
        before = check_transport()
        assert before["schedule"] == dict(
            enabled=True,
            blocked_reason="safe_locked",
            due_at=due,
            due=False,
            overdue=False,
        )
        audit = post("history", dict(audit=True))
        advance(due)
        blocked = check_transport()
        assert blocked["schedule"] == dict(
            enabled=True,
            blocked_reason="safe_locked",
            due_at=due,
            due=True,
            overdue=True,
        )
        assert state()["freshness"] == "stale"
        for k in ("rev", "attempt", "success", "error"):
            assert blocked[k] == ok[k]
        post("source", dict(mode="list"), limited, 403)
        assert "blockwart.source" not in str(
            post("mcp", dict(jsonrpc="2.0", id=5, method="tools/list"), limited)
        )
        late = due + 3600
        advance(late)
        old = state()
        assert old["freshness"] == "stale"
        time.sleep(6.4)
        assert row() == blocked and state() == old and not hits
        assert post("history", dict(audit=True)) == audit

        Fixture.block_path = "/api2/json/version"
        rows[1]["status"] = "stopped"
        safe("unlock")
        assert Fixture.paused.wait(12)
        assert state() == old and not row()["schedule"]["blocked_reason"]
        Fixture.resume.set()
        recovered = wait_until(lambda s: s["rev"] > blocked["rev"])
        assert (
            recovered["success"] == iso(late) and recovered["rev"] == blocked["rev"] + 1
        )
        assert recovered["schedule"]["due_at"] == late + 900
        assert state()["state"] == "stopped" and state()["freshness"] == "observed"
        time.sleep(3.3)
        assert sum(p == Fixture.block_path for p, _ in hits) == 1
        assert row() == recovered and all(valid for _, valid in hits)
        Fixture.block_path = None
        Fixture.error = True
        advance(late + 900)
        failed = wait_until(lambda s: s["error"] == "source_http")
        assert failed["success"] == recovered["success"] and failed["attempt"] == iso(
            late + 900
        )
        assert failed["schedule"]["due_at"] == late + 1800
        safe("lock")
        relocked = check_transport()
        assert (
            relocked["schedule"]["blocked_reason"] == "safe_locked"
            and relocked["error"] == "source_http"
        )
        assert not relocked["schedule"]["overdue"]
        advance(late + 1800)
        assert check_transport()["schedule"]["overdue"]
        disabled = schedule(0)
        assert disabled["schedule"] == dict(
            enabled=False, blocked_reason=None, due=False, overdue=False, due_at=None
        )
        assert disabled == check_transport()
        assert secret not in str(post("history", dict(audit=True))) + str(
            post("snapshot")
        )
        print(
            "OK #842 controlled restart, lock, due boundary, no requests or churn, single catch-up, failure, re-lock and disable"
        )
    finally:
        Fixture.resume.set()
        if process and process.poll() is None:
            process.terminate()
            process.wait(15)
        fixture.shutdown()
        fixture.server_close()
