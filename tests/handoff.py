"""Large bounded work sections, direct assignment, handoffs and ACLs."""

import base64, json, uuid
from flow import call, password

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]


def key():
    return uuid.uuid4().hex


def agent(*grants):
    return call(
        "account",
        dict(
            name="Proj-" + key()[:8],
            kind="agent",
            active=True,
            role="scoped" if grants else "editor",
            grants=[dict(target=i, tree=False, level="read") for i in grants],
            token=dict(mode="read" if grants else "write", label="test", days=1),
        ),
        admin,
    )["token"]["value"]


editor = agent()


def tool(op, token=editor, error=None, **args):
    if op in ["save_object", "link"]:
        args["key"] = key()
    result = call(
        "mcp",
        dict(
            id=1,
            method="tools/call",
            params={"name": "blockwart." + op, "arguments": args},
        ),
        token,
    )["result"]
    content = result["content"][0]["text"]
    if error:
        assert result["isError"] and content == error, (op, content)
    else:
        assert not result.get("isError"), (op, content[:120])
        return json.loads(content)


def create(kind, name, **kw):
    return tool("save_object", rev=0, data=dict(kind=kind, name=name, **kw))["id"]


def read(i):
    return tool("inspect", id=i, sections=["data", "base", "reports"])


def change(i, **kw):
    return tool("save_object", id=i, rev=read(i)["rev"], **kw)


def link(i, targets, kind="related_to"):
    tool(
        "link",
        bases={i: read(i)["base"]},
        add=[{"kind": kind, "from": i, "to": k} for k in targets],
        remove=[],
    )


def api(op, code=200, **q):
    return call(op, q, admin, code)


def both(op, token=editor, **q):
    a = call(op, q, token)
    assert a == tool(op, token, **q), op
    return a


def store(items, edges=[]):
    file = dict(format="blockwart/1", items=items, edges=edges)
    plan = api("import", file=file)
    api("import", file=file, apply=True, plan=plan["plan"])


def size(x):
    return len(json.dumps(x, separators=(",", ":"), ensure_ascii=False).encode())


def data(i, kind="task", status="open", **kw):
    return dict(id=i, kind=kind, name=i, status=status, **kw)


projects = [f"brief-{i}" for i in range(12)]
items = []
for p in projects:
    items.append(data(p, "project", "active", fields=dict(summary="Small brief")))
    items.extend(
        data(f"{p}-{n}", status="completed", parent=p, text="x" * 500) for n in range(8)
    )
    items.append(data(f"{p}-start", parent=p))
store(items)
request = dict(ids=projects, sections=["project"])
full = both("inspect", **request)
compact = both("inspect", **request, project_sections=["brief", "tasks"])
print("12 projects, UTF-8 bytes full vs selected", size(full), size(compact))
assert len(compact["rows"]) == 12 and size(compact) < size(full) // 4
assert all(
    set(r["project"]) == {"brief", "tasks"} and r["project"]["tasks"]["count"] == 1
    for r in compact["rows"]
)
p = projects[0]
items = [
    data(
        f"big-{i}",
        status="open" if i < 17 else "done",
        parent=p,
        text="y" * (80000 if i == 0 else 20),
    )
    for i in range(238)
]
items += [
    data("block-A", "blocker", parent=p),
    data("decision-A", "decision", parent=p),
    data("block-done", "blocker", "completed", parent=p),
]
store(items)
q = dict(id=p, sections=["project"], project_sections=["tasks"], project_limit=7)
one = both("inspect", **q)
assert size(one) < 2000 and one["project"]["tasks"]["count"] == 18


def section(k):
    return both("inspect", **dict(q, project_sections=[k]))["project"][k]


assert section("completed")["count"] == 230
assert (
    section("blockers")["rows"][0]["id"] == "block-A"
    and section("blockers")["count"] == 1
)
assert section("decisions")["count"] == 1
assert both("inspect", **q, if_none_match=one["etag"])["unchanged"]
assert "project" in both(
    "inspect", **dict(q, project_sections=["decisions"]), if_none_match=one["etag"]
)
page = one["project"]["tasks"]
seen = []
while True:
    seen.extend(i["id"] for i in page["rows"])
    if not page["continuation"]:
        break
    page = both("inspect", **q, project_cursors={p: dict(tasks=page["continuation"])})[
        "project"
    ]["tasks"]
assert len(set(seen)) == len(seen) == 18
change("big-17", patch=dict(status="open"))
assert section("tasks")["count"] == 19 and section("completed")["count"] == 229
tool(
    "inspect",
    **q,
    project_cursors={p: dict(tasks=one["project"]["tasks"]["continuation"])},
    error="continuation",
)
tool("inspect", **dict(q, project_sections=["bogus"]), error="project_sections")
small = agent(p, "big-1")
assert both("inspect", small, **q)["project"]["tasks"]["count"] == 1

# Five different direct targets. Reverse links need no forward duplicate.
items = [
    data("machine-1", "host", "active"),
    data("machine-2", "system", "active", compute={"type": "vm"}),
    data("machine-3", "system", "active", compute={"type": "system_container"}),
    data("other-host", "host", "active"),
    data("other-network", "network", "active"),
    data("other-service", "service", "active"),
]
edges = []


