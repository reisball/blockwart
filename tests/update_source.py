"""Verify the exact prior package to current local package transition with a disposable Proxmox fixture."""

import sys, tempfile, uuid, os

assert __debug__
os.umask(0o077)
from pathlib import Path
from native import post, wait, run
from update import boot, checksum, zip_path
import pve_fixture as pve

old = Path(sys.argv[1]).resolve()
prior = {
    "cf1fb911a199a1a72c2df80ef7de192bbcb9d87729cf1cb3272e679a48b0f80f": "0.3.3",
    "d253b77360cbf0c7d7a7ff1ce0d904afbd64e299de7e70fd3c42302b815e81c3": "0.3.1",
    "17cf6be42b452b1a55a2ee326acb098f9cece7588fac7f55da1fbe656b88cfdc": "0.3.2",
}[checksum(old)]
with tempfile.TemporaryDirectory(prefix="bw-pve-update-") as directory:
    root = Path(directory)
    app, port, proc = boot(root, old, None)
    fixture = pve.start(root)
    auth = ""

    def api(op, body=None):
        return post("127.0.0.1:" + str(port), port, "/api/" + op, body or {}, auth)

    def source(mode, **data):
        item = api("source", {"mode": "list"})["sources"][0]
        return api("source", dict(mode=mode, id=item["id"], rev=item["rev"], **data))

    def sync():
        plan = source("preview")
        return source("apply", plan=plan["plan"])

    try:
        assert wait(port)["setup"]
        login = dict(name="UpdateFixture", password=uuid.uuid4().hex)
        auth = api(
            "login", dict(**login, setup=(app / "runtime/setup.key").read_text())
        )["session"]
        phrase = uuid.uuid4().hex
        h = api(
            "save_object",
            dict(key=uuid.uuid4().hex, data=dict(kind="host", name="Local fixture")),
        )["id"]
        api("safe", dict(mode="initialize", passphrase=phrase))
        entry = api(
            "safe", dict(mode="write", id=h, rev=0, label="Provider", value=pve.secret)
        )["entry"]
        settings = dict(
            provider="proxmox",
            name="Fixture",
            target=h,
            confirmed=True,
            base="https://127.0.0.1:" + str(fixture.server_port),
            ca=(root / "ca.pem").read_text(),
        )
        src = api("source", dict(settings, mode="register", entry=entry))
        source(
            "configure",
            **settings,
            options=dict(network=True, features=True, devices=True),
        )
        sync()
        rows = api("snapshot")["items"]
        guest = next(
            i for i, row in rows.items() if row["data"]["name"] == pve.rows[1]["name"]
        )
        old_guest = rows[guest]
        assert old_guest["sync"]["external_id"] == "lxc/101"
        if prior == "0.3.2":
            assert old_guest["data"]["fields"]["cpu"] == "2 vCPU"
        else:
            assert "cpu" not in old_guest["data"]["fields"]
        api(
            "save_object",
            dict(
                id=guest,
                key=uuid.uuid4().hex,
                rev=old_guest["rev"],
                fields=dict(summary="keep me", version="7.5.3"),
            ),
        )
        old_events = api("history", dict(id=guest))
        print(
            "OK prior package read Proxmox TLS fixture, imported old fields, saved summary + version",
            flush=True,
        )
        result = run(
            "python3",
            "-I",
            app / "updates.py",
            "update",
            "--target",
            app,
            "--package",
            zip_path,
            "--sha256",
            checksum(zip_path),
            cwd=app,
        )
        assert "Updated and verified" in result
        proc.wait(10)
        auth = api("login", login)["session"]
        api("safe", dict(mode="unlock", passphrase=phrase))
        item = api("source", dict(mode="list"))["sources"][0]
        assert item["id"] == src["id"] and item["options"]["network"]
        upgraded = api("inspect", dict(id=guest))
        assert (
            next(
                r["value"]
                for r in upgraded["data"]["compute"]["resources"]
                if r["metric"] == "cpu"
            )
            == 2
        )
        assert "resources.cpu" in upgraded["sync"]["locked"]
        before = api("snapshot")["items"]
        ids = [
            i
            for i, r in before.items()
            if r["data"]["parent"] == guest and r["data"]["kind"] == "interface"
        ]
        assert len(ids) == 2
        sync()
        assert set(api("snapshot")["items"]) == set(before)
        now = api("inspect", dict(id=guest))
        fields = now["data"]["fields"]
        assert fields.get("version") == "7.5.3" and fields["summary"] == "keep me"
        assert not any(k.startswith("pve_") for k in fields)
        assert fields["address"] == "192.0.2.31" and fields["nesting"] == "true"
        assert fields["os"] == "debian" and "os_version" not in fields
        assert all(k not in fields for k in ("cpu", "memory", "disk"))
        assert now["rev"] == upgraded["rev"]
        sync()
        assert api("inspect", dict(id=guest))["rev"] == now["rev"]
        assert (
            "9.1.1" not in str(now["sync"]) and now["sync"]["external_id"] == "lxc/101"
        )
        events = api("history", dict(id=guest))
        assert all(e in events for e in old_events)
        print(
            f"OK installed {prior} with imported LXC to current package, same identity, manual version + summary, old history, credential binding, new NIC, nesting and no duplicate fields",
            flush=True,
        )
    finally:
        fixture.shutdown()
        fixture.server_close()
        if (app / "runtime/server.pid").exists():
            run("./stop-local.sh", cwd=app)
        if proc.poll() is None:
            proc.wait(10)
