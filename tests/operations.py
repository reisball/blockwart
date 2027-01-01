"""Synthetic account, operations and wallet regression test. Loopback port 39742 only."""

from flow import call, password, folder
import json, uuid
from pathlib import Path

assert __debug__


def key():
    return uuid.uuid4().hex


admin = call("login", {"name": "Admin", "password": password})["session"]


def api(op, params={}, status=200):
    return call(op, params, admin, status)


def tool(token, op, **args):
    r = call(
        "mcp",
        {
            "id": 1,
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": "blockwart." + op, "arguments": args},
        },
        token,
    )
    assert "error" not in r and not r["result"].get("isError"), op
    return json.loads(r["result"]["content"][0]["text"])


def new_agent(name, role, personal="read", safe=True, mode="write"):
    return api(
        "account",
        {
            "kind": "agent",
            "role": "scoped",
            "grants": [{"target": item, "tree": False, "level": role}],
            "active": True,
            "name": name + "-" + suffix,
            "personal": personal,
            "token": {
                "label": "Client " + name,
                "mode": mode,
                "permanent": True,
                "safe": safe,
            },
        },
    )


def token(x):
    return x["token"]["value"]


def safe(t, mode, status=200, **args):
    return call("safe", {"mode": mode, **args}, t, status)


suffix = key()[:6]
sample = json.loads(Path("examples/betrieb.json").read_text(encoding="utf-8"))
sample = json.loads(
    json.dumps(sample)
    .replace("lab-", "lab-" + suffix + "-")
    .replace("Beispielsuche", "Beispielsuche " + suffix)
)
item = "lab-" + suffix + "-search"
plan = api("import", {"file": sample})
api("import", {"file": sample, "apply": True, "plan": plan["plan"]})
before = api("inspect", {"id": item})
assert [p["item"]["facts"].get("role") for p in before["placement"]] == [
    "Docker",
    "LXC",
    "Proxmox",
    None,
]
assert before["placement"][-1]["item"]["facts"]["memory"] == "32 GiB"
assert all(p["relation"] == "runs_on" for p in before["placement"])
assert before["operations"]["endpoints"][0]["port"] == 8080
assert before["checks"]["release_url"] == {
    "url": "https://api.github.com/repos/example/example-search/releases/latest",
    "seconds": 0,
    "next": None,
    "source": "inferred",
    "verified": False,
}
assert before["checks"]["monitor"]["seconds"] == 0 and not before["observations"]
infra = api("inspect", {"id": item.replace("search", "edge")})["infrastructure"]
assert (
    infra["address_mode"] == "reserved"
    and infra["installed_at"] == "2026-10-12"
    and infra["created_at"] != infra["installed_at"]
)
assert any(
    l["other"]["name"] == "Router Ost"
    and l["relation"] == "reserved_by"
    and l["imported"]
    and l["recorded_at"]
    for l in infra["connections"]
)
assert any(l["protocol"] == "Tailscale" for l in infra["connections"])
A = new_agent("Writer", "edit", safe=False, mode="read")
B = new_agent("Reader", "manage", mode="read")
C = new_agent("Observer", "read", personal="")
D = new_agent("Maintainer", "manage")
a, b, c, d = map(token, [A, B, C, D])
assert (
    api("accounts")
    and next(u for u in api("accounts") if u["id"] == A["id"])["tokens"][0]["expires"]
    == 0
)
patch = {"key": key(), "id": item, "rev": 1, "fields": {"version": "0.4.3"}}
safe(a, "list", 403)
call("save_object", patch, a, 403)
adjust = {
    "id": A["id"],
    "old": A["token"]["id"],
    "mode": "write",
    "adjust": True,
    "rev": 1,
    "safe": True,
}
assert api("token", adjust)["rev"] == 2
api("token", adjust, 409)
assert tool(a, "save_object", **patch)["rev"] == 2
assert tool(a, "save_object", **patch)["rev"] == 2
call("save_object", dict(patch, key=key(), fields={"version": "0.4.4"}), d, 409)
now = tool(a, "inspect", id=item)
assert now["data"]["endpoints"] == before["data"]["endpoints"]
assert now["data"]["fields"] == dict(before["data"]["fields"], version="0.4.3")
assert (
    not now["placement"]
    and not now["access"]["documented"]
    and "Werkstatt-Server" not in str(now)
)
last = now["operations"]["last_version_change"]
assert (
    last["actor"] == "Writer-" + suffix
    and last["actor_id"] == A["id"]
    and last["at"].endswith("Z")
)
assert (
    last["access"]["label"] == "Client Writer"
    and last["access"]["id"] == A["token"]["id"]
)
assert last["change"] == {"before": "0.4.2", "after": "0.4.3"}
events = tool(
    a, "history", id=item, field="version", actor="Writer", q="0.4.3", compact=True
)["events"]
assert (
    len(events) == 1
    and "detail" not in events[0]
    and events[0]["changes"]["fields.version"] == last["change"]
)
q = {"q": "Beispielsuche " + suffix, "limit": 1}
broad = api("find", dict(q, compact=False))
small = api("find", dict(q, compact=True))
assert small["rows"][0]["version_change"][-1] == last["change"]
assert len(json.dumps(small)) < len(json.dumps(broad)) * 0.6
print(
    "OK deployment, port, release API derivation, DHCP and tunnel provenance, version audit, conflict, idempotency, short vs full JSON bytes",
    len(json.dumps(small)),
    len(json.dumps(broad)),
)
locator = "demo/" + key()
ref = {
    "id": item,
    "key": key(),
    "store": "vaultwarden",
    "method": "certificate",
    "locator": locator,
    "rev": 0,
}
refid = tool(a, "reference", **ref)["reference"]
assert tool(a, "inspect", id=item)["access"]["own"][0]["locator"] == locator
assert "Writer-" + suffix in tool(d, "inspect", id=item)["access"]["others"]
assert not tool(c, "inspect", id=item)["access"]["others"]
assert not tool(c, "inspect", id=item)["access"]["documented"]
assert locator not in str(api("history", {"audit": True})) + str(api("export")) + str(
    api("inspect", {"id": item})
) + str(tool(d, "find", **q))
call("reference", dict(ref, reference=refid, key=key(), rev=1, remove=True), d, 404)
print(
    "OK private locator, authorized presence, hidden reference, refused third-party removal"
)
phrase = "only-for-isolated-fixtures"
state = safe(admin, "list")
if state["locked"]:
    safe(admin, "unlock" if state["initialized"] else "initialize", passphrase=phrase)
