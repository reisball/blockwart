import subprocess, os, json, time, uuid, urllib.request as req
from pathlib import Path
from urllib.error import HTTPError
from flow import password

assert __debug__
from flow import folder as dir

db = dir / ("empty-" + uuid.uuid4().hex)
source = dir / (dir / "restore-file").read_text()
exe = "./bin/blockwart-mcp"
env = dict(os.environ, BW_PORT="39743", BW_DIR=str(db))


def get(path, payload=None, token=""):
    data = json.dumps(payload or {}).encode()
    return json.load(
        req.urlopen(
            req.Request(
                "http://127.0.0.1:39743/api/" + path,
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + token,
                },
            ),
            timeout=10,
        )
    )


def remember(login):
    origin = "http://127.0.0.1:39743"
    headers = {"Content-Type": "application/json", "Origin": origin}
    body = json.dumps(dict(login, remember=True)).encode()
    with req.urlopen(
        req.Request(origin + "/api/login", body, headers), timeout=10
    ) as r:
        headers["Cookie"] = r.headers["Set-Cookie"].split(";")[0]
        headers["Authorization"] = "Browser " + json.load(r)["remembered"]

    def snapshot(expected):
        request = req.Request(origin + "/api/snapshot", b"{}", headers)
        try:
            with req.urlopen(request, timeout=10) as response:
                assert response.status == expected
        except HTTPError as error:
            assert error.code == expected

    snapshot(200)
    return snapshot


subprocess.run([exe, str(source)], env=env, check=True)
original = json.loads(source.read_text())
assert (
    subprocess.run([exe, str(source)], env=env, stderr=subprocess.PIPE).returncode != 0
)
for restart in range(2):
    run = subprocess.Popen([exe], env=env)
    try:
        for i in range(80):
            if run.poll() is not None:
                raise AssertionError("startup")
            try:
                assert not get("status")["setup"]
                break
            except OSError:
                time.sleep(0.25)
        login = {"name": "Admin", "password": password}
        if restart:
            previous(401)
        else:
            previous = remember(login)
        admin = get("login", login)["session"]
        snap = get("snapshot", token=admin)
        assert sorted(snap["items"]) == sorted(
            k for k, v in original["items"].items() if not v["deleted"]
        )
        for k, r in snap["items"].items():
            assert r["data"] == original["items"][k]["data"]
        assert {e["id"]: e for e in snap["edges"]} == original["edges"]
        assert all(not x["tokens"] for x in get("accounts", token=admin))
        events = get("history", {"audit": True}, admin)
        added = 2 * restart if original.get("safe", {}).get("records") else 0
        assert len(events) == len(original["events"]) + added
        if added:
            assert [e["action"] for e in events[:added]] == ["safe.read", "safe.unlock"]
        if original.get("safe", {}).get("records"):
            state = get("safe", {"mode": "list"}, admin)
            assert state["locked"] and state["entries"]
            get(
                "safe",
                {"mode": "unlock", "passphrase": "only-for-isolated-fixtures"},
                admin,
            )
            row = state["entries"][0]
            assert get(
                "safe", {"mode": "read", "entry": row["entry"], "id": row["id"]}, admin
            )["value"]
            print(
                "OK locked by default after restore/restart, explicit unlock and decryption"
            )
        if restart:
            # Mutate only this disposable restore after comparing its history.
            human = dict(
                name="Browser-test", kind="human", role="reader", password=password
            )
            user = get("account", human, admin)
            signed_in = remember(human)
            get("account", dict(human, **user, active=False, password=""), admin)
            signed_in(401)
            signed_in = remember(login)
            get(
                "password",
                dict(current=password, password="Replacement-test-123"),
                admin,
            )
            signed_in(401)
            print(
                "OK remembered login revoked by restart, deactivation and password change"
            )
        print(
            "OK restored items, edges, audit, login, tokens absent, start", restart + 1
        )
    finally:
        run.terminate()
        run.wait(20)
