"""Local HTTPS fixture. Never points to a hypervisor. WSL, OpenSSL and synthetic account required."""

import tempfile, time, json
from concurrent.futures import ThreadPoolExecutor
from pve_fixture import (
    start,
    Fixture,
    salt,
    secret,
    hits,
    guest_config,
    key,
    rows,
    canary,
    lxc_path,
    vm_path,
    cfg_base,
)
from pathlib import Path
from flow import call, password, folder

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


def apply(plan, status=200):
    return action("apply", status, plan=plan["plan"])


def trigger():
    old = row()["rev"]
    action("schedule", seconds=300, confirmed=True)
    for _ in range(80):
        r = row()
        if r["rev"] > old + 1:
            return r
        time.sleep(0.15)
    raise AssertionError("scheduler")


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
        src("register", 400, **dict(params, base=url.replace("https:", "http:")))
        src("register", 400, **dict(params, base=url + "/unsafe"))
        source = src("register", **params)["id"]
        assert hits == []
        assert preview()["version"] == "9.1.1" and row()["count"] == 0
        draft = preview()
        assert len(draft["rows"]) == 3
        rows[1]["status"] = "stopped"
        apply(draft, 409)
        assert not row()["count"]
        batch = apply(preview())
        assert batch["count"] == 3 and batch["success"]
        base_query = dict(
            kind="system",
            limit=50,
            execution_host=next(
                r["id"]
                for r in api(
                    "find", dict(compute_type="platform", execution_host=host)
                )["rows"]
            ),
        )
        projection = ["id", "name", "external_id", "runtime_state"]
        # Keep identical filters and page sizes across the three representations.
        full, compact, selected = [
            api("find", dict(base_query, **extra))
            for extra in [{}, dict(compact=True), dict(select=projection)]
        ]
        assert selected["count"] == 2
        assert (
            [x["id"] for x in selected["rows"]]
            == [x["id"] for x in full["rows"]]
            == [x["id"] for x in compact["rows"]]
        )
        for x in selected["rows"]:
            detail = api("inspect", dict(id=x["id"]))
            assert (
                set(x) == set(projection)
                and x["external_id"] == detail["sync"]["external_id"]
                and x["runtime_state"] == detail["compute"]["state"]
            )
        print(
            "Search payload bytes",
            *[
                len(json.dumps(r, separators=(",", ":"), ensure_ascii=False).encode())
                for r in [full, compact, selected]
            ]
        )
        lxc = api("find", {"q": "Fixture-LXC-" + salt, "compact": True})["rows"][0]
        assert lxc["compute"]["state"] == "stopped"
        assert not any(k.startswith("pve_") for k in lxc.get("facts", {}))
        assert lxc["sync"]["managed"] and lxc["sync"]["external_id"] == "lxc/101"
        assert set(lxc["sync"]["locked"]) == {
            "compute.type",
            "compute.state",
            "resources.cpu",
            "resources.memory",
            "resources.storage",
        }
        assert "9.1.1" not in str(lxc) and row()["version"] == "9.1.1"
        assert api("inspect", {"id": host})["sync"] is None
        assert [x[1] for x in lxc["placement"]] == [
            "cluster-a",
            "Fixture-Host-" + salt,
        ]
        assert all(r["action"] == "same" for r in preview()["rows"])
        i = lxc["id"]

        def guest():
            return api("inspect", {"id": i})

        def resources(entry):
            return {r["metric"]: r for r in entry["data"]["compute"]["resources"]}

        obj = guest()
        assert obj["data"]["fields"] == {}
        assert {
            k: (r["value"], r["unit"], r["scope"]) for k, r in resources(obj).items()
        } == {
            "cpu": (2, "vcpu", "allocation"),
            "memory": (2**30, "bytes", "allocation"),
            "storage": (8 * 2**30, "bytes", "allocation"),
        }
        assert all(r["source"] != "manual" for r in obj["compute"]["resources"])
        assert len(obj["compute"]["resources"]) == 3
        for patch in (
            dict(fields={"cpu": "12 vCPU"}),
            dict(fields={"memory": "9"}),
            dict(
                data=dict(
                    obj["data"], compute=dict(obj["data"]["compute"], resources=[])
                )
            ),
            dict(
                data=dict(
                    obj["data"],
                    compute=dict(
                        obj["data"]["compute"],
                        resources=[
                            *obj["data"]["compute"]["resources"],
                            dict(resources(obj)["cpu"], value=22),
                        ],
                    ),
                )
            ),
            dict(
                data=dict(
                    obj["data"], compute=dict(obj["data"]["compute"], state="running")
                )
            ),
        ):
            assert (
                api("save_object", dict(key=key(), id=i, rev=obj["rev"], **patch), 400)[
                    "error"
                ]
                == "source_locked"
            )
        assert any(
            r["metric"] == "memory" and r["value"] == 1024**3
            for r in obj["compute"]["resources"]
        )
        api(
            "save_object",
            {"key": key(), "id": i, "fields": {"pve_cpu": "9"}, "rev": obj["rev"]},
            400,
        )
        api(
            "save_object",
            {
                "key": key(),
                "id": i,
                "data": dict(
                    obj["data"],
                    fields=dict(
                        obj["data"]["fields"], summary="Manual note", version="2.3.4"
                    ),
                    compute=dict(
                        obj["data"]["compute"], technology="Linux", product="My worker"
                    ),
                ),
                "rev": obj["rev"],
            },
        )
        rows[1].update(status="running", maxcpu=3, maxmem=3 * 1024**3)
        lost = rows.pop(2)
        rows.append(dict(lost, vmid=222, name="NewVM-" + salt))
        changes = trigger()
        assert (
            changes["pending"] == 1 and changes["count"] == 3 and not changes["error"]
        )
        edited = guest()
        assert edited["data"]["fields"]["summary"] == "Manual note"
        assert edited["data"]["fields"]["version"] == "2.3.4"
        assert (
            edited["compute"]["technology"] == "Linux"
            and edited["compute"]["product"] == "My worker"
        )
        assert edited["rev"] == obj["rev"] + 2
        assert resources(edited)["cpu"]["value"] == 3
        assert set(edited["sync"]["changed"]) == {
            "resources.cpu",
            "resources.memory",
            "compute.state",
        }
        assert {
            r["metric"]: r["value"] for r in edited["compute"]["resources"]
        } == dict(cpu=3, memory=3 * 1024**3, storage=8 * 1024**3)
        assert edited["compute"]["state"] == "running"
        update = api("history", {"id": i, "field": "resources.cpu"})[0]
        assert update["access"]["kind"] == "source" and update["changes"][
            "resources.cpu"
        ] == dict(before=2, after=3)
        assert api("find", {"q": "NewVM-" + salt})["count"] == 0
        missing = api("find", {"q": "Fixture-VM-" + salt, "compact": True})["rows"][0]
        assert (
            missing["compute"]["freshness"] == "missing"
            and missing["sync"]["missing_since"]
        )
        rows.append(lost)
        assert {x["action"] for x in preview()["rows"]} == {"new", "returned", "same"}
        apply(preview())
        assert guest()["compute"]["type"] == "system_container"
        facts = api("inspect", {"id": host})["compute"]["resources"]
        assert {(f["scope"], f["value"]) for f in facts} == {
            ("capacity", 62 * 2**30),
            ("capacity", 16),
            ("installed", 64),
            ("root_filesystem", 60 * 2**30),
        }
        before = guest()["compute"]
        Fixture.error = True
        assert trigger()["error"] == "source_http" and guest()["rev"] == edited["rev"]
        after = guest()["compute"]
        assert (
            before["observed_at"] == after["observed_at"]
            and after["freshness"] == "stale"
            and after["state"] == "running"
        )
        Fixture.error = False
        assert action("schedule", seconds=0)["seconds"] == 0
        assert not guest()["sync"].get("locked") and row()["paused"]
        assert resources(guest())["cpu"]["value"] == 3
        local = guest()
        resources(local)["cpu"]["value"] = 4
        api("save_object", dict(key=key(), rev=local["rev"], data=local["data"]))
        action("schedule", 400, seconds=300, confirmed=True)
        changed_plan = preview()
        assert (
            next(x for x in changed_plan["rows"] if x.get("id") == i)["replace"][0][
                "before"
            ]["value"]
            == 4
        )
        apply(changed_plan)
        assert (
            resources(guest())["cpu"]["value"] == 3
            and "resources.cpu" in guest()["sync"]["locked"]
        )
        assert all(ok for _, ok in hits)
        assert secret not in str(api("history", {"audit": True})) + str(
            api("export")
        ) + str(api("snapshot")) + str(src("list"))
        api(
            "safe",
            {"mode": "delete", "id": host, "entry": entry, "rev": 1, "confirmed": True},
            400,
        )
        from upgrade import check

        check(api, source, i, secret)

        def admin_agent():
            return api(
                "account",
                dict(
                    name="Operator-" + key()[:6],
                    role="admin",
                    kind="agent",
                    personal="write",
                    active=True,
                    token=dict(
                        label="Maintainer",
                        mode="full",
                        safe=True,
                        days=1,
                        confirmed=True,
                    ),
                ),
            )

        b = admin_agent()
        operator = b["token"]["value"]
        locked = call(
            "mcp",
            dict(
                id=1,
                method="tools/call",
                params={
                    "name": "blockwart.save_object",
                    "arguments": dict(
                        id=i, rev=guest()["rev"], key=key(), fields={"cpu": "7 vCPU"}
                    ),
                },
            ),
            operator,
        )["result"]
        assert locked["isError"] and "source_locked" in str(locked)
        limited = api(
            "token", dict(id=b["id"], label="Restricted", mode="read", days=1)
        )["value"]
        reader = api(
            "account",
            dict(
                name="Viewer-" + salt,
                role="reader",
                kind="agent",
                active=True,
                token=dict(label="Read", mode="read", days=1),
            ),
        )["token"]["value"]
        for t in (limited, reader):
            call("source", {"mode": "list"}, t, 403)
            call(
                "source",
                {
                    "mode": "disconnect",
                    "id": source,
                    "rev": row()["rev"],
                    "confirmed": True,
                },
                t,
                403,
            )
            assert "blockwart.source" not in str(
                call("mcp", {"id": 1, "method": "tools/list"}, t)
            )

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
            assert not r.get("isError"), r["content"][0]["text"][:24]
            return json.loads(r["content"][0]["text"])

        shared = mcp("list")["sources"][0]
        assert (
            shared["base"] == url
            and shared["ca"].strip() == params["ca"].strip()
            and not shared["own"]
        )
        assert (
            entry not in str(shared)
            and secret not in str(shared)
            and entry not in str(call("safe", {"mode": "list"}, operator))
        )
        draft = mcp("preview")
        changed = dict(params, name="Renamed-" + salt)
        del changed["entry"]
        old = row()["rev"]
        mcp("configure", **changed)
        assert row()["name"] == changed["name"]
        src("configure", 409, id=source, rev=old, **changed)
        apply(draft, 409)
        for modify in [
            dict(
                base=(
                    url + "1"
                    if fixture.server_port < 6500
                    else "https://127.0.0.1:39749"
                )
            ),
            dict(ca=""),
        ]:
            call(
                "source",
                dict(changed, mode="configure", id=source, rev=row()["rev"], **modify),
                operator,
                400,
            )
        call(
            "source",
            dict(
                changed,
                mode="configure",
                id=source,
                rev=row()["rev"],
                rebind=True,
                entry=entry,
            ),
            operator,
            403,
        )
        unchanged = guest()["rev"]
        for _ in range(2):
            plan = mcp("preview")
            assert all(r["action"] == "same" for r in plan["rows"])
            assert mcp("apply", plan=plan["plan"])["id"] == source
        assert guest()["rev"] == unchanged
        assert mcp("schedule", seconds=300, confirmed=True)["seconds"] == 300
        assert mcp("schedule", seconds=0)["seconds"] == 0
        assert any(
            e["action"] == "source.import" and e["actor_id"] == b["id"]
            for e in api("history", {"audit": True})
        )
        site = api(
            "save_object", dict(key=key(), data=dict(kind="site", name="Site-" + salt))
        )["id"]

        def own_entry(actor):
            return call(
                "safe",
                dict(
                    mode="write",
                    id=site,
                    rev=0,
                    label="Replacement-" + key()[:5],
                    value=secret,
                ),
                actor,
            )["entry"]

        c = admin_agent()
        other = c["token"]["value"]
        cluster = dict(
            changed,
            target=site,
            node_hosts={"cluster-a": host},
            rebind=True,
            options=dict(show_name=True),
        )
        binding = own_entry(other)
        call(
            "source",
            dict(cluster, mode="configure", id=source, rev=row()["rev"], entry=binding),
            other,
        )
        api(
            "account",
            dict(next(u for u in api("accounts") if u["id"] == c["id"]), active=False),
        )
        action("preview", 403)
        assert mcp("configure", **cluster, entry=own_entry(operator))["review"]
        rows.append(dict(rows[0], node="cluster-b"))
        rows[1]["node"] = "cluster-b"
        draft = mcp("preview")
        mcp("apply", plan=draft["plan"])
        assert (
            guest()["data"]["parent"] == host
            and guest()["data"]["fields"]["summary"] == "Manual note"
        )
        assert len(guest()["compute"]["up"]["rows"]) == 1
        target_b = guest()["compute"]["direct"][0]
        assert api("inspect", {"id": target_b})["compute"]["placement"] == "unknown"
        rows[1]["name"] = "Renamed guest"
        rows[1]["node"] = "cluster-a"
        mcp("apply", plan=mcp("preview")["plan"])
        assert (
            guest()["sync"]["reported_name"] == "Renamed guest"
            and guest()["data"]["name"] == "Fixture-LXC-" + salt
            and guest()["compute"]["up"]["rows"][-1]["id"] == host
        )
        assert {p for p, ok in hits if ok} == {
            "/api2/json/version",
            "/api2/json/cluster/resources",
        }
        assert secret not in str(api("history", {"audit": True})) + str(draft)
        settings = dict(changed, target=site, node_hosts={"cluster-a": host})
        action(
            "configure", 400, **settings, options={"network": True, "raw_config": True}
        )
        selected = mcp(
            "configure",
            **settings,
            options=dict(
                label="Lab", network=True, features=True, devices=True, storage=False
            )
        )
        assert selected["options"]["show_name"] and selected["options"]["cpu"]
        assert {
            r["metric"]
            for r in guest()["compute"]["resources"]
            if r["source"] != "manual"
        } == {
            "cpu",
            "memory",
        }

        # A waiting provider must not block other readers or retain authority.
        def while_fetching(task, change):
            Fixture.block_path = lxc_path
            Fixture.paused.clear()
            Fixture.resume.clear()
            try:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(task)
                    try:
                        assert Fixture.paused.wait(4)
                        assert guest()["data"]["id"] == i
                        change()
                        assert not pending.done()
                    finally:
                        Fixture.resume.set()
                    return pending.result(timeout=8)
            finally:
                Fixture.block_path = None

        draft = preview()
        while_fetching(
            lambda: apply(draft, 409),
            lambda: mcp("configure", **settings, options=dict(label="Lab")),
        )
        outsider = admin_agent()
        payload = dict(
            method="tools/call",
            id=4,
            params=dict(
                name="blockwart.source",
                arguments=dict(mode="preview", id=source, rev=row()["rev"]),
            ),
        )
        while_fetching(
            lambda: call("mcp", payload, outsider["token"]["value"], 401),
            lambda: api(
                "account",
                dict(
                    next(u for u in api("accounts") if u["id"] == outsider["id"]),
                    active=False,
                ),
            ),
        )
        print(
            "OK concurrent catalog read, source change during apply and disabled caller during MCP preview"
        )
        plan = mcp("preview")
        assert canary not in str(plan)
        assert {p for p, ok in hits if "/nodes/" in p} == {
            lxc_path,
            vm_path,
            cfg_base + "qemu/222/config?current=1",
        }
        guest_config[lxc_path]["unprivileged"] = 0
        apply(plan, 409)
        guest_config[lxc_path]["unprivileged"] = 1
        mcp("apply", plan=mcp("preview")["plan"])
        assert row()["unavailable"] == 1
        assert i in [x["id"] for x in api("find", {"q": "192.0.2.31"})["rows"]]
        sync = guest()["sync"]
        assert sync["label"] == "Lab" and sync["config"] == {"status": "configured"}
        f = guest()["data"]["fields"]
        for key_name, value in dict(
            privileged="false",
            nesting="true",
            keyctl="true",
            fuse="false",
            on_boot="true",
            os="debian",
            address="192.0.2.31",
            address_mode="static",
            passthrough="dev0 · /dev/dri/renderD128",
        ).items():
            assert f[key_name] == value and "fields." + key_name in sync["locked"]
        assert (
            resources(guest())["storage"]["value"] == 8 * 2**30
            and "resources.storage" not in sync["locked"]
        )
        snap = api("snapshot")["items"]

        def interfaces(owner):
            return {
                r["data"]["fields"]["slot"]: r
                for r in snap.values()
                if r["data"]["kind"] == "interface" and r["data"]["parent"] == owner
            }

        ports = interfaces(i)
        assert set(ports) == {"net0", "net1"}
        port = ports["net0"]["data"]
        assert (
            port["nic"]["untagged"] == 17
            and port["nic"]["addresses"] == ["192.0.2.31/24"]
            and port["nic"]["mac"] == "02:00:00:00:00:11"
        )
        assert (
            port["fields"]["bridge"] == "vmbr0"
            and port["fields"]["gw"] == "192.0.2.1"
            and port["fields"]["firewall"] == "true"
        )
        assert ports["net1"]["data"]["nic"]["assignment"] == "dhcp"
        assert (
            api(
                "save_object",
                dict(
                    key=key(),
                    id=port["id"],
                    rev=ports["net0"]["rev"],
                    data=dict(port, nic=dict(port["nic"], untagged=18)),
                ),
                400,
            )["error"]
            == "source_locked"
        )
        vm = snap[missing["id"]]["data"]["fields"]
        assert (
            vm["guest_agent"] == "true"
            and "0000:01:00.0 · PCIe · VGA" in vm["passthrough"]
            and "lab-device" in vm["passthrough"]
        )
        vm_port = interfaces(missing["id"])["net0"]["data"]
        assert vm_port["nic"]["tagged"] == "12,16" and vm_port["nic"]["addresses"] == [
            "2001:db8::4/64"
        ]
        assert (
            vm_port["fields"]["model"] == "virtio"
            and vm_port["fields"]["address_origin"] == "cloud-init"
        )
        scoped = api(
            "account",
            dict(
                name="Scoped-" + salt,
                role="scoped",
                kind="agent",
                grants=[dict(target=i, tree=False, level="read")],
                token=dict(label="Guest", mode="read", days=1),
            ),
        )["token"]["value"]
        subset = call("inspect", {"id": i, "sections": ["sync"]}, scoped)
        assert subset["sync"] == sync and all(
            x not in str(subset)
            for x in (host, site, secret, url, source, entry, changed["name"])
        )
        assert call("find", {"q": "2001:db8::4"}, scoped)["count"] == 0
        assert call("find", {"q": "192.0.2.31"}, scoped)["count"] == 1
        assert (
            canary
            not in str(api("history", {"audit": True}))
            + str(api("snapshot"))
            + str(api("export"))
            + (folder / api("backup")["file"]).read_text()
        )
        assert port["id"] in [r["id"] for r in api("find", {"vlan": 17})["rows"]]
        assert vm_port["id"] in [r["id"] for r in api("find", {"vlan": 16})["rows"]]
        history = call("history", {"id": i}, scoped)
        assert all(
            x not in str(history)
            for x in (source, changed["name"], entry, site, secret, url)
        )
        writer = api(
            "account",
            dict(
                name="SystemEditor-" + salt,
                role="scoped",
                kind="agent",
                grants=[dict(target=i, tree=False, level="edit")],
                token=dict(label="OS editor", mode="write", days=1),
            ),
        )
        actor = writer["token"]["value"]
        call(
            "save_object",
            dict(key=key(), id=i, rev=guest()["rev"], fields=dict(os_version="13")),
            actor,
        )
        baseline = guest()
        assert baseline["data"]["fields"]["os"] == "debian"
        assert baseline["data"]["fields"]["os_version"] == "13"
        change = dict(
            id=i, key=key(), rev=baseline["rev"], fields=dict(os="Debian GNU/Linux")
        )
        assert call("save_object", change, actor, 400)["error"] == "source_locked"
        change.update(key=key(), sync_fields={"fields.os": "manual"})
        call("save_object", change, scoped, 403)
        for path in ("compute.type", "fields.unknown"):
            assert (
                call(
                    "save_object",
                    dict(change, key=key(), sync_fields={path: "manual"}),
                    actor,
                    400,
                )["error"]
                == "source_locked"
            )
        draft = call("save_object", dict(change, preview=True), actor)["preview"]
        assert {"field": "fields.os", "sync": "manual"} in draft["effects"]
        assert guest()["sync"] == baseline["sync"] and guest()["rev"] == baseline["rev"]
        stale = preview()
        result = call(
            "mcp",
            dict(
                id=22,
                method="tools/call",
                params=dict(name="blockwart.save_object", arguments=change),
            ),
            actor,
        )["result"]
        assert not result.get("isError"), result["content"][0]["text"][:90]
        apply(stale, 409)
        call("save_object", dict(change, key=key()), actor, 409)
        manual = guest()
        assert (
            manual["sync"]["overridden"] == ["fields.os"]
            and "fields.os" not in manual["sync"]["locked"]
        )
        event = api("history", dict(id=i, field="fields.os"))[0]
        assert event["changes"]["fields.os"] == dict(
            before="debian", after="Debian GNU/Linux", sync="manual"
        )
        assert event["access"]["id"] == writer["token"]["id"] and event["at"].endswith(
            "Z"
        )
        guest_config[lxc_path]["ostype"] = "ubuntu"
        rows[1]["maxcpu"] = 6
        assert not trigger()["error"]
        edited = guest()
        assert (
            edited["data"]["fields"]["os"] == "Debian GNU/Linux"
            and resources(edited)["cpu"]["value"] == 6
        )
        assert edited["data"]["fields"]["os_version"] == "13"
        resume = dict(
            id=i, key=key(), rev=edited["rev"], sync_fields={"fields.os": "source"}
        )
        call("save_object", resume, actor)
        assert guest()["sync"]["resuming"] == ["fields.os"]
        cfg = guest_config.pop(lxc_path)
        apply(preview())
        assert (
            guest()["sync"]["resuming"] == ["fields.os"]
            and guest()["data"]["fields"]["os"] == "Debian GNU/Linux"
        )
        guest_config[lxc_path] = dict(cfg, ostype="debian")
        rows[1]["maxcpu"] = 3
        apply(preview())
        restored = guest()
        assert (
            restored["data"]["fields"]["os"] == "debian"
            and restored["data"]["fields"]["os_version"] == "13"
        )
        assert (
            not restored["sync"].get("resuming")
            and "fields.os" in restored["sync"]["locked"]
        )
        print(
            "OK scoped MCP overrides, actor and token audit, stale plan, per-field scheduled sync, recovery after missing configuration"
        )
        lxc_ips = cfg_base + "lxc/101/interfaces"
        vm_ips = cfg_base + "qemu/105/agent/network-get-interfaces"
        guest_config[lxc_ips] = [
            dict(
                name="eth1",
                inet="192.0.2.201/24",
                inet6="2001:db8::3/64",
                hwaddr="02:00:00:00:00:13",
            ),
            dict(name="lo", inet="127.0.0.1/8"),
        ]
        guest_config[vm_ips] = {
            "result": [
                {
                    "name": "ens18",
                    "hardware-address": "02:00:00:00:00:12",
                    "ip-addresses": [
                        {"ip-address": "192.0.2.205", "prefix": 24},
                        {"ip-address": canary},
                    ],
                    "statistics": canary,
                }
            ]
        }
        assert mcp("configure", **settings, options=dict(reported_ips=True))["options"][
            "reported_ips"
        ]
        apply(preview())
        assert not any(url == vm_ips for url, _ in hits)
        assert api("inspect", {"id": missing["id"]})["sync"]["reported_network"] == {
            "status": "not_running"
        }
        assert (
            guest()["data"]["fields"]["reported_addresses"]
            == "eth1 192.0.2.201/24\neth1 2001:db8::3/64"
        )
        assert (
            call("find", {"q": "192.0.2.201", "compact": True}, scoped)["rows"][0][
                "facts"
            ]["address"]
            == "192.0.2.31"
        )
        lost["status"] = "running"
        guest_config[lxc_path].update(unprivileged=0, features="nesting=0")
        assert not trigger()["error"]
        flags = guest()["data"]["fields"]
        assert flags["privileged"] == "true" and flags["nesting"] == "false"
        vm_read = api("find", {"q": "192.0.2.205", "compact": True})["rows"][0]
        assert (
            "192.0.2.205/24" in vm_read["facts"]["reported_addresses"]
            and vm_read["id"] == missing["id"]
        )
        assert canary not in str(api("snapshot"))
        mcp("configure", **settings, options=dict(network=False))
        assert (
            guest()["data"]["fields"] == flags
            and "fields.address" not in guest()["sync"]["locked"]
        )
        assert not api("inspect", {"id": port["id"]})["sync"]
        assert api("find", {"q": "192.0.2.31"})["count"] >= 1
        del guest_config[vm_ips]
        action("schedule", seconds=0)
        del guest_config[lxc_path]
        apply(preview())
        assert (
            row()["ip_unavailable"] == 1
            and api("find", {"q": "192.0.2.205"})["count"] == 1
        )
        assert (
            guest()["sync"]["config"] == {"status": "unavailable"}
            and guest()["compute"]["state"] == "running"
        )
        mcp(
            "configure",
            **settings,
            options=dict(
                show_id=False,
                show_name=False,
                network=False,
                reported_ips=False,
                features=False,
                devices=False,
                label="",
                cpu=False,
            )
        )
        assert api(
            "find", dict(exact_name=guest()["data"]["name"], select=["external_id"])
        )["rows"][0] == {"external_id": None}
        remaining = guest()["sync"]
        assert set(remaining["locked"]) == {
            "resources.memory",
            "compute.type",
            "compute.state",
        }
        assert guest()["data"]["fields"] == flags
        assert api("find", {"q": "192.0.2.201"})["count"] == 1
        assert [
            r["metric"]
            for r in guest()["compute"]["resources"]
            if r["source"] != "manual"
        ] == ["memory"]
        previous = len(hits)
        apply(preview())
        assert len(hits) == previous + 4 and guest()["sync"] == remaining
        assert mcp("disconnect", confirmed=True)["ok"]
        assert guest()["sync"] == dict(managed=False)
        assert guest()["compute"]["freshness"] == "disconnected"
        assert guest()["data"]["fields"] == flags
        local = guest()
        resources(local)["memory"]["value"] = 8 * 2**30
        api("save_object", dict(key=key(), rev=local["rev"], data=local["data"]))
        assert resources(guest())["memory"]["value"] == 8 * 2**30
        assert src("register", 400, **params)["error"] == "source_reuse"
        # Re-registering the same endpoint cannot silently adopt the old numeric IDs.
        fresh = call(
            "source",
            dict(
                cluster,
                mode="register",
                entry=own_entry(operator),
                confirm_new_source=True,
            ),
            operator,
        )
        assert fresh["id"] != source and not fresh["count"]
        new = src("preview", id=fresh["id"], rev=fresh["rev"])
        assert all(r["action"] == "new" for r in new["rows"])
        fresh = src("apply", id=fresh["id"], rev=fresh["rev"], plan=new["plan"])
        assert all(
            r["id"] != i
            for r in src("preview", id=fresh["id"], rev=fresh["rev"])["rows"]
        )
        src("disconnect", id=fresh["id"], rev=fresh["rev"], confirmed=True)
        print(
            "OK shared admin MCP, disabled binding replacement, scoped tokens, stale config, stable IDs on node move and rename, redaction, real time and freshness"
        )
        assert guest()["data"]["fields"]["summary"] == "Manual note"
        api(
            "safe",
            {"mode": "delete", "id": host, "entry": entry, "rev": 1, "confirmed": True},
        )
        print(
            "OK local TLS fixture, verified custom CA, PVE header, version, VM and LXC, preview conflicts, scheduled updates, missing and returning IDs, new guest review, errors and redaction"
        )
    finally:
        fixture.shutdown()
        fixture.server_close()
