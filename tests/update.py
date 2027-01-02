"""Real package lifecycle. Supply --previous for a trusted prior ZIP."""

import argparse, fcntl, hashlib, json, os, socket, subprocess as sp, sys, tempfile, time, uuid, zipfile
from pathlib import Path
from native import run, wait, post

assert __debug__
os.umask(0o077)
zip_path = Path("Blockwart-lokal.zip").resolve()
base = Path.cwd()
version = (base / "VERSION").read_text().strip()


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def boot(root, previous, unit):
    with zipfile.ZipFile(previous or zip_path) as package:
        package.extractall(root)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = root / "test app"
    run(
        "python3",
        "install.py",
        str(app),
        "--local-only",
        "--port",
        str(port),
        cwd=root / "Blockwart",
    )
    if not previous:
        # Simulate the layout in CI using today's real server. Cross-version
        # validation additionally runs with the prior package outside CI.
        for f in ["VERSION", "updates.py", "blockwart"]:
            (app / f).unlink()
    if (app / "VERSION").exists():
        assert previous and (app / "VERSION").read_text().strip() != version
    (app / "custom.txt").write_text("keep")
    if unit:
        unit_path = root / unit
        unit_path.write_text(
            f'[Service]\nWorkingDirectory={app}\nUMask=0077\nEnvironment="BW_DIR={app}/runtime"\nExecStart="{app}/bin/blockwart-mcp"\n'
        )
        run("systemctl", "--user", "link", "--runtime", str(unit_path))
        run("systemctl", "--user", "start", unit)
        proc = None
    else:
        proc = sp.Popen(["./run-local.sh"], cwd=app)
    return app, port, proc


