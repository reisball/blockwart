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
        "maxcpu": 8,
        "maxmem": 16 * 2**30,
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
        "maxcpu": 4,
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
            {"data": {"kind": "host", "name": "Fixture-Host-" + salt}, "key": key()},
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
        Fixture.error = True
        assert trigger()["error"] == "source_http" and guest()["rev"] == edited["rev"]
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
        action("disconnect", confirmed=True)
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
