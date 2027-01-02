"""Exercise direct, inherited and owner writes with the same scoped agent token."""

import json, uuid
from flow import call, password

assert __debug__
admin = call("login", dict(name="Admin", password=password))["session"]


def key():
    return uuid.uuid4().hex


def create(kind, parent="", actor=admin):
    data = dict(kind=kind, name=key(), parent=parent)
    return call("save_object", dict(key=key(), data=data), actor)["id"]


def write(target, actor, status=200):
    rev = call("inspect", {"id": target}, admin)["rev"]
    call(
        "save_object",
        dict(id=target, key=key(), rev=rev, patch=dict(text=key())),
        actor,
        status,
    )
    assert call("inspect", {"id": target}, admin)["rev"] == rev + int(status == 200)


host = create("host")
vm = create("system", host)
service = create("service", vm)
agent = dict(name=key(), kind="agent", role="scoped")
grant = dict(target=host, level="edit", tree=False)
issued = call(
    "account",
    dict(agent, grants=[grant], token=dict(mode="write", label="test", days=1)),
    admin,
)
token = issued["token"]["value"]
agent.update(id=issued["id"], rev=issued["rev"])
reader = call("token", dict(id=agent["id"], mode="read", label="view", days=1), admin)[
    "value"
]

write(host, token)
write(vm, token, 403)
owned = create("system", host, token)
grant["tree"] = True
explicit_read = dict(target=service, level="read", tree=False)
agent["rev"] = call("account", dict(agent, grants=[grant, explicit_read]), admin)["rev"]
write(vm, token)
write(service, token)
write(service, reader, 403)
later = create("service", vm)
write(later, token)

call("account", dict(agent, grants=[]), admin)
write(service, token, 403)
write(later, token, 403)
write(owned, token)
print(
    "OK direct edit, existing and future descendants, additive grants, read cap, revocation and ownership"
)


# Inventory responsibility is independent of creator ownership and grants.
def mcp(tool, actor, **arguments):
    r = call(
        "mcp",
        dict(
            id=31,
            method="tools/call",
            params=dict(name="blockwart." + tool, arguments=arguments),
        ),
        actor,
    )["result"]
    assert not r.get("isError"), r["content"][0]["text"][:80]
    return json.loads(r["content"][0]["text"])


def assign(target, person, actor=admin, code=200):
    rev = call("inspect", dict(id=target), admin)["rev"]
    return call(
        "save_object",
        dict(key=key(), id=target, rev=rev, patch=dict(responsible_id=person)),
        actor,
        code,
    )


def who(target, actor=admin):
    return call("inspect", dict(id=target, sections=["responsible"]), actor)[
        "responsible"
    ]


def runs_on(s, h):
    call(
        "link",
        dict(
            key=key(),
            add=[{"kind": "runs_on", "from": s, "to": h}],
            remove=[],
            bases=call("snapshot", {}, admin)["bases"],
        ),
        admin,
    )


sunday = "Sunday-" + key()[:6]
contact = call(
    "account",
    dict(
        name=sunday,
        role="scoped",
        kind="agent",
        token=dict(label="no rights", mode="read", days=1),
    ),
    admin,
)
uid = contact["id"]
admin_id = call("snapshot", {}, admin)["me"]["id"]
assert assign(vm, "nonexistent", code=400)["error"] == "responsible"
assign(host, admin_id)
assert who(service)["inherited"] and who(service)["id"] == admin_id
assign(vm, uid)
assert who(vm) == dict(id=uid, name=sunday, kind="agent", active=True, inherited=False)
assert who(service) == dict(who(vm), inherited=True)
assert call("find", dict(responsible="me"), contact["token"]["value"])["count"] == 0
write(vm, contact["token"]["value"], 403)
assert (
    call("history", dict(id=vm, field="responsible_id"), admin)[0]["changes"][
        "responsible_id"
    ]["after"]
    == uid
)
standalone = create("service")
runs_on(standalone, vm)
assert who(standalone) == who(service)
assert call("inspect", dict(id=standalone, view="brief"), admin)["responsible"] == who(
    service
)
assert call("inspect", dict(ids=[standalone]), admin)["rows"][0]["responsible"] == who(
    service
)
searcher = call(
    "account",
    dict(
        name=key(),
        role="scoped",
        kind="agent",
        grants=[
            dict(target=vm, tree=True, level="read"),
            dict(target=standalone, tree=False, level="read"),
        ],
        token=dict(mode="read", label="lookup", days=1),
    ),
    admin,
)["token"]["value"]
for query in (
    dict(responsible=sunday.swapcase()),
    dict(responsible=uid),
    dict(q=sunday, limit=20),
):
    result = mcp("find", searcher, **query)
    assert {r["id"] for r in result["rows"]} == {vm, service, later, standalone}
    assert all(r["responsible"]["name"] == sunday for r in result["rows"])
    assert host not in str(result)
expected = who(service)
assert (
    mcp("inspect", searcher, id=service, sections=["responsible"])["responsible"]
    == expected
)
assert mcp("find", searcher, q=service, select=["id", "responsible"])["rows"] == [
    dict(id=service, responsible=expected)
]
single = call(
    "account",
    dict(
        name=key(),
        role="scoped",
        kind="agent",
        grants=[dict(target=standalone, tree=False, level="edit")],
        token=dict(mode="write", label="single", days=1),
    ),
    admin,
)
restricted = single["token"]["value"]
assert who(standalone, restricted) is None
assert not mcp("find", restricted, responsible=uid)["count"]
assert sunday not in str(call("snapshot", {}, restricted))
assert assign(standalone, uid, restricted, 400)["error"] == "responsible"
mcp(
    "save_object",
    restricted,
    id=standalone,
    rev=call("inspect", dict(id=standalone), admin)["rev"],
    key=key(),
    patch=dict(responsible_id=single["id"]),
)
assert who(standalone)["id"] == single["id"] and not who(standalone)["inherited"]
assign(standalone, "", restricted)
assert who(standalone) == expected
other = create("system")
assign(other, admin_id)
runs_on(standalone, other)
assert who(standalone) == dict(ambiguous=True, inherited=True)
assert who(standalone, searcher) == expected
assign(standalone, uid)
assert who(standalone) == who(vm)
before = call("inspect", dict(id=service, sections=["responsible"]), admin)
new_name = sunday + "-new"
call(
    "account",
    dict(
        id=uid,
        rev=contact["rev"],
        kind="agent",
        name=new_name,
        role="scoped",
        active=False,
    ),
    admin,
)
after = call(
    "inspect",
    dict(id=service, sections=["responsible"], if_none_match=before["etag"]),
    admin,
)
assert after["rev"] == before["rev"] and after["etag"] != before["etag"]
assert after["responsible"] == dict(expected, active=False, name=new_name)
assert assign(other, uid, code=400)["error"] == "responsible"
write(vm, admin)
assign(vm, "")
assert who(service)["id"] == admin_id and who(service)["inherited"]
print(
    "OK responsible account, no ACL changes, visible parent and runtime inheritance, conflicts, MCP lookup, hidden links, rename and inactive accounts"
)