def edge(f, t, k="related_to"):
    edges.append({"id": "direct-" + str(len(edges)), "from": f, "to": t, "kind": k})


for i in [1, 3]:
    edge(p, f"machine-{i}")
edge("machine-2", p)
edge(p, "other-service")
edge(p, "other-network")
edge("other-service", "other-host", "runs_on")
for j in range(9):
    items.append(data(f"doc-{j}", "document", "active"))
    edge(f"doc-{j}", "machine-1", "documents")
for j in range(4):
    items.append(data(f"rb-{j}", "runbook", "active", text="private procedure"))
edge("rb-0", "machine-1", "operations_runbook_for")
edge("rb-1", "machine-1", "operations_runbook_for")
edge("rb-1", "rb-2", "uses")
edge("rb-3", "other-host", "operations_runbook_for")
edge(projects[1], "machine-1")
edge(projects[1], "machine-2")
change(projects[1], patch=dict(status="completed"))
store(items, edges)


def neighbors(i, token=editor, **args):
    return both("inspect", token, id=i, sections=["neighbors"], neighbors=args)[
        "neighbors"
    ]


machines = dict(compute_types=["physical_host", "vm", "system_container"], limit=2)
first = neighbors(p, **machines)
tail = neighbors(p, **machines, continuation=first["continuation"])
assert first["count"] == 3 and {r["id"] for r in first["rows"] + tail["rows"]} == {
    "machine-1",
    "machine-2",
    "machine-3",
}
assert {r["direction"] for r in first["rows"] + tail["rows"]} == {"in", "out"}
assert section("infrastructure")["count"] == 4
link("machine-1", [p], "supports")
assert neighbors("machine-2", kinds=["project"], statuses=["active"])["count"] == 1
assert neighbors("other-host", kinds=["project"])["count"] == 0
assert neighbors("machine-1", kinds=["project"])["count"] == 3
assert (
    neighbors("machine-1", relations=["operations_runbook_for"], direction="in")[
        "count"
    ]
    == 2
)
assert neighbors("rb-1", compute_types=["physical_host"])["count"] == 1
assert (
    len(
        both(
            "trace",
            id="machine-1",
            direction="in",
            kind="operations_runbook_for",
            depth=1,
        )["edges"]
    )
    == 2
)
qr = dict(q="machine", relationships=True, select=["id", "name"], limit=50)


def cards(token=editor):
    result = both("find", token, **qr)
    return {r["id"]: r["relationships"] for r in result["rows"]}


card = cards()
assert (
    card["machine-1"]["assigned_runbooks"] == 2
    and card["machine-1"]["open_projects"] == 1
)
assert card["machine-1"]["project_states"] == dict(active=1, completed=1)
assert all(card[f"machine-{j}"]["open_projects"] == 1 for j in [1, 2, 3])
assert "private procedure" not in str(card)
limited = agent("machine-1", "rb-0")
assert (
    cards(limited)["machine-1"]["assigned_runbooks"] == 1
    and cards(limited)["machine-1"]["open_projects"] == 0
)
empty = both("find", limited, **qr)
before = both("find", **qr)
change(p, patch=dict(status="paused"))
assert cards()["machine-1"]["project_states"]["paused"] == 1
assert both("find", limited, **qr, if_none_match=empty["etag"])["unchanged"]
assert not both("find", **qr, if_none_match=before["etag"]).get("unchanged")
change(p, patch=dict(status="completed"))
assert cards()["machine-1"]["open_projects"] == 0
change(p, patch=dict(status="active"))
e = neighbors("rb-1", compute_types=["physical_host"])["rows"][0]["link"]
tool("link", remove=[e], add=[], bases={"rb-1": read("rb-1")["base"]})
assert cards()["machine-1"]["assigned_runbooks"] == 1

