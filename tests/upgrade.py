"""Exercise an old, untyped catalog in a disposable store while its HTTPS fixture is alive."""

import json, os, subprocess, time, uuid
from pathlib import Path
import flow
from flow import call, password, folder


def check(api, source, guest, secret):
    store = folder / ("upgrade-" + uuid.uuid4().hex)
    prior = json.loads((folder / api("backup")["file"]).read_text())
    src = prior["sources"][source]
    ids = src["managed"]
    for field in ("samples", "node_hosts", "binding", "review", "options"):
        src.pop(field, None)
    for k, i in ids.items():
        d = prior["items"][i]["data"]
        d.pop("compute", None)
        d["fields"].update(
            pve_id=k,
            pve_name="Legacy",
            pve_status="stopped",
            pve_cpu="4",
            pve_ram="4 GiB",
            pve_disk="8 GiB",
        )
        d["fields"]["role"] = "Custom worker" if i == guest else k.split("/")[0]
    for event in prior["events"]:
        if event["target"] in ids.values() and event["action"] in ("update", "create"):
            event["detail"].pop("compute", None)
    prior.pop("disconnected", None)
    prior.pop("last_samples", None)
    # A legacy human-maintained ambiguity must survive unrelated source changes.
    for n, h in enumerate(["metal-b", "metal-c"]):
        edge = f"old-link-{n}"
        prior["edges"][edge] = {
            **prior["edges"]["place-lab-chat"],
            "id": edge,
            "kind": "runs_on",
            "from": "lab-custom",
            "to": h,
        }
    path = folder / "synthetic-old.json"
    path.write_text(json.dumps(prior))
    exe = "./bin/blockwart-mcp"
    env = dict(os.environ, BW_PORT="39746", BW_DIR=str(store))
    subprocess.run([exe, str(path)], check=True, env=env)
    before = flow.base
    try:
        flow.base = "http://127.0.0.1:39746/api/"
        for run in range(2):
            proc = subprocess.Popen([exe], env=env)
            try:
                for _ in range(100):
                    assert proc.poll() is None
                    try:
                        call("status")
                        break
                    except OSError:
                        time.sleep(0.15)
                token = call("login", {"name": "Admin", "password": password})[
                    "session"
                ]

                def action(op, args={}, http=200):
                    return call(op, args, token, http)

                def view(i):
                    return action("inspect", dict(id=i))

                def row():
                    return next(
                        s
                        for s in action("source", {"mode": "list"})["sources"]
                        if s["id"] == source
                    )

                def sync(mode, http=200, **kw):
                    return action(
                        "source",
                        dict(id=source, mode=mode, rev=row()["rev"], **kw),
                        http,
                    )

                assert view("lab-custom")["compute"]["placement"] == "ambiguous"
                assert view("lab-custom")["compute"]["type"] == "unknown"
                assert view(guest)["data"]["fields"]["role"] == "Custom worker"
                assert view(guest)["data"]["fields"]["summary"] == "Manual note"
                action(
                    "safe", dict(mode="unlock", passphrase="only-for-isolated-fixtures")
                )
                if not run:
                    assert view(guest)["compute"]["type"] == "unknown"
                    plan = sync("preview")
                    assert {r["action"] for r in plan["rows"]} == {"classify"}
                    assert secret not in str(plan)
                    action(
                        "save_object",
                        dict(
                            key=uuid.uuid4().hex,
                            id=guest,
                            rev=view(guest)["rev"],
                            fields={"manual": "kept"},
                        ),
                    )
                    sync("apply", 409, plan=plan["plan"])
                    assert all(
                        view(i)["compute"]["type"] == "unknown" for i in ids.values()
                    )
                    sync("apply", plan=sync("preview")["plan"])
                    revs = {i: view(i)["rev"] for i in ids.values()}
                    for _ in range(2):
                        plan = sync("preview")
                        assert all(r["action"] == "same" for r in plan["rows"])
                        sync("apply", plan=plan["plan"])
                assert revs == {i: view(i)["rev"] for i in ids.values()}
                assert view(guest)["data"]["fields"]["manual"] == "kept"
                assert not any(
                    k.startswith("pve_") for k in view(guest)["data"]["fields"]
                )
                assert view(guest)["sync"]["external_id"] == "lxc/101"
                assert view(guest)["compute"]["type"] == "system_container"
                assert view(ids["node/cluster-a"])["compute"]["type"] == "platform"
                assert view(ids["qemu/105"])["compute"]["type"] == "vm"
                assert view("lab-web")["data"]["kind"] == "service"
                copied = json.loads((store / action("backup")["file"]).read_text())
                assert (
                    copied["references"] == prior["references"]
                    and copied["edges"] == prior["edges"]
                )
                assert (
                    copied["safe"] == prior["safe"]
                    and copied["users"] == prior["users"]
                )
                assert copied["sources"][source]["managed"] == ids
                assert copied["sources"][source]["entry"] == src["entry"]
                assert set(copied["items"]) == set(prior["items"])
                assert copied["events"][: len(prior["events"])] == prior["events"]
            finally:
                proc.terminate()
                proc.wait(timeout=12)
    finally:
        flow.base = before
    print(
        "OK legacy preview, stale plan, classify, no ID churn, ambiguous placement, manual notes, grants, safe, references, history and reopen"
    )
