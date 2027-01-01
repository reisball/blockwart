import subprocess, os, json, time, uuid, urllib.request as req
from pathlib import Path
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
        admin = get("login", {"name": "Admin", "password": password})["session"]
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
        print(
            "OK restored items, edges, audit, login, tokens absent, start", restart + 1
        )
    finally:
        run.terminate()
        run.wait(20)
