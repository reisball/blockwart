"""Run with unshare -Urn python3 tests/lan.py. No host routing, real interfaces or firewall."""

import hashlib, os, http.client, tempfile, json, ssl, time, socket, subprocess as sp, sys
from pathlib import Path
from native import run, wait, install, post

assert __debug__ and Path("/proc/self/uid_map").read_text().split()[-1] == "1"
assert set(name for _, name in socket.if_nameindex()) == (
    {"lo", "client0"} if len(sys.argv) > 1 else {"lo"}
)
address = "10.77.0.1"
port = 18443
host = f"{address}:{port}"
rpc = {"id": 1, "jsonrpc": "2.0", "method": "tools/list", "params": {}}


def client(cert):
    config = json.load(sys.stdin)
    if not config["enabled"]:
        for p in (port, config["local"]):
            with socket.socket() as test:
                test.settimeout(3)
                assert test.connect_ex((address, p)) != 0
        return
    ctx = ssl.create_default_context(cafile=cert)

    def request(ip, path, expect, token="", domain=host, origin="https://" + host):
        conn = http.client.HTTPSConnection(
            address, port, context=ctx, timeout=5, source_address=(f"10.77.0.{ip}", 0)
        )
        try:
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Host": domain,
                "Origin": origin,
                "Authorization": "Bearer " + token,
            }
            conn.request(
                "POST", path, json.dumps(rpc if path == "/mcp" else {}), headers
            )
            res = conn.getresponse()
            assert res.status == expect, (path, res.status, expect)
            if expect == 200:
                return json.load(res)
        finally:
            conn.close()

    assert request(2, "/api/status", 200) == {"setup": False, "ready": True}
    assert (
        request(2, "/api/connection", 200)["private"]["mcp"]
        == "https://" + host + "/mcp"
    )
    request(2, "/api/status", 403, domain="localhost:18443")
    request(2, "/api/status", 403, origin="http://" + host)
    request(2, "/api/status", 403, origin="https://bad.invalid")
    request(2, "/mcp", 401, "wrong-token")
    request(2, "/mcp", 401)
    assert request(2, "/mcp", 200, config["token"])["result"]["tools"]
    assert not request(4, "/api/connection", 200)["test_mcp"]
    request(4, "/mcp", 403, config["token"])
    request(5, "/api/status", 403)
    request(5, "/mcp", 200, config["token"])
    try:
        request(3, "/api/status", 200)
    except (ConnectionError, ssl.SSLError):
        pass
    else:
        raise AssertionError("Unlisted peer")


def exercise(root, peer):
    ns = ["nsenter", "-t", str(peer.pid), "-n"]
    run("ip", "link", "set", "lo", "up")
    run("ip", "link", "add", "server0", "type", "veth", "peer", "name", "client0")
    run("ip", "link", "set", "client0", "netns", str(peer.pid))
    run("ip", "addr", "add", address + "/24", "dev", "server0")
    run("ip", "link", "set", "server0", "up")
    for n in range(2, 6):
        run(*ns, "ip", "addr", "add", f"10.77.0.{n}/24", "dev", "client0")
    run(*ns, "ip", "link", "set", "client0", "up")
    target, local = install(root)
    key = root / "key.pem"
    cert = root / "cert.pem"
    run(
        "openssl",
        "req",
        "-nodes",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-keyout",
        key,
        "-out",
        cert,
        "-days",
        "1",
        "-subj",
        "/CN=private-test",
        "-addext",
        "subjectAltName=IP:" + address,
    )
    cmd = [
        "python3",
        "access.py",
        "--lan",
        address,
        "--web",
        "10.77.0.2,10.77.0.4",
        "--mcp",
        "10.77.0.2,10.77.0.5",
        "--certificate",
        cert,
        "--key",
        key,
        "--https-port",
        str(port),
    ]
    sp.run(
        cmd,
        cwd=target,
        stdin=sp.DEVNULL,
        stdout=sp.DEVNULL,
        stderr=sp.DEVNULL,
        check=False,
    )
    assert not (target / "Access.json").exists()
    for mode in ["local", "private", "restart", "revert"]:
        if mode == "private":
            run(*cmd, "--confirm-lan", cwd=target)
        if mode == "revert":
            run("python3", "access.py", "--local-only", cwd=target)
        proc = sp.Popen(["./bin/blockwart-mcp"], cwd=target)
        try:
            pending = wait(local)["setup"]
            if mode == "local":
                assert pending
                h = "localhost:" + str(local)
                session = post(
                    h,
                    local,
                    "/api/login",
                    dict(
                        name="Admin",
                        password="test-only-hello",
                        setup=(target / "runtime/setup.key").read_text(),
                    ),
                )["session"]
                token = post(
                    h,
                    local,
                    "/api/account",
                    dict(
                        name="Client",
                        role="reader",
                        kind="agent",
                        token=dict(mode="read", label="CI", days=1),
                    ),
                    session,
                )["token"]["value"]
            else:
                assert not pending
            if mode == "restart":
                # Simulate the legacy layout in a private LAN namespace.
                (target / "VERSION").unlink()
                package = Path("Blockwart-lokal.zip").resolve()
                cfg = (target / "Access.json").read_bytes()
                run(
                    "./blockwart",
                    "update",
                    "--package",
                    str(package),
                    "--sha256",
                    hashlib.sha256(package.read_bytes()).hexdigest(),
                    cwd=target,
                )
                assert (target / "Access.json").read_bytes() == cfg
                proc.wait(timeout=10)
            sp.run(
                [*ns, "python3", __file__, "client", cert],
                input=json.dumps(
                    dict(
                        enabled=mode in ("private", "restart"), token=token, local=local
                    )
                ),
                text=True,
                check=True,
            )
        finally:
            if mode == "restart" and proc.poll() is not None:
                run("./stop-local.sh", cwd=target)
                time.sleep(0.5)
            else:
                proc.terminate()
                proc.wait(timeout=10)
    print(
        "OK isolated private HTTPS, two network namespaces, private CA, per-client web/MCP, host, origin, tokens, restart, revert"
    )


if __name__ == "__main__":
    if len(sys.argv) > 1:
        client(sys.argv[2])
    else:
        assert os.listdir("/sys/class/net") == ["lo"] or socket.if_nameindex() == [
            (1, "lo")
        ]
        with tempfile.TemporaryDirectory() as tmp:
            peer = sp.Popen(["unshare", "-n", "sleep", "150"])
            try:
                time.sleep(0.2)
                assert peer.poll() is None
                exercise(Path(tmp), peer)
            finally:
                peer.terminate()
                peer.wait()
