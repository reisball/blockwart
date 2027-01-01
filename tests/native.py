"""Test the packaged installer. Optionally exercise a temporary user service (--systemd)."""

from pathlib import Path
import tempfile, http.client, socket, os, subprocess as sp, sys, json, time, zipfile, uuid

assert __debug__
os.umask(0o077)


def run(*cmd, cwd=None, ok=True):
    result = sp.run(cmd, cwd=cwd, check=ok, capture_output=True, text=True, timeout=25)
    if not ok:
        assert result.returncode
    return result.stdout


def post(host, port, path, payload={}, token="", origin=None, status=200):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=6)
    try:
        h = {
            "Host": host,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + token,
            "Origin": origin or "http://" + host,
        }
        c.request("POST", path, json.dumps(payload), h)
        r = c.getresponse()
        assert r.status == status, (r.status, status)
        return json.load(r) if status == 200 else None
    finally:
        c.close()


def wait(port):
    for _ in range(100):
        try:
            return post("localhost:" + str(port), port, "/api/status")
        except OSError:
            time.sleep(0.1)
    raise AssertionError("Startup timeout")


def install(root):
    with zipfile.ZipFile("Blockwart-lokal.zip") as z:
        for f in ["bin/blockwart-mcp", "run-local.sh", "stop-local.sh"]:
            assert z.getinfo("Blockwart/" + f).external_attr >> 16 & 0o100
        z.extractall(root)
    package = root / "Blockwart"
    target = root / "native app"
    cmd = ["python3", "install.py", str(target), "--local-only", "--port"]
    with socket.socket() as test:
        test.bind(("127.0.0.1", 0))
        port = str(test.getsockname()[1])
        run(*cmd, port, cwd=package, ok=False)
        assert not target.exists()
    run(*cmd, port, "--check", cwd=package)
    assert not target.exists()
    run(*cmd, port, cwd=package)
    run(*cmd, port, cwd=package, ok=False)
    assert (target / "runtime").stat().st_mode & 0o077 == 0
    assert not any(
        (target / f).exists()
        for f in ("node_modules", "src", "Access.json", "tests", "runtime/setup.key")
    )
    return target, int(port)


def check(root):
    target, port = install(root)
    key = target / "runtime/setup.key"
    for restart in range(2):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            if restart:
                port = sock.getsockname()[1]
        proc = sp.Popen(
            ["./run-local.sh"] + ([str(port)] if restart else []), cwd=target
        )
        try:
            assert (
                wait(port)["setup"] and int((target / "Port.txt").read_text()) == port
            )
            client = http.client.HTTPConnection("localhost", port)
            client.request("GET", "/")
            assert client.getresponse().status == 200
            client.close()
            diag = run("python3", "agentcheck.py", cwd=target)
            assert (
                json.loads(diag)["setup"]
                and "setup.key" in diag
                and key.read_text() not in diag
            )
            if not restart:
                first = key.read_text()
                continue
            assert key.read_text() != first
            host = f"localhost:{port}"
            post("wrong.invalid:" + str(port), port, "/api/status", status=403)
            post("localhost:999", port, "/api/status", status=403)
            for origin in [
                "https://" + host,
                "http://127.0.0.1:" + str(port),
                "null",
                "http://localhost:1234",
            ]:
                post(host, port, "/api/status", origin=origin, status=403)
            login = dict(name="Fixture", password="generated-123")
            post(host, port, "/api/login", dict(login, setup=first), status=403)
            admin = post(host, port, "/api/login", dict(login, setup=key.read_text()))[
                "session"
            ]
            assert not key.exists()
            token = post(
                host,
                port,
                "/api/account",
                dict(
                    name="Client",
                    role="reader",
                    kind="agent",
                    token=dict(mode="read", label="CI", days=1),
                ),
                admin,
            )["token"]["value"]
            for hostname in ["localhost", "127.0.0.1"]:
                h = hostname + ":" + str(port)
                assert post(h, port, "/api/login", login)["session"]
                body = dict(jsonrpc="2.0", method="tools/list", params={}, id=1)
                post(h, port, "/mcp", body, status=401)
                assert post(h, port, "/mcp", body, token)["result"]["tools"]
            assert not json.loads(run("python3", "agentcheck.py", cwd=target))["setup"]
            assert first not in (target / "runtime/server.log").read_text()
        finally:
            if proc.poll() is None:
                run("./stop-local.sh", cwd=target)
            proc.wait(timeout=10)
    if "--systemd" in sys.argv:
        unit = "blockwart-test-" + uuid.uuid4().hex + ".service"
        ctl = ["systemctl", "--user"]
        try:
            run(
                "systemd-run",
                "--user",
                "--unit=" + unit,
                "--property=WorkingDirectory=" + str(target),
                "--property=UMask=0077",
                "--setenv=BW_DIR=" + str(target / "runtime"),
                str(target / "bin/blockwart-mcp"),
            )
            assert not wait(port)["setup"]
            run(*ctl, "is-active", unit)
            run(*ctl, "restart", unit)
            assert not wait(port)["setup"]
            assert post(host, port, "/api/login", login)["session"]
        finally:
            run(*ctl, "stop", unit)
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", port)) != 0
    print(
        "OK native package, reserved port, no overwrite, headless key rotation, localhost + IPv4, port persistence, MCP, stop",
        "and user service restart" if "--systemd" in sys.argv else "",
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