area = safe(
    admin,
    "area",
    name="Lab-" + suffix,
    members={A["id"]: "read", B["id"]: "read", api("snapshot")["me"]["id"]: "write"},
    rev=0,
)
aid = area["area"]
shared = key()
record = safe(
    admin, "write", id=item, area=aid, rev=0, label="Shared-" + suffix, value=shared
)
read = {"id": item, "entry": record["entry"]}
assert tool(a, "safe", mode="read", **read)["value"] == shared
assert safe(b, "read", **read)["value"] == shared
safe(c, "read", 404, **read)
safe(d, "read", 404, **read)
safe(a, "write", 403, **read, label="deny", value="denied", rev=1)
assert "Shared-" + suffix not in str(tool(d, "inspect", id=item))
assert "Reader-" + suffix in tool(d, "inspect", id=item)["access"]["others"]
members = {A["id"]: "write", C["id"]: "read", api("snapshot")["me"]["id"]: "write"}
safe(admin, "area", name="Lab-" + suffix, members=members, area=aid, rev=1)
safe(b, "read", 404, **read)
rotated = key()
safe(a, "write", **read, rev=1, label="Shared-" + suffix, value=rotated)
assert safe(c, "read", **read)["value"] == rotated
safe(a, "write", 409, **read, rev=1, label="Shared-" + suffix, value=key())
safe(a, "write", 403, id=item, rev=0, label="Private", value="deny")
u = next(u for u in api("accounts") if u["id"] == A["id"])
api("account", dict(u, personal="write"))
created = safe(a, "write", id=item, rev=0, label="Private", value=key())
safe(b, "read", 404, id=item, entry=created["entry"])
private = []
for recipient in [A, A, B, D]:
    marker = key()
    label = "Repository-" + key()[:6]
    p = safe(
        admin,
        "write",
        id=item,
        rev=0,
        label=label,
        value=marker,
        principal=recipient["id"],
    )
    assert safe(token(recipient), "read", id=item, entry=p["entry"])["value"] == marker
    private.append(marker)
assert len(safe(admin, "list", id=item)["entries"]) == 5
assert len(safe(a, "list", id=item)["entries"]) == 4
assert len(safe(b, "list", id=item)["entries"]) == 1
assert len(safe(c, "list", id=item)["entries"]) == 1
safe(c, "write", 403, id=item, area=aid, rev=0, label="no", value="no")
safe(admin, "lock")
safe(a, "read", 400, **read)
safe(admin, "unlock", 400, passphrase=phrase + "-wrong")
safe(admin, "unlock", passphrase=phrase)
assert safe(c, "read", **read)["value"] == rotated
file = api("backup")["file"]
outputs = [
    api("history", {"audit": True}),
    api("snapshot"),
    api("export"),
    api("inspect", {"id": item}),
    json.loads((folder / file).read_text(encoding="utf8")),
]
encoded = str(outputs)
assert all(
    secret not in encoded for secret in [phrase, shared, rotated, a, b, c, d, *private]
)
assert not outputs[-1]["tokens"] and outputs[-1]["safe"]["records"]
(folder / "restore-file").write_text(file)
(folder / "ops-id").write_text(item)
print(
    "OK same agent key, permanent opt-in, four delegated entries, personal and shared wallets, removal, write promotion, CAS, lock, wrong passphrase, redaction and backup"
)