# Project feed with frozen upper bound while paging.
reader = agent()
brief = dict(id=p, sections=["project", "checkpoint"], project_sections=["brief"])
checkpoint = lambda t: both("inspect", t, **brief)["checkpoint"]
start = checkpoint(reader)
hidden = checkpoint(small)
link("big-2", ["block-A"], "blocked_by")
tool("comment", id="big-2", text="Please check", key=key())
assert checkpoint(small) == hidden and checkpoint(reader) != start
feed = dict(id=p, project_feed=True, checkpoint=start, limit=1)
head = both("history", reader, **feed)
assert head["more"] and head["events"][0]["relation"] == "blocked_by"
assert head["events"][0]["to"] == "block-A" and head["events"][0]["id"] == "big-2"
assert both("history", reader, **feed) == head
change("big-3", patch=dict(status="done"))
tail = both(
    "history",
    reader,
    **dict(feed, checkpoint=head["checkpoint"], through=head["through"]),
)
assert (
    not tail["more"]
    and tail["events"][0]["comment"] == "Please check"
    and tail["events"][0]["actor"]
)
assert tail["checkpoint"] == head["through"]
change("big-3", patch=dict(status="open"))
new = create("task", "To move", parent=p)
report = change(p, report=dict(name="note.txt", base64="T0sK"))["report"]
change(p, remove_report=report["id"])
link("other-host", ["big-1"])
recent = both("history", reader, id=p, project_feed=True, checkpoint=tail["checkpoint"])
assert [e["status"] for e in recent["events"] if e["id"] == "big-3"] == ["done", "open"]
assert (
    "note.txt" in str(recent)
    and "T0sK" not in str(recent)
    and recent["events"][-1]["to"] == "big-1"
)
old_mark = checkpoint(reader)
link_id = neighbors("big-2", relations=["blocked_by"])["rows"][0]["link"]
tool("link", remove=[link_id], add=[], bases={"big-2": read("big-2")["base"]})
assert (
    both("history", reader, id=p, project_feed=True, checkpoint=old_mark)["events"][0][
        "action"
    ]
    == "unlink"
)
now = checkpoint(reader)
change(projects[4], patch=dict(status="planned"))
assert checkpoint(reader) == now
api("save_object", key=key(), data=dict(read(new)["data"], parent=projects[4]), rev=1)
tool(
    "history", reader, id=p, project_feed=True, checkpoint=now, error="refresh_required"
)
tool(
    "history",
    reader,
    id=p,
    project_feed=True,
    checkpoint="expired",
    error="refresh_required",
)
now = checkpoint(reader)
api("retire", id="big-9", rev=1, key=key())
tool(
    "history", reader, id=p, project_feed=True, checkpoint=now, error="refresh_required"
)
assert checkpoint(small) != hidden
print(
    "OK project sections, mixed neighbors, assignments, visible checkpoints, frozen pages and refresh"
)

schema = both("inspect", schema=True)["work_schema"]
assert "blocked" in schema["states"]["task"] and "article" not in schema["states"]
for dry in [False, True]:
    tool(
        "save_object",
        id="big-2",
        rev=1,
        patch=dict(status="doen"),
        preview=dry,
        error="work_status",
    )
tool(
    "save_object",
    id="big-2",
    rev=1,
    fields=dict(work_priority="asap"),
    error="work_priority",
)
tool(
    "save_object",
    id="big-2",
    rev=1,
    fields=dict(assignee_ref="Some person"),
    error="work_reference",
)


def principal():
    return api(
        "account",
        name=key(),
        role="scoped",
        active=True,
        kind="agent",
        token=dict(mode="read", label="test", days=1),
        grants=[dict(target=p, tree=True, level="read")],
    )


u = principal()
v = principal()


def account(uid):
    return api("accounts", id=uid)[0]


def assign(i, uid, **fields):
    api(
        "save_object",
        key=key(),
        id=i,
        rev=read(i)["rev"],
        fields=dict(assignee_ref="account:" + uid, work_priority="high", **fields),
    )


assign("big-2", u["id"], waiting_on_ref="ref:person-12")
assign("brief-3-start", v["id"])
assign("decision-A", u["id"], waiting_on_ref="ref:person-12")
assert (
    call("inspect", dict(id="brief-3-start"), v["token"]["value"], 404)["error"]
    == "missing"
)
t = u["token"]["value"]
work = dict(
    kind="task",
    work=dict(
        assignee="me", priority="high", project_states=["active"], progress="open"
    ),
)
matches = both("find", t, **work)
assert (
    matches["count"] == 1
    and matches["rows"][0]["id"] == "big-2"
    and matches["rows"][0]["project_id"] == p
)
assert matches["rows"][0]["responsibility"]["waiting_on"] == "ref:person-12"
assert (
    both(
        "find",
        t,
        kind="decision",
        work=dict(waiting_on="ref:person-12", project_states=["active"]),
    )["count"]
    == 1
)
assert (
    both(
        "find",
        t,
        kind="task",
        parent=p,
        work=dict(assignee="none", progress="open"),
        limit=2,
    )["next"]
    == 2
)
assert both("find", work=dict(assignee="account:" + v["id"]))["count"] == 1
r = read("big-2")
change("big-2", patch=dict(status="done"))
assert both("find", t, **work)["count"] == 0
tool(
    "save_object", id="big-2", rev=r["rev"], patch=dict(status="open"), error="conflict"
)
change("big-2", patch=dict(status="open"))
assert both("find", t, **work)["count"] == 1 and r["data"] == read("big-2")["data"]
api("account", **dict(account(v["id"]), name=key(), active=False))
assert both("find", work=dict(assignee="account:" + v["id"]))["count"] == 1
api(
    "save_object",
    400,
    key=key(),
    id="big-1",
    rev=1,
    fields=dict(assignee_ref="account:" + v["id"]),
)
prior = checkpoint(t)
api(
    "account",
    **dict(account(u["id"]), grants=[dict(target=p, tree=False, level="read")]),
)
tool("history", t, id=p, project_feed=True, checkpoint=prior, error="refresh_required")
assert both("find", t, **work)["count"] == 0
print(
    "OK work states, stable responsibility, scoped search, inactive identities, reopening and revocation"
)
