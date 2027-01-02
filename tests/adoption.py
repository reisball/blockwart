"""Local HTTPS fixture. Never points to a hypervisor. WSL, OpenSSL and synthetic account required."""

import tempfile, time, json
from pve_fixture import start, salt, secret, key, rows
from pathlib import Path
from flow import call, password

assert __debug__


owner = call("login", {"name": "Admin", "password": password})["session"]


def api(op, payload={}, status=200):
    return call(op, payload, owner, status)


def src(mode, status=200, **data):
    return api("source", {"mode": mode, **data}, status)


def row():
    return next(x for x in src("list")["sources"] if x["id"] == source)


def action(mode, status=200, **data):
    return src(mode, status, id=source, rev=row()["rev"], **data)


def preview():
    return action("preview")


def trigger():
    old = row()["rev"]
    action("schedule", seconds=300, confirmed=True)
    for _ in range(80):
        r = row()
        if r["rev"] > old + 1:
            return r
        time.sleep(0.15)
    raise AssertionError("scheduler")


def save(kind, name, **kw):
    return api("save_object", dict(key=key(), data=dict(kind=kind, name=name, **kw)))[
        "id"
    ]


def edit(i, **kw):
    return api("save_object", dict(key=key(), id=i, rev=get(i)["rev"], **kw))


def get(i):
    return api("inspect", dict(id=i))


