"""Exercise direct, inherited and owner writes with the same scoped agent token."""

import uuid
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
