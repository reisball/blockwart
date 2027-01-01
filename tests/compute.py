"""Provider-independent mixed fixture used by server, MCP and UI tests."""

from flow import call, password
import json, uuid
from pathlib import Path

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]


def api(op, http=200, **kw):
    return call(op, kw, admin, http)


def key():
    return uuid.uuid4().hex


def view(i):
    return api("inspect", id=i)["compute"]


def ids(**kw):
    return {r["id"] for r in api("find", **kw)["rows"]}


file = json.loads(Path("examples/compute.json").read_text())
plan = api("import", file=file)
api("import", file=file, plan=plan["plan"], apply=True)
hosts = {"metal-a", "metal-b", "metal-c"}
assert ids(parent="lab-group", compute_type="physical_host") == hosts
assert ids(execution_host="metal-a") == {"platform-a"}
assert ids(execution_host="metal-a", recursive=True) == {
    "platform-a",
    "guest-vm",
    "guest-lxc",
    "lab-db",
    "guest-oci",
    "lab-web",
}
assert ids(parent="lab-group", status="active", runtime_state="stopped") == {
    "guest-lxc",
    "lab-web",
}
assert ids(technology="oci", parent="lab-group") == {"guest-oci"}
assert view("lab-floating")["placement"] == "unknown"
assert view("lab-custom")["type"] == "unknown"
for svc, h in [("lab-backup", "metal-b"), ("lab-chat", "metal-c")]:
    assert view(svc)["direct"] == [h] and view(h)["down"]["direct_count"] == 1
assert [r["id"] for r in view("lab-web")["up"]["rows"]] == [
    "guest-oci",
    "guest-vm",
    "platform-a",
    "metal-a",
]
r = view("metal-a")["resources"]
assert {(f["subject"], f["value"], f["scope"]) for f in r} == {
    ("metal-a", 64, "installed"),
    ("platform-a", 62, "capacity"),
    ("platform-a", 16, "capacity"),
    ("platform-a", 60, "root_filesystem"),
    ("platform-a", 2048, "datastore"),
}
assert {f["scope"] for f in view("guest-vm")["resources"]} == {"allocation"}


def read_token(i):
    return api(
        "account",
        name="Limited-" + key()[:8],
        kind="agent",
        active=True,
        role="scoped",
        grants=[{"target": i, "tree": False, "level": "read"}],
        token={"mode": "read", "label": "Test", "days": 1},
    )["token"]["value"]


guest = read_token("guest-vm")
only = call("inspect", {"id": "guest-vm"}, guest)
assert not only["compute"]["direct"] and all(
    x not in str(only) for x in ["guest-oci", "metal-a", "platform-a", "lab-group"]
)
assert (
    len(
        call("inspect", {"id": "metal-a"}, read_token("metal-a"))["compute"][
            "resources"
        ]
    )
    == 1
)
assert (
    call("find", {"execution_host": "platform-a", "recursive": True}, guest)["count"]
    == 0
)
for offset, n in [(0, 1), (1, 0)]:
    query = dict(compute_type="vm", offset=offset, limit=1)
    result = call("find", query, guest)
    assert result["count"] == 1 and result["next"] == None and len(result["rows"]) == n
    out = call(
        "mcp",
        dict(
            id=1,
            method="tools/call",
            params={"name": "blockwart.find", "arguments": query},
        ),
        guest,
    )
    assert json.loads(out["result"]["content"][0]["text"]) == result


def link(i, frm, to, kind="runs_on"):
    return {"id": i, "from": frm, "kind": kind, "to": to}


def change(add, remove=[], status=200, bases=None):
    return api(
        "link",
        status,
        key=key(),
        add=add,
        remove=remove,
        bases=bases or api("snapshot")["bases"],
    )


change([link("bad-cycle", "platform-a", "guest-vm")], ["place-platform-a"], 400)
change([link("bad-extra", "guest-vm", "metal-c")], status=400)
change([link("bad-site", "lab-floating", "lab-group")], status=400)
change([link("bad-self", "guest-vm", "guest-vm")], status=400)
assert view("guest-vm")["direct"] == ["platform-a"]
call("link", dict(key=key(), add=[], remove=["place-guest-vm"], bases={}), guest, 403)
bad = dict(id="bad-class", kind="system", name="bad", compute={"type": "physical_host"})
api("save_object", 400, key=key(), data=bad)
api(
    "save_object",
    400,
    key=key(),
    data=dict(
        bad,
        compute={
            "type": "vm",
            "resources": [
                dict(metric="memory", scope="installed", unit="GiB", value=10)
            ],
        },
    ),
)
orig = api("inspect", id="guest-vm")
api(
    "save_object",
    key=key(),
    rev=orig["rev"],
    data=dict(orig["data"], name="Moved guest", fields={"role": "worker"}),
)
assert view("guest-vm")["type"] == "vm"
api(
    "save_object",
    key=key(),
    data={
        "kind": "system",
        "name": "Other platform",
        "id": "platform-b",
        "compute": {"type": "platform", "product": "Another hypervisor"},
    },
)
old = api("snapshot")["bases"]
change([link("new-placement", "guest-vm", "platform-b")], ["place-guest-vm"])
change([link("old-placement", "guest-vm", "platform-a")], ["new-placement"], 409, old)
assert "lab-web" not in ids(execution_host="metal-a", recursive=True)
assert "lab-web" in ids(execution_host="platform-b", recursive=True)
assert (
    api("inspect", id="guest-vm")["data"]["parent"] == "lab-group"
    and call("inspect", {"id": "guest-vm"}, guest)["level"] == only["level"]
)
change(
    [
        link("inverse", "platform-b", "guest-vm", "hosts"),
        link("replica", "lab-web", "metal-b"),
    ]
)
assert (
    view("platform-b")["down"]["direct_count"] == 1
    and view("lab-web")["placement"] == "multiple"
)
fan = {
    "format": "blockwart/1",
    "items": [dict(kind="service", name="Fan", id=f"fan-{j}") for j in range(66)],
    "edges": [link(f"fan-link-{j}", f"fan-{j}", "metal-b") for j in range(66)],
}
api("import", file=fan, plan=api("import", file=fan)["plan"], apply=True)
page = view("metal-b")["down"]
assert page["limited"] and len(page["rows"]) == 64 and page["direct_count"] == 68
print(
    "OK mixed compute, 3 machines, type, scope, identity, bilateral placement, stable grants, conflicts, bounded fan-out, MCP pagination and redaction"
)
