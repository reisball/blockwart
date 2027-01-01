"""Import an exported test catalog into a second empty store, including the field definitions."""

from flow import call, password
import json, uuid, time, os, subprocess
from pathlib import Path

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]
item = {"id": uuid.uuid4().hex, "kind": "document", "name": "Version 1"}
call("save_object", {"key": uuid.uuid4().hex, "data": item}, admin)
call(
    "save_object",
    {"key": uuid.uuid4().hex, "rev": 1, "data": dict(item, name="Version 2")},
    admin,
)
old = call("export", token=admin)
assert old["definitions"] and old["versions"]
folder = Path("test-runtime") / ("copy-" + uuid.uuid4().hex)
proc = subprocess.Popen(
    ["./bin/blockwart-mcp"], env=dict(os.environ, BW_PORT="39745", BW_DIR=str(folder))
)
import flow

flow.base = "http://127.0.0.1:39745/api/"
try:
    for _ in range(80):
        if proc.poll() is not None:
            raise AssertionError()
        try:
            if call("status")["setup"]:
                break
        except OSError:
            time.sleep(0.2)
    token = call(
        "login",
        {
            "name": "Tester",
            "password": password,
            "setup": (folder / "setup.key").read_text(),
        },
    )["session"]
    preview = call("import", {"file": old}, token)
    assert len(preview["new"]) == len(old["items"])
    call("import", {"file": old, "plan": preview["plan"], "apply": True}, token)
    new = call("export", token=token)
    for k in ["items", "edges", "definitions", "reports"]:
        assert new[k] == old[k], k
    assert (
        call("inspect", {"id": item["id"], "rev": 1}, token)["data"]["name"]
        == "Version 1"
    )
    assert not call("import", {"file": old}, token)["new"]
    print(
        "OK JSON round trip incl. schema, all items, all edges, exact prior revision, replay"
    )
finally:
    proc.terminate()
    proc.wait(20)
