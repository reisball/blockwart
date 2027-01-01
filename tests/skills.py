"""Endpoint types, linked skills and immutable attachments. Synthetic catalog only."""

import base64, json, uuid
from flow import call, password

assert __debug__
admin = call("login", dict(name="Admin", password=password))["session"]


def api(op, data, code=200):
    return call(op, data, admin, code)


def key():
    return uuid.uuid4().hex


def save(data, rev=0, code=200, **extra):
    return api("save_object", dict(key=key(), data=data, rev=rev, **extra), code)


def agent(role, **kwargs):
    return api(
        "account",
        dict(
            kind="agent",
            role=role,
            name=key(),
            token=dict(label="scoped", mode="read", days=1),
            **kwargs
        ),
    )["token"]["value"]


def tool(token, op, **args):
    out = call(
        "mcp",
        dict(
            id=1,
            method="tools/call",
            params={"name": "blockwart." + op, "arguments": args},
        ),
        token,
    )["result"]
    assert not out.get("isError"), out
    return json.loads(out["content"][0]["text"])


suffix = key()[:8]
host = save(
    dict(
        kind="host",
        name="Console " + suffix,
        endpoints=[
            dict(id="a", uri="ssh://host.example", scope="internal"),
            dict(id="b", uri="https://host.example/status", scope="public", kind="API"),
            dict(id="c", uri="mqtt://host.example:8787", scope="vpn", kind="Bridge"),
        ],
    )
)["id"]
reader = agent("reader")
for protocol, kind, scope, port in [
    ("ssh", "SSH", "intranet", 22),
    ("https", "API", "public", 443),
    ("mqtt", "Bridge", "intranet", 8787),
]:
    filters = dict(
        q=suffix,
        unit="endpoint",
        endpoint_type=kind,
        scheme=protocol,
        scope=scope,
        port=port,
    )
    hit = tool(reader, "find", **filters)
    assert (
        hit["count"] == 1
        and hit["rows"][0]["endpoint_type"] == kind
        and hit["rows"][0]["id"] == host
    )
    assert api("find", filters)["rows"][0]["port"] == port
assert tool(reader, "find", q=suffix, unit="web")["count"] == 0
child = save(
    dict(kind="runbook", name="Phase " + suffix, fields={"steps": "Check state"})
)["id"]
data = dict(
    kind="runbook",
    name="Example Skill",
    fields=dict(summary="Inspect the fixture", steps="Review", rollback="Undo"),
)
skill = save(data, assignments=dict(ids=[host, child]))["id"]
view = tool(reader, "inspect", id=skill, sections=["skill", "links", "base"])
assert (
    view["skill"]["nested"][0]["id"] == child
    and view["skill"]["objects"][0]["id"] == host
)
assert (
    "description: " in view["skill"]["markdown"]
    and "## Rollback" in view["skill"]["markdown"]
)
assert {l["kind"] for l in view["links"]} == {"uses", "operations_runbook_for"}
scoped = agent("scoped", grants=[dict(target=skill, tree=False, level="read")])
visible = tool(scoped, "inspect", id=skill, sections=["skill"])
assert (
    child not in str(visible)
    and host not in str(visible)
    and not visible["skill"]["nested"]
)
rev = 1
for filename, content in [
    ("example.j2", b"{{ hostname }}"),
    ("show.sh", b"echo example"),
    ("icon.bin", bytes([0, 2, 255])),
]:
    report = dict(name=filename, base64=base64.b64encode(content).decode())
    reply = api("save_object", dict(key=key(), id=skill, rev=rev, report=report))
    rev = reply["rev"]
    rid = reply["report"]["id"]
    assert (
        tool(reader, "inspect", id=skill, report_id=rid)["base64"] == report["base64"]
    )
    api("save_object", dict(id=skill, rev=rev, key=key(), report=report), 409)
    api(
        "save_object",
        dict(id=skill, rev=rev, key=key(), report=dict(report, name="../bad")),
        400,
    )
v = api("inspect", dict(id=skill))
assert len(v["skill"]["files"]) == 3 and "assets/show.sh" in v["skill"]["markdown"]
assert "base64" not in str(v) and "base64" not in str(api("history", dict(id=skill)))
save(
    dict(v["data"], text="must not persist"),
    rev,
    409,
    assignments=dict(base="stale", ids=[host]),
)
assert api("inspect", dict(id=skill))["rev"] == rev
save(dict(v["data"], text="Updated"), rev, assignments=dict(base=v["base"], ids=[host]))
assert not api("inspect", dict(id=skill))["skill"]["nested"]
api("save_object", dict(id=skill, rev=rev + 1, key=key(), remove_report=rid))
assert len(api("inspect", dict(id=skill))["reports"]) == 2
print(
    "OK mixed endpoints, explicit ports, agent and UI data, linked skills, access, files, change conflicts and removal"
)
