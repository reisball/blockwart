"""Exercise only isolated loopback fixtures, never configured endpoints."""

import http.server, json, os, subprocess, threading, time, urllib.error, urllib.request, uuid
from pathlib import Path

assert __debug__


class Stub(http.server.BaseHTTPRequestHandler):
    hits = []
    value = None
    revision = 0
    deleted = False

    def log_message(self, *a):
        pass

    def emit(self, data, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        Stub.hits.append(self.path)
        if self.path == "/release":
            return self.emit({"tag_name": "v3"})
        if self.path == "/gatus":
            return self.emit({"results": [{"success": False}]})
        if self.path == "/http":
            return self.emit({})
        if self.headers.get("X-Vault-Token") != "fixture" or Stub.deleted:
            return self.emit({}, 403)
        self.emit(
            {
                "data": {
                    "data": {"value": Stub.value},
                    "metadata": {"version": Stub.revision},
                }
            }
        )

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers.get("X-Vault-Token") != "fixture":
            return self.emit({}, 403)
        if "/delete/" in self.path:
            Stub.deleted = True
        elif "/undelete/" in self.path:
            Stub.deleted = False
        else:
            if body["options"]["cas"] != Stub.revision:
                return self.emit({}, 400)
            Stub.value = body["data"]["value"]
            Stub.revision += 1
        self.emit({})


stub = http.server.HTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=stub.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{stub.server_port}"
folder = Path("test-runtime") / ("job-" + uuid.uuid4().hex)
env = dict(
    os.environ,
    BW_PORT="39744",
    BW_DIR=str(folder),
    BW_ALLOWED_HOSTS="127.0.0.1",
    BAO_ADDR=url,
    BAO_TOKEN="fixture",
)
proc = subprocess.Popen(["./bin/blockwart-mcp"], env=env)
token = ""


def post(op, payload={}, status=200):
    req = urllib.request.Request(
        "http://127.0.0.1:39744/api/" + op,
        data=json.dumps(payload).encode(),
        headers={
            "Content-type": "application/json",
            "Authorization": "Bearer " + token,
        },
    )
    try:
        resp = urllib.request.urlopen(req, timeout=10)
    except urllib.error.HTTPError as e:
        resp = e
    assert resp.status == status, (op, resp.status)
    return json.load(resp)


try:
    for _ in range(60):
        if proc.poll() is not None:
            raise AssertionError()
        try:
            if post("status")["setup"]:
                break
        except OSError:
            time.sleep(0.25)
    token = post(
        "login",
        {
            "setup": (folder / "setup.key").read_text(),
            "name": "test",
            "password": "random-fixture-only",
        },
    )["session"]
    data = {
        "id": "job",
        "name": "job",
        "kind": "service",
        "fields": {
            "monitor": url + "/http",
            "release_url": url + "/release",
            "version": "2",
        },
    }
    payload = {"file": {"format": "blockwart/1", "items": [data]}}
    plan = post("import", payload)["plan"]
    post("import", dict(payload, plan=plan, apply=True))
    time.sleep(2.5)
    assert (
        not Stub.hits
        and post("inspect", {"id": "job"})["checks"]["monitor"]["seconds"] == 0
    )
    schedule = {
        "id": "job",
        "field": "monitor",
        "rev": 1,
        "seconds": 60,
        "previous": 0,
        "url": url + "/http",
    }
    post("schedule", schedule, 400)
    schedule["confirmed"] = True
    post("schedule", dict(schedule, url=url + "/wrong"), 400)
    post("schedule", dict(schedule, seconds=59), 400)
    post("schedule", schedule)
    post("schedule", schedule, 409)
    release = dict(schedule, field="release_url", url=url + "/release", seconds=3600)
    post("schedule", release)
    for _ in range(50):
        row = post("inspect", {"id": "job"})
        if row["operations"]["latest_tag"]:
            break
        time.sleep(0.2)
    assert row["observations"]["monitor"]["state"] == "ok"
    assert (
        row["operations"]["installed"] == "2"
        and row["operations"]["comparison"] == "different"
    )
    assert sorted(Stub.hits) == ["/http", "/release"]
    assert row["checks"]["monitor"]["next"] > time.time() + 30
    post(
        "save_object",
        {"key": "update-version", "rev": 1, "id": "job", "fields": {"version": "3"}},
    )
    row = post("inspect", {"id": "job"})
    assert (
        row["operations"]["comparison"] == "equal"
        and row["checks"]["monitor"]["seconds"] == 60
    )
    preview = post(
        "save_object",
        dict(
            key="review-url",
            id="job",
            rev=2,
            preview=True,
            fields={"monitor": url + "/unapproved"},
        ),
    )["preview"]
    assert preview["effects"] == [
        {"reset_schedule": "monitor"},
        {"clear_observation": "monitor"},
    ]
    assert post("inspect", {"id": "job"}) == row
    post("schedule", dict(release, rev=2, seconds=0, previous=3600))
    post(
        "save_object",
        {
            "key": "update-url",
            "rev": 2,
            "id": "job",
            "fields": {"monitor": url + "/unapproved"},
        },
    )
    row = post("inspect", {"id": "job"})
    assert (
        row["checks"]["monitor"]["seconds"]
        == row["checks"]["release_url"]["seconds"]
        == 0
    )
    assert "monitor" not in row["observations"]
    assert not any(
        json.loads((folder / post("backup")["file"]).read_text())["schedules"].values()
    )
    print(
        "OK inert import, exact target approval, first automatic HTTP and release checks, comparison, conflict, disable and approval reset"
    )
    services = [("gatus", "failed"), ("http", "ok")]
    for svc, expected in services:
        post(
            "save_object",
            {
                "data": {
                    "id": svc,
                    "name": svc,
                    "kind": "service",
                    "fields": {
                        "monitor": url + "/" + svc,
                        "provider": svc,
                        "release_url": url + "/release",
                    },
                },
                "key": svc,
            },
        )
        assert post("probe", {"id": svc, "field": "monitor"})["state"] == expected
        assert post("probe", {"id": svc, "field": "release_url"})["version"] == "v3"
    post(
        "save_object",
        {"data": {"id": "safe", "name": "stub", "kind": "credential"}, "key": "ref"},
    )
    marker = uuid.uuid4().hex
    post("vault", {"id": "safe", "mode": "write", "version": 0, "value": marker})
    post("vault", {"id": "safe", "mode": "write", "version": 0, "value": marker}, 400)
    assert post("vault", {"id": "safe", "mode": "read"})["value"] == marker
    post("vault", {"id": "safe", "mode": "delete", "version": 1})
    post("vault", {"id": "safe", "mode": "read"}, 400)
    post("vault", {"id": "safe", "mode": "restore", "version": 1})
    assert post("vault", {"id": "safe", "mode": "read"})["value"] == marker
    assert marker not in str(post("history", {"audit": True})) + str(post("snapshot"))
    print(
        "OK local HTTP, Gatus, releases and KV-v2 fixture (read/write/CAS/delete/restore, audit redaction)"
    )
finally:
    proc.terminate()
    proc.wait(20)
    stub.shutdown()