with tempfile.TemporaryDirectory() as path:
    fixture = start(path)
    try:
        myself = next(u for u in api("accounts") if u["name"] == "Admin")
        if myself["personal"] != "write":
            api("account", dict(myself, personal="write"))
        if api("safe", {"mode": "list"})["locked"]:
            api("safe", {"mode": "unlock", "passphrase": "only-for-isolated-fixtures"})
        host = api(
            "save_object",
            {
                "data": {
                    "kind": "host",
                    "name": "Fixture-Host-" + salt,
                    "compute": {
                        "type": "physical_host",
                        "resources": [
                            dict(
                                metric="memory", value=64, scope="installed", unit="GiB"
                            )
                        ],
                    },
                },
                "key": key(),
            },
        )["id"]
        entry = api(
            "safe",
            {
                "mode": "write",
                "id": host,
                "rev": 0,
                "label": "PVE-" + salt,
                "value": secret,
            },
        )["entry"]
        url = "https://127.0.0.1:" + str(fixture.server_port)
        params = {
            "provider": "proxmox",
            "name": "Fixture-" + salt,
            "target": host,
            "entry": entry,
            "ca": (Path(path) / "ca.pem").read_text(),
            "base": url,
            "confirmed": True,
        }
        source = src("register", **params, options=dict(network=True))["id"]
        vm = save(
            "system",
            "Manual VM",
            compute={"type": "vm"},
            text="before",
            fields=dict(cpu="7 vCPU"),
            endpoints=[dict(id="web", scope="internal", uri="https://test.example/")],
        )
        unrelated = save("system", "Manual VM", compute={"type": "vm"})
        links = {"qemu/105": vm}
        original = get(vm)
        draft = action("preview", adopt=links)
        assert (
            draft["adoptions"][0]["survivor"] == vm
            and get(vm) == original
            and row()["count"] == 0
        )
        assert any(
            p["path"] == "resources.cpu" and p["before"] == "7 vCPU"
            for r in draft["rows"]
            for p in r["replace"]
        )
        assert (
            action("preview", 400, adopt={"lxc/101": vm})["error"]
            == "adoption_identity"
        )
        action("apply", 400, adopt=links, plan=draft["plan"])
        edit(vm, patch=dict(text="review again"))
        action("apply", 409, adopt=links, plan=draft["plan"], confirmed=True)
        assert not row()["count"]
        draft = action("preview", adopt=links)
        action("apply", adopt=links, confirmed=True, plan=draft["plan"])
        assert (
            get(vm)["sync"]["external_id"] == "qemu/105"
            and next(
                r["value"]
                for r in get(vm)["data"]["compute"]["resources"]
                if r["metric"] == "cpu"
            )
            == 2
        )
        assert (
            not get(unrelated)["sync"]
            and get(vm)["data"]["endpoints"][0]["id"] == "web"
        )
        old = next(r["id"] for r in preview()["rows"] if r["key"] == "lxc/101")
        guest = save(
            "system",
            "Manual container",
            text="local notes",
            fields=dict(summary="own summary"),
            parent=host,
        )
        edit(
            old,
            patch=dict(text="other notes"),
            fields=dict(version="1", monitor="http://127.0.0.1:1/"),
        )
        child = save("service", "Adopted service", parent=old)
        api(
            "link",
            dict(
                key=key(),
                bases=api("snapshot")["bases"],
                add=[{"id": key(), "kind": "runs_on", "from": child, "to": old}],
                remove=[],
            ),
        )
        api(
            "schedule",
            dict(
                id=old,
                field="monitor",
                seconds=600,
                previous=0,
                url="http://127.0.0.1:1/",
                rev=get(old)["rev"],
                confirmed=True,
            ),
        )
        for _ in range(60):
            if get(old)["checks"]["monitor"]["next"]:
                break
            time.sleep(0.1)
        locator = "private/" + key()
        api(
            "reference",
            dict(
                id=old,
                key=key(),
                store="vaultwarden",
                method="login",
                locator=locator,
                rev=0,
            ),
        )
        marker = key()
        wallet = api(
            "safe", dict(mode="write", id=old, rev=0, label="tester", value=marker)
        )["entry"]
        links = {"lxc/101": guest}
        draft = action("preview", adopt=links)
        assert draft["adoptions"][0]["archived"] == old
        assert not any(v in str(draft) for v in (secret, marker, locator))
        assert get(child)["data"]["parent"] == old
        denied = api(
            "account",
            dict(
                kind="agent",
                name=key(),
                role="scoped",
                active=True,
                grants=[dict(target=old, tree=False, level="read")],
                token=dict(label="scoped", mode="read", days=1),
            ),
        )
        assert (
            action("apply", 400, adopt=links, plan=draft["plan"], confirmed=True)[
                "error"
            ]
            == "adoption_access"
        )
        assert get(old)["data"]["status"] == "active"
        denied_user = next(u for u in api("accounts") if u["id"] == denied["id"])
        api(
            "account",
            dict(
                denied_user,
                grants=denied_user["grants"]
                + [dict(target=guest, tree=False, level="read")],
            ),
        )
        action("apply", 409, adopt=links, plan=draft["plan"], confirmed=True)
        scope = next(u for u in api("accounts") if u["id"] == denied["id"])
        api(
            "account",
            dict(
                scope,
                grants=[dict(g, tree=g["target"] == guest) for g in scope["grants"]],
            ),
        )
        assert action("preview", 400, adopt=links)["error"] == "adoption_access"
        new_scope = next(u for u in api("accounts") if u["id"] == denied["id"])
        api("account", dict(new_scope, grants=scope["grants"]))
        before = api("history", dict(id=old))
        draft = action("preview", adopt=links)
        action("apply", adopt=links, confirmed=True, plan=draft["plan"])
        assert get(guest)["data"]["text"] == "local notes\n\nother notes"
        assert (
            get(guest)["data"]["fields"]["summary"] == "own summary"
            and get(guest)["data"]["fields"]["version"] == "1"
        )
        assert get(guest)["access"]["own"][0]["locator"] == locator
        assert api("safe", dict(mode="read", id=guest, entry=wallet))["value"] == marker
        assert (
            get(guest)["checks"]["monitor"]["seconds"] == 600
            and get(child)["data"]["parent"] == guest
        )
        assert get(old)["data"]["status"] == "archived"
        assert all(e in api("history", dict(id=old)) for e in before)
        assert (
            call("inspect", dict(id=guest), denied["token"]["value"])["data"]["name"]
            == "Manual container"
        )
        assert any(
            e["action"] == "source.adopt" and e["detail"]["archived"] == old
            for e in api("history", dict(audit=True, id=guest))
        )
        assert get(child)["placement"][0]["item"]["id"] == guest
        assert any(
            r["data"]["parent"] == guest and r["data"]["kind"] == "interface"
            for r in api("snapshot")["items"].values()
        )
        rows[1].update(name="Renamed", status="stopped")
        trigger()
        rows[1].update(maxcpu=6)
        trigger()
        assert get(guest)["compute"]["state"] == "stopped"
        assert (
            next(
                r["value"]
                for r in get(guest)["data"]["compute"]["resources"]
                if r["metric"] == "cpu"
            )
            == 6
            and get(guest)["data"]["name"] == "Manual container"
        )
        assert (
            len(
                [
                    r
                    for r in preview()["rows"]
                    if r["key"] == "lxc/101" and r["id"] == guest
                ]
            )
            == 1
        )
        action("schedule", seconds=0)
        operator = api(
            "account",
            dict(
                name=key(),
                kind="agent",
                role="admin",
                active=True,
                personal="write",
                token=dict(
                    mode="full", label="fixture", confirmed=True, safe=True, days=1
                ),
            ),
        )["token"]["value"]

        def mcp(mode, **args):
            payload = dict(mode=mode, id=source, rev=row()["rev"], **args)
            r = call(
                "mcp",
                dict(
                    id=1,
                    method="tools/call",
                    params={"name": "blockwart.source", "arguments": payload},
                ),
                operator,
            )["result"]
            assert not r.get("isError"), r
            return json.loads(r["content"][0]["text"])

        rows.append(dict(rows[2], name="Added", vmid=222))
        bindings = {"qemu/222": unrelated}
        draft = mcp("preview", adopt=bindings)
        mcp("apply", plan=draft["plan"], confirmed=True, adopt=bindings)
        assert get(unrelated)["sync"]["external_id"] == "qemu/222"
        with tempfile.TemporaryDirectory() as second:
            other = start(second)
            try:
                new = src(
                    "register",
                    **dict(
                        params,
                        base="https://127.0.0.1:" + str(other.server_port),
                        ca=(Path(second) / "ca.pem").read_text(),
                        name=key(),
                    )
                )
                alt = dict(id=new["id"], rev=new["rev"])
                assert (
                    src("preview", 400, **alt, adopt=bindings)["error"]
                    == "adoption_identity"
                )
                plan = src("preview", **alt)
                result = src("apply", **alt, plan=plan["plan"])
                assert (
                    next(
                        r["id"]
                        for r in src("preview", id=new["id"], rev=result["rev"])["rows"]
                        if r["key"] == "qemu/222"
                    )
                    != unrelated
                )
            finally:
                other.shutdown()
                other.server_close()
        print(
            "OK reviewed VM and LXC adoption, ACL, stale preview, reference, safe, placement, schedule, two refreshes, MCP and separate sources"
        )
    finally:
        fixture.shutdown()
        fixture.server_close()
