"""Exercise the actual CLI in a new disposable profile. No gateway or live data."""

import os, sys, uuid, subprocess, json, shutil, urllib.request
from pathlib import Path

assert __debug__
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "agents"))
import openclaw_setup as oc

folder = root / "test-runtime" / os.environ.get("BW_TEST_COPY", "Setup Probe 10")
assert folder.resolve().parent == root / "test-runtime"
port = (folder / "Port.txt").read_text()
assert port in ("39748", "39754", "39755", "39756", "39757", "39872")
modules = root / "test-runtime/oc-cli/node_modules"
entry = modules / "openclaw/openclaw.mjs"
node = modules / "node-win-x64/bin/node.exe"
assert node.is_file() and entry.is_file()
home = root / "test-runtime" / ("oc-" + uuid.uuid4().hex)
home.mkdir()
config = home / "openclaw.json"
for k in list(os.environ):
    if k.startswith(("OPENCLAW_", "BLOCKWART_")):
        del os.environ[k]
for k in (
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
    "TMP",
    "TEMP",
    "OPENCLAW_HOME",
    "OPENCLAW_STATE_DIR",
):
    os.environ[k] = str(home)
os.environ.update(
    OPENCLAW_GATEWAY_PORT="52786",
    OPENCLAW_NO_RESPAWN="1",
    OPENCLAW_CONFIG_PATH=str(config),
    OPENCLAW_DISABLE_BONJOUR="1",
    PATH=os.pathsep.join([str(node.parent), str(modules / ".bin"), os.environ["PATH"]]),
)
assert Path(shutil.which("openclaw")).resolve().parent == modules / ".bin"
config.write_text(
    json.dumps(
        {
            "gateway": {"mode": "local", "port": 52786},
            "agents": {
                "ownership": "explicit",
                "entries": {"nova": {}, "luna": {"tools": {"deny": ["example__*"]}}},
            },
        }
    ),
    encoding="utf-8",
)
client = urllib.request.build_opener(urllib.request.ProxyHandler({}), oc.NoRedirect())
url = f"http://127.0.0.1:{port}/mcp"


def api(op, body, token=""):
    req = urllib.request.Request(
        url[:-3] + "api/" + op,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
        },
    )
    with client.open(req, timeout=10) as res:
        return json.load(res)


master = api("login", {"name": "TestMaster", "password": "Fixture-MCP-test-000001"})[
    "session"
]


def grant(name, role):
    account = api(
        "account",
        {
            "kind": "agent",
            "active": True,
            "role": role,
            "name": name + "-" + uuid.uuid4().hex[:6],
            "token": {
                "label": "test",
                "mode": "read" if role == "reader" else "write",
                "days": 1,
            },
        },
        master,
    )
    tok = account["token"]
    os.environ["BLOCKWART_BW_" + name.upper() + "_TOKEN"] = tok["value"]
    return tok


tokens = {"nova": grant("nova", "reader"), "luna": grant("luna", "editor")}
print(
    "Real CLI",
    subprocess.run(
        [str(node), str(entry), "--version"], capture_output=True, check=True, text=True
    ).stdout.strip()[-45:],
    flush=True,
)
saved = config.read_bytes()
report = oc.configure()
assert [item["id"] for item in report["agents"]] == ["luna", "nova"]
assert oc.configure("nova", url, tokens["nova"]["id"])["status"] == "preview"
assert config.read_bytes() == saved
print("OK discovery and preview", flush=True)
for name, tok in tokens.items():
    plan = oc.configure(name, url, tok["id"], True)
    assert plan["toolCount"] == {"nova": 4, "luna": 8}[name]
    assert not plan["changed"] and plan["status"] == "preview"
    # Only this disposable test profile applies the preview.
    for command in plan["commands"]:
        assert command[:3] == ["openclaw", "config", "set"] and command[3].startswith(
            ("mcp.servers.bw_", "agents.entries.")
        )
        oc.cli(*command[1:], output=False)
    assert not any(t["value"] in config.read_text("utf8") for t in tokens.values())
    print(name, plan["status"], plan["toolCount"], flush=True)
    again = oc.configure(name, url, tok["id"], True)
    assert not again["changed"] and again["status"] == "registered"
    server = "bw_" + name
    reply = oc.cli("mcp", "probe", server, "--json")
    assert len(reply["tools"]) == plan["toolCount"] and all(
        n.startswith(server + "__") for n in reply["tools"]
    )
    print("OK OpenClaw probe", server, len(reply["tools"]), flush=True)
    assert (
        api("mcp_status", {"id": tok["id"]}, master)["last"]["method"] == "tools/list"
    )
data = json.loads(config.read_text(encoding="utf8"))
entries = data["agents"]["entries"]
assert entries["nova"]["tools"]["deny"] == ["bw_luna__*"]
assert entries["luna"]["tools"]["deny"] == ["example__*", "bw_nova__*"]
print(
    "OK independent identities, preserved deny rules, existing server skipped. No running chat sessions."
)
