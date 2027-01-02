"""Local status and optional token capability test. Does not read the user's catalog."""

import json, os, urllib.request, urllib.error, sys
from pathlib import Path

cfg = Path(__file__).with_name("Port.txt")
port = int(
    os.environ.get("BW_PORT") or (cfg.read_text("ascii") if cfg.is_file() else "39741")
)
base = f"http://127.0.0.1:{port}/"


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


client = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly())


def post(name, data, token=""):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-Blockwart-Check": "agentcheck",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        base + (name if name == "mcp" else "api/" + name),
        data=json.dumps(data).encode(),
        headers=headers,
    )
    with client.open(req, timeout=5) as response:
        return json.load(response)


try:
    status = post("status", {})
    out = {"url": base, "ready": status["ready"], "setup": status["setup"]}
    out["connection"] = post("connection", {})
    token = os.environ.get("BLOCKWART_TOKEN", "")
    if status["setup"]:
        out["next"] = (
            "Use the current setup.key privately on the server (BW_DIR or runtime, /var/lib/blockwart for the system service). A pre-setup restart replaces it. Setup removes it. On Windows Start.cmd opens it."
        )
    elif not token:
        out["next"] = (
            "Connect the MCP client using BLOCKWART_TOKEN from protected storage."
        )
    else:
        reply = post(
            "mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            token,
        )
        names = [x["name"].removeprefix("blockwart.") for x in reply["result"]["tools"]]
        out.update(
            tools=names,
            proxmox_admin="source" in names,
            can_import="import" in names,
            safe_enabled="safe" in names,
        )
    print(json.dumps(out, ensure_ascii=True))
except urllib.error.HTTPError as error:
    sys.exit("HTTP " + str(error.code) + " - check local port and permissions.")
except (OSError, ValueError, KeyError):
    sys.exit(
        "Invalid response from "
        + base
        + " - check the service or run-local.sh, Windows Start.cmd and the port."
    )
