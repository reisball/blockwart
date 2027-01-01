"""Exercise the same project in MCP and the JSON API, including denied downloads."""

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


tool(
    "save_object",
    rev=0,
    data=dict(name="Missing", kind="project", text="Just one long description"),
    error="project_summary",
)
p = create(
    "project",
    "Compare local speech models",
    fields={"summary": "Compare offline speech recognition."},
)


def project(token=editor):
    return tool("inspect", token=token, id=p, sections=["project"])["project"]


assert project()["brief"]["status"] == "idea" and not project()["source_code"]
change(
    p,
    patch=dict(tags=["voice", "local"], status="planned"),
    fields=dict(motivation="Privacy", goal="Benchmark two models"),
)
assert tool("find", kind="project", status="planned", tag="voice")["rows"][0]["id"] == p
task = create(
    "task", "Benchmark CPU", parent=p, status="open", text="Use the same sample."
)
question = create("question", "Does it work offline?", parent=p)
next_step = create("next_step", "Repeat on smaller CPU", parent=p)
note = create(
    "finding",
    "Model memory",
    parent=p,
    text="Test model uses 4 GiB",
    fields={"source": "https://model.example/info"},
    tags=["memory"],
)
link(note, [task])
urls = [
    dict(id=k, kind=k, name=k, url="https://" + k + ".example/lab/test")
    for k in ["github", "gitea", "documentation", "issue", "article"]
]
change(p, patch=dict(urls=urls, status="active"))
change(note, patch=dict(text="Measured 3 GiB"))
change(task, patch=dict(status="done"))
assert read(task)["data"]["text"] == "Use the same sample."
tool("save_object", id=task, rev=1, patch={"status": "open"}, error="conflict")
data = base64.b64encode(b"benchmark: 3 GiB\n").decode()
report = change(note, report={"name": "benchmark.txt", "base64": data})["report"]
rid = report["id"]
assert tool("inspect", id=note, report_id=rid)["base64"] == data
assert data not in str(
    [project(), call("snapshot", {}, admin), tool("history", id=note)]
)
before = project()
assert before == call("inspect", dict(id=p), admin)["project"]
assert (
    before["brief"]["motivation"] == "Privacy"
    and before["brief"]["goals"] == "Benchmark two models"
)
assert [r["id"] for r in before["completed"]] == [task] and before["tasks"] == []
assert (
    before["questions"][0]["id"] == question
    and before["next_steps"][0]["id"] == next_step
)
finding = before["findings"][0]
assert (
    finding["tags"] == ["memory"]
    and finding["tasks"] == [task]
    and finding["reports"] == [report]
)
assert finding["fields"]["source"] == "https://model.example/info"
assert len(before["source_code"]) == 2 and len(before["references"]) == 3
for state in ["paused", "completed", "discarded", "active"]:
    change(p, patch={"status": state})
    assert project()["findings"] == before["findings"] and project()["brief"]["id"] == p
last_valid = project()
change(p, patch={"status": "broken"}, error="project_status")
change(p, fields={"summary": None}, error="project_summary")
change(p, patch={"urls": [dict(urls[0], url="javascript:bad")]}, error="project_url")
change(note, report={"name": "../report.txt", "base64": data}, error="report")
assert project() == last_valid
vm = create("system", "Runtime VM", compute={"type": "vm"})
lxc = create(
    "system",
    "Development LXC",
    compute={"type": "system_container", "technology": "LXC"},
)
other = create("system", "Lab VM", compute={"type": "vm"})
service = create("service", "Notification relay")
link(service, [vm], "runs_on")
link(p, [lxc, other, service])
linked = project()
assert {r["id"] for r in linked["infrastructure"]} == {lxc, other}
assert [r["id"] for r in linked["services"][0]["runs_on"]] == [vm]
limited = agent(p, service)
restricted = project(limited)
assert not restricted["services"][0]["runs_on"] and not restricted["infrastructure"]
assert (
    not restricted["findings"]
    and note not in str(restricted)
    and rid not in str(restricted)
)
for token in [limited, agent(note)]:
    tool("inspect", token=token, id=note, report_id=rid, error="missing")
    call("inspect", dict(id=note, report_id=rid), token, 404)
assert tool("inspect", token=agent(p, note), id=note, report_id=rid)["base64"] == data
tool("inspect", id=p, report_id=rid, error="missing")
tool(
    "link",
    bases={p: read(p)["base"]},
    remove=[r["link"] for r in linked["services"] + linked["infrastructure"]],
    add=[],
)
change(p, patch={"urls": urls[2:]})
assert not any(project()[k] for k in ["source_code", "services", "infrastructure"])
assert tool("inspect", id=service, sections=["compute"])["compute"]["direct"] == [vm]
assert all(read(i)["data"]["id"] == i for i in [other, lxc])
extra = change(p, report={"name": "summary.md", "base64": data})["report"]
change(p, remove_report=extra["id"])
tool("inspect", id=p, report_id=extra["id"], error="missing")
print(
    "OK idea, project brief, work, independent edits, scoped reports, source links, distinct service placement and unlink via MCP"
)