def test(root, args):
    unit = "blockwart-test-" + uuid.uuid4().hex + ".service" if args.systemd else None
    # The standalone fixture may itself be run by a systemd CI runner.
    # Only a unit that starts the test server should set its invocation ID.
    os.environ.pop("INVOCATION_ID", None)
    app, port, proc = boot(root, args.previous, unit)
    runtime = app / "runtime"
    host = "127.0.0.1:" + str(port)
    admin = ""
    login = dict(name="UpdateFixture", password=uuid.uuid4().hex)
    secret = "PVEAPIToken=test@pve!probe=" + uuid.uuid4().hex
    phrase = uuid.uuid4().hex

    def api(op, body={}, status=200):
        return post(host, port, "/api/" + op, body, admin, status=status)

    def update(*opts, package=zip_path, ok=True, raw=False, standalone=False):
        cmd = (
            ["python3", "-I", base / "deploy/updates.py", "update", "--target", app]
            if raw
            else ["./blockwart", "update"]
        )
        if unit and not standalone:
            cmd.extend(["--user-unit", unit])
        if package:
            cmd.extend(["--package", package, "--sha256", checksum(package)])
        result = sp.run(
            [*cmd, *opts], cwd=app, text=True, capture_output=True, timeout=75
        )
        output = result.stdout + result.stderr
        assert (result.returncode == 0) == ok, output
        assert not any(value in output for value in [phrase, secret, agent])
        return output

    try:
        assert wait(port)["setup"]
        admin = api("login", dict(**login, setup=(runtime / "setup.key").read_text()))[
            "session"
        ]

        def add(kind, name, **extra):
            return api(
                "save_object",
                dict(key=uuid.uuid4().hex, data=dict(kind=kind, name=name, **extra)),
            )["id"]

        target = add("host", "Source")
        url = "http://" + host + "/"
        service = add("service", "Internal", fields={"monitor": url})
        api(
            "schedule",
            dict(
                id=service,
                field="monitor",
                rev=1,
                seconds=3600,
                confirmed=True,
                previous=0,
                url=url,
            ),
        )
        api("safe", dict(mode="initialize", passphrase=phrase))
        entry = api(
            "safe", dict(mode="write", id=target, rev=0, label="Provider", value=secret)
        )["entry"]
        src = api(
            "source",
            dict(
                mode="register",
                provider="proxmox",
                name="Fixture",
                target=target,
                entry=entry,
                confirmed=True,
                base="https://127.0.0.1:9901",
            ),
        )["id"]
        agent = api(
            "account",
            dict(
                name="Client",
                role="scoped",
                kind="agent",
                grants=[dict(target=service, tree=False, level="read")],
                token=dict(mode="read", label="Existing", permanent=True),
            ),
        )["token"]["value"]
        prior = api("history", dict(id=service))
        before = (runtime / "server.pid").read_text()
        assert "SHA-256" in update("--sha256", "0" * 64, raw=True, ok=False)
        with (app / ".update.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert "already in use" in update(raw=True, ok=False)
        assert "Verified package" in update("--check", raw=True)
        assert before == (runtime / "server.pid").read_text()
        if unit:
            assert "corresponding systemd unit" in update(
                raw=True, standalone=True, ok=False
            )
            assert before == (runtime / "server.pid").read_text()
        assert "Updated and verified" in update(raw=True)
        if proc:
            proc.wait(10)
        time.sleep(0.25)
        assert (app / "VERSION").read_text().strip() == version and (
            app / "custom.txt"
        ).read_text() == "keep"
        assert api("build")["version"] == version
        assert "newer" in update(ok=False)
        assert len(list((app / ".updates").glob("*/catalog"))) == 1

        def verify():
            nonlocal admin
            api("snapshot", status=401)
            admin = api("login", login)["session"]
            assert api("safe", dict(mode="list"))["locked"]
            api("safe", dict(mode="unlock", passphrase=phrase))
            assert (
                api("safe", dict(mode="read", id=target, entry=entry))["value"]
                == secret
            )
            assert src in str(api("source", dict(mode="list")))
            assert (
                api("inspect", dict(id=service))["checks"]["monitor"]["seconds"] == 3600
            )
            assert all(e in api("history", dict(id=service)) for e in prior)
            assert int((app / "Port.txt").read_text()) == port
            body = dict(
                id=1,
                jsonrpc="2.0",
                method="tools/call",
                params={"name": "blockwart.inspect", "arguments": {"id": service}},
            )
            answer = post(host, port, "/mcp", body, agent)["result"]
            assert (
                json.loads(answer["content"][0]["text"])["data"]["name"] == "Internal"
            )
            post(host, port, "/api/inspect", dict(id=target), agent, status=404)
            post(host, port, "/api/updates", {}, agent, status=403)

        verify()
        print(
            "OK",
            "previous binary" if args.previous else "legacy layout",
            "check, checksum, lock, login, existing MCP grants, history, safe, provider and schedule",
            flush=True,
        )
        # Rehearse a host interruption after backup but before commit.
        sys.path.insert(0, str(base / "deploy"))
        import updates

        tx = updates.Update(
            argparse.Namespace(target=app, user_unit=unit, systemd=False)
        )
        tx.instance.stop()
        with updates.lock(runtime / "writer.lock", wait=True):
            tx.snapshot(["dist/app.css"], version, "0.99.0")
            (app / "dist/app.css").write_text("/* interrupted */")
        tx.instance.start(version)
        assert api("build")["pending"]
        api("login", login, status=503)
        assert "Interrupted update" in update("--check", package=None, ok=False)
        assert "restored and verified" in update("--recover", package=None)
        if tx.instance.child:
            tx.instance.child.wait(10)
        assert (app / "dist/app.css").read_bytes() == (
            base / "dist/app.css"
        ).read_bytes()
        verify()
        print("OK interrupted transaction gated writes and recovered", flush=True)
        broken = root / "broken.zip"
        with zipfile.ZipFile(zip_path) as good, zipfile.ZipFile(
            broken, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
        ) as bad:
            for info in good.infolist():
                data = good.read(info)
                if info.filename == "Blockwart/VERSION":
                    data = b"0.99.0"
                if info.filename == "Blockwart/dist/app.css":
                    data = b"/* wrong build */"
                bad.writestr(info.filename, data)
        failed = update(package=broken, ok=False)
        assert "restored and verified" in failed, failed
        verify()
        assert checksum(app / "bin/blockwart-mcp") == checksum(
            base / "bin/blockwart-mcp"
        )
        assert (app / "dist/app.css").read_bytes() == (
            base / "dist/app.css"
        ).read_bytes()
        assert not (app / ".update-pending").exists()
        print(
            "OK failed build probe restored the program and catalog, same MCP token and encrypted entry",
            unit or "standalone",
        )
    finally:
        if unit:
            run("systemctl", "--user", "stop", unit)
            run("systemctl", "--user", "disable", "--runtime", unit)
        elif (runtime / "server.pid").exists():
            run("./stop-local.sh", cwd=app)
        if proc and proc.poll() is None:
            proc.wait(10)
        for _ in range(50):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)):
                    break
            time.sleep(0.1)
        else:
            raise AssertionError("Still running")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--systemd", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="Blockwart update ") as root:
        test(Path(root), args)
