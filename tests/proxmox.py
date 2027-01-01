"""Local HTTPS fixture. Never points to a hypervisor. WSL, OpenSSL and synthetic account required."""

import http.server, ssl, subprocess, tempfile, uuid, threading, time, json
from pathlib import Path
from flow import call, password, folder

assert __debug__


def key():
    return uuid.uuid4().hex


owner = call("login", {"name": "Admin", "password": password})["session"]


def api(op, payload={}, status=200):
    return call(op, payload, owner, status)


def src(mode, status=200, **data):
    return api("source", {"mode": mode, **data}, status)


def row():
    return next(x for x in src("list")["sources"] if x["id"] == source)


def action(mode, status=200, **data):
    return src(mode, status, id=source, rev=row()["rev"], **data)


def preview():
    return action("preview")


def apply(plan, status=200):
    return action("apply", status, plan=plan["plan"])


def trigger():
    old = row()["rev"]
    action("schedule", seconds=300, confirmed=True)
    for _ in range(80):
        r = row()
        if r["rev"] > old + 1:
            return r
        time.sleep(0.15)
    raise AssertionError("scheduler")


def cert(*args):
    subprocess.run(
        ["openssl", *args],
        cwd=path,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


salt = key()[:6]
secret = "fixture@pve!blockwart=" + key()
auth = "PVEAPIToken=" + secret
rows = [
    {
        "type": "node",
        "node": "cluster-a",
        "status": "online",
        "maxcpu": 16,
        "maxmem": 62 * 2**30,
        "maxdisk": 60 * 2**30,
    },
    {
        "type": "lxc",
        "node": "cluster-a",
        "vmid": 101,
        "name": "Fixture-LXC-" + salt,
        "status": "running",
        "maxcpu": 2,
        "maxmem": 1024**3,
        "maxdisk": 8 * 1024**3,
    },
    {
        "type": "qemu",
        "node": "cluster-a",
        "vmid": 105,
        "name": "Fixture-VM-" + salt,
        "status": "stopped",
        "maxcpu": 2,
        "maxmem": 4 * 2**30,
    },
    {"type": "storage", "node": "cluster-a"},
    {"type": "qemu", "node": "cluster-a", "vmid": 444, "template": 1},
]
hits = []


class Fixture(http.server.BaseHTTPRequestHandler):
    error = False

    def log_message(self, *a):
        pass

    def do_GET(self):
        hits.append((self.path, self.headers.get("Authorization") == auth))
        if not hits[-1][1] or Fixture.error:
            self.send_response(403)
            self.end_headers()
            return
        payload = {
            "/api2/json/version": {"version": "9.1.1"},
            "/api2/json/cluster/resources": rows,
        }[self.path]
        data = json.dumps({"data": payload}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


with tempfile.TemporaryDirectory() as path:
    cert(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-x509",
        "-keyout",
        "ca.key",
        "-out",
        "ca.pem",
        "-days",
        "1",
        "-subj",
        "/CN=Local Fixture Authority",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
    )
    cert(
        "req",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        "server.key",
        "-out",
        "server.csr",
        "-subj",
        "/CN=localhost",
    )
    (Path(path) / "ext").write_text(
        "subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n"
    )
    cert(
        "x509",
        "-req",
        "-in",
        "server.csr",
        "-CA",
        "ca.pem",
        "-CAkey",
        "ca.key",
        "-CAcreateserial",
        "-out",
        "server.pem",
        "-days",
        "1",
        "-extfile",
        "ext",
    )
    ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_ctx.load_cert_chain(Path(path) / "server.pem", Path(path) / "server.key")
    fixture = http.server.HTTPServer(("127.0.0.1", 0), Fixture)
    fixture.socket = ssl_ctx.wrap_socket(fixture.socket, server_side=True)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    try:
        myself = next(u for u in api("accounts") if u["name"] == "Admin")
        if myself["personal"] != "write":
            api("account", dict(myself, personal="write"))
        if api("safe", {"mode": "list"})["locked"]:
            api("safe", {"mode": "unlock", "passphrase": "only-for-isolated-fixtures"})
        host = api(
            "save_object",
            {
                "data": {
                    "kind": "host",
                    "name": "Fixture-Host-" + salt,
                    "compute": {
                        "type": "physical_host",
                        "resources": [
                            dict(
                                metric="memory", value=64, scope="installed", unit="GiB"
                            )
                        ],
                    },
                },
                "key": key(),
            },
        )["id"]
        entry = api(
            "safe",
            {
                "mode": "write",
                "id": host,
                "rev": 0,
                "label": "PVE-" + salt,
                "value": secret,
            },
        )["entry"]
        url = "https://127.0.0.1:" + str(fixture.server_port)
        params = {
            "provider": "proxmox",
            "name": "Fixture-" + salt,
            "target": host,
            "entry": entry,
            "ca": (Path(path) / "ca.pem").read_text(),
            "base": url,
            "confirmed": True,
        }
        src("register", 400, **dict(params, base=url.replace("https:", "http:")))
        src("register", 400, **dict(params, base=url + "/unsafe"))
        source = src("register", **params)["id"]
        assert hits == []
        assert preview()["version"] == "9.1.1" and row()["count"] == 0
        draft = preview()
        assert len(draft["rows"]) == 3
        rows[1]["status"] = "stopped"
        apply(draft, 409)
        assert not row()["count"]
        batch = apply(preview())
        assert batch["count"] == 3 and batch["success"]
        lxc = api("find", {"q": "Fixture-LXC-" + salt, "compact": True})["rows"][0]
        assert lxc["facts"]["pve_status"] == "stopped"
        assert lxc["facts"]["pve_ram"] == "1.00 GiB"
        assert lxc["sync"]["api_version"] == "9.1.1"
        assert [x[1] for x in lxc["placement"]] == [
            "Proxmox · cluster-a",
            "Fixture-Host-" + salt,
        ]
        assert all(r["action"] == "same" for r in preview()["rows"])
        i = lxc["id"]

        def guest():
            return api("inspect", {"id": i})

        obj = guest()
        api(
            "save_object",
            {"key": key(), "id": i, "fields": {"pve_cpu": "9"}, "rev": obj["rev"]},
            400,
        )
        api(
            "save_object",
            {
                "key": key(),
                "id": i,
                "fields": {"summary": "Manual note"},
                "rev": obj["rev"],
            },
        )
        rows[1].update(status="running", maxcpu=3, maxmem=3 * 1024**3)
        lost = rows.pop(2)
        rows.append(dict(lost, vmid=222, name="NewVM-" + salt))
        changes = trigger()
        assert (
            changes["pending"] == 1 and changes["count"] == 3 and not changes["error"]
        )
        edited = guest()
        assert edited["data"]["fields"]["summary"] == "Manual note"
        assert (
            edited["data"]["fields"]["pve_ram"] == "3.00 GiB"
            and edited["data"]["fields"]["pve_cpu"] == "3"
        )
        assert edited["data"]["fields"]["pve_status"] == "running"
        assert (
            api("history", {"id": i, "field": "pve_cpu"})[0]["access"]["kind"]
            == "source"
        )
        assert api("find", {"q": "NewVM-" + salt})["count"] == 0
        missing = api("find", {"q": "Fixture-VM-" + salt, "compact": True})["rows"][0]
        assert missing["facts"]["pve_missing"]
        rows.append(lost)
        assert {x["action"] for x in preview()["rows"]} == {"new", "returned", "same"}
        apply(preview())
        assert guest()["compute"]["type"] == "system_container"
        facts = api("inspect", {"id": host})["compute"]["resources"]
        assert {(f["scope"], f["value"]) for f in facts} == {
            ("capacity", 62 * 2**30),
            ("capacity", 16),
            ("installed", 64),
            ("root_filesystem", 60 * 2**30),
        }
        before = guest()["compute"]
        Fixture.error = True
        assert trigger()["error"] == "source_http" and guest()["rev"] == edited["rev"]
        after = guest()["compute"]
        assert (
            before["observed_at"] == after["observed_at"]
            and after["freshness"] == "stale"
            and after["state"] == "running"
        )
        Fixture.error = False
        assert action("schedule", seconds=0)["seconds"] == 0
        assert all(ok for _, ok in hits)
        assert secret not in str(api("history", {"audit": True})) + str(
            api("export")
        ) + str(api("snapshot")) + str(src("list"))
        api(
            "safe",
            {"mode": "delete", "id": host, "entry": entry, "rev": 1, "confirmed": True},
            400,
        )
        from upgrade import check

        check(api, source, i, secret)

        def admin_agent():
            return api(
                "account",
                dict(
                    name="Operator-" + key()[:6],
                    role="admin",
                    kind="agent",
                    personal="write",
                    active=True,
                    token=dict(
                        label="Maintainer",
                        mode="full",
                        safe=True,
                        days=1,
                        confirmed=True,
                    ),
                ),
            )

        b = admin_agent()
        operator = b["token"]["value"]
        limited = api(
            "token", dict(id=b["id"], label="Restricted", mode="read", days=1)
        )["value"]
        reader = api(
            "account",
            dict(
                name="Viewer-" + salt,
                role="reader",
                kind="agent",
                active=True,
                token=dict(label="Read", mode="read", days=1),
            ),
        )["token"]["value"]
        for t in (limited, reader):
            call("source", {"mode": "list"}, t, 403)
            call(
                "source",
                {
                    "mode": "disconnect",
                    "id": source,
                    "rev": row()["rev"],
                    "confirmed": True,
                },
                t,
                403,
            )
            assert "blockwart.source" not in str(
                call("mcp", {"id": 1, "method": "tools/list"}, t)
            )

        def mcp(mode, **args):
            payload = dict(mode=mode, id=source, rev=row()["rev"], **args)
            r = call(
                "mcp",
                dict(
                    id=1,
                    method="tools/call",
                    params={"name": "blockwart.source", "arguments": payload},
                ),
                operator,
            )["result"]
            assert not r.get("isError"), r["content"][0]["text"][:24]
            return json.loads(r["content"][0]["text"])

        shared = mcp("list")["sources"][0]
        assert (
            shared["base"] == url
            and shared["ca"].strip() == params["ca"].strip()
            and not shared["own"]
        )
        assert (
            entry not in str(shared)
            and secret not in str(shared)
            and entry not in str(call("safe", {"mode": "list"}, operator))
        )
        draft = mcp("preview")
        changed = dict(params, name="Renamed-" + salt)
        del changed["entry"]
        old = row()["rev"]
        mcp("configure", **changed)
        assert row()["name"] == changed["name"]
        src("configure", 409, id=source, rev=old, **changed)
        apply(draft, 409)
        for modify in [
            dict(
                base=(
                    url + "1"
                    if fixture.server_port < 6500
                    else "https://127.0.0.1:39749"
                )
            ),
            dict(ca=""),
        ]:
            call(
                "source",
                dict(changed, mode="configure", id=source, rev=row()["rev"], **modify),
                operator,
                400,
            )
        call(
            "source",
            dict(
                changed,
                mode="configure",
                id=source,
                rev=row()["rev"],
                rebind=True,
                entry=entry,
            ),
            operator,
            403,
        )
        unchanged = guest()["rev"]
        for _ in range(2):
            plan = mcp("preview")
            assert all(r["action"] == "same" for r in plan["rows"])
            assert mcp("apply", plan=plan["plan"])["id"] == source
        assert guest()["rev"] == unchanged
        assert mcp("schedule", seconds=300, confirmed=True)["seconds"] == 300
        assert mcp("schedule", seconds=0)["seconds"] == 0
        assert any(
            e["action"] == "source.import" and e["actor_id"] == b["id"]
            for e in api("history", {"audit": True})
        )
        site = api(
            "save_object", dict(key=key(), data=dict(kind="site", name="Site-" + salt))
        )["id"]

        def own_entry(actor):
            return call(
                "safe",
                dict(
                    mode="write",
                    id=site,
                    rev=0,
                    label="Replacement-" + key()[:5],
                    value=secret,
                ),
                actor,
            )["entry"]

        c = admin_agent()
        other = c["token"]["value"]
        cluster = dict(
            changed, target=site, node_hosts={"cluster-a": host}, rebind=True
        )
        binding = own_entry(other)
        call(
            "source",
            dict(cluster, mode="configure", id=source, rev=row()["rev"], entry=binding),
            other,
        )
        api(
            "account",
            dict(next(u for u in api("accounts") if u["id"] == c["id"]), active=False),
        )
        action("preview", 403)
        assert mcp("configure", **cluster, entry=own_entry(operator))["review"]
        rows.append(dict(rows[0], node="cluster-b"))
        rows[1]["node"] = "cluster-b"
        draft = mcp("preview")
        mcp("apply", plan=draft["plan"])
        assert (
            guest()["data"]["parent"] == host
            and guest()["data"]["fields"]["summary"] == "Manual note"
        )
        assert len(guest()["compute"]["up"]["rows"]) == 1
        target_b = guest()["compute"]["direct"][0]
        assert api("inspect", {"id": target_b})["compute"]["placement"] == "unknown"
        rows[1]["name"] = "Renamed guest"
        rows[1]["node"] = "cluster-a"
        mcp("apply", plan=mcp("preview")["plan"])
        assert (
            guest()["data"]["fields"]["pve_name"] == "Renamed guest"
            and guest()["compute"]["up"]["rows"][-1]["id"] == host
        )
        assert {p for p, ok in hits if ok} == {
            "/api2/json/version",
            "/api2/json/cluster/resources",
        }
        assert secret not in str(api("history", {"audit": True})) + str(draft)
        assert mcp("disconnect", confirmed=True)["ok"]
        assert guest()["compute"]["freshness"] == "disconnected"
        assert src("register", 400, **params)["error"] == "source_reuse"
        # Re-registering the same endpoint cannot silently adopt the old numeric IDs.
        fresh = call(
            "source",
            dict(
                cluster,
                mode="register",
                entry=own_entry(operator),
                confirm_new_source=True,
            ),
            operator,
        )
        assert fresh["id"] != source and not fresh["count"]
        new = src("preview", id=fresh["id"], rev=fresh["rev"])
        assert all(r["action"] == "new" for r in new["rows"])
        fresh = src("apply", id=fresh["id"], rev=fresh["rev"], plan=new["plan"])
        assert all(
            r["id"] != i
            for r in src("preview", id=fresh["id"], rev=fresh["rev"])["rows"]
        )
        src("disconnect", id=fresh["id"], rev=fresh["rev"], confirmed=True)
        print(
            "OK shared admin MCP, disabled binding replacement, scoped tokens, stale config, stable IDs on node move and rename, redaction, real time and freshness"
        )
        assert guest()["data"]["fields"]["summary"] == "Manual note"
        api(
            "safe",
            {"mode": "delete", "id": host, "entry": entry, "rev": 1, "confirmed": True},
        )
        print(
            "OK local TLS fixture, verified custom CA, PVE header, version, VM and LXC, preview conflicts, scheduled updates, missing and returning IDs, new guest review, errors and redaction"
        )
    finally:
        fixture.shutdown()
