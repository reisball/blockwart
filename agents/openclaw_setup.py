"""Read-only OpenClaw discovery, MCP configuration preview and optional probe."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit


class Stop(Exception):
    pass


def check(ok, message):
    if not ok:
        raise Stop(message)


def cli(*args, output=True):
    exe = shutil.which("openclaw")
    check(exe, "OpenClaw CLI missing. Run on the gateway in the selected profile.")
    cmd = [exe]
    if exe.lower().endswith((".cmd", ".bat", ".ps1")):
        # Never pass JSON or variable references through a command interpreter.
        entry = Path(exe).parent / "node_modules" / "openclaw" / "openclaw.mjs"
        if Path(exe).parent.name == ".bin":
            entry = Path(exe).parent.parent / "openclaw" / "openclaw.mjs"
        check(
            entry.is_file() and shutil.which("node"),
            "An OpenClaw executable or npm installation is required.",
        )
        cmd = [shutil.which("node"), str(entry)]
    result = subprocess.run(
        [*cmd, *args],
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=40,
    )
    check(
        result.returncode == 0,
        "OpenClaw "
        + " ".join(args[:2])
        + " failed. Check profile, version and current state before retrying.",
    )
    if output:
        return json.loads(result.stdout)


def alias(agent):
    check(
        isinstance(agent, str)
        and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", agent)
        and agent not in {"constructor", "prototype"},
        "Unknown agent ID format. Review manually.",
    )
    return "bw_" + agent.replace("_", "_u").replace("-", "_h")


def inventory(run):
    rows = run("agents", "list", "--json")
    if isinstance(rows, dict):
        rows = rows["agents"]
    ids = sorted(r["id"] for r in rows)
    check(ids and len(set(ids)) == len(ids), "Missing or ambiguous agents.")
    servers = run("mcp", "status", "--json")["servers"]
    names = {row["name"].lower(): row for row in servers}
    check(len(names) == len(servers), "Ambiguous server names.")
    known = {alias(agent) for agent in ids}
    other = any(
        n not in known
        and (
            n.startswith("bw_")
            or "blockwart" in n
            or "blockwart" in str(row.get("launch", "")).lower()
        )
        for n, row in names.items()
    )
    items = []
    for agent in ids:
        name = alias(agent)
        status = "missing"
        if name in names:
            status = "registered" if names[name].get("enabled") is True else "disabled"
        items.append({"id": agent, "status": status})
    # Never export config files, other server names, headers, paths or secret values.
    return {"format": "blockwart-openclaw-1", "agents": items, "review": other}


def endpoint(url):
    check(
        re.fullmatch(r"https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?/mcp", url),
        "Use an MCP URL without credentials, parameters or fragments.",
    )
    p = urlsplit(url)
    check(
        p.port != 0 and (p.scheme == "https" or p.hostname == "127.0.0.1"),
        "HTTPS is required outside 127.0.0.1.",
    )
    return url


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def connect(url, env, token_id):
    endpoint(url)
    secret = os.environ.get(env, "")
    check(
        re.fullmatch("bw_[0-9a-f]{64}", secret),
        "Missing or invalid protected environment variable — " + env,
    )
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "Authorization": "Bearer " + secret,
        "X-Blockwart-Check": "gateway",
    }

    def send(method, params, n=None):
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        if n is not None:
            msg["id"] = n
        req = urllib.request.Request(
            url, data=json.dumps(msg).encode(), headers=headers
        )
        with client.open(req, timeout=8) as response:
            if n is None:
                check(response.status == 202, "Missing MCP acknowledgement.")
                return
            result = json.load(response)
            check(result["id"] == n and "result" in result, "MCP check failed.")
            return result["result"]

    result = send(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "blockwart-setup", "version": "1"},
        },
        1,
    )
    check(
        result["serverInfo"]["name"] == "blockwart-local"
        and result["_meta"]["blockwart/tokenId"] == token_id,
        "Server or token identity mismatch. No changes applied.",
    )
    headers["MCP-Protocol-Version"] = result["protocolVersion"]
    send("notifications/initialized", {})
    return send


def verify(url, env, token_id):
    send = connect(url, env, token_id)
    tools = send("tools/list", {}, 2)["tools"]
    check(any(t["name"] == "blockwart.find" for t in tools), "Missing tool catalog.")
    return len(tools)


def restrictions(run, agents, target):
    # OpenClaw exposes registered MCP servers globally. Add per-agent denials
    # first, preserving any existing restrictions. Never broaden permissions.
    if len(agents) == 1:
        return []
    entries = run("config", "get", "agents.entries", "--json")
    check(
        isinstance(entries, dict) and set(entries) == {a["id"] for a in agents},
        "Agent and profile mismatch. Review the assignment manually.",
    )
    changes = []
    for a in agents:
        agent = a["id"]
        tools = entries[agent].get("tools", {})
        old = tools.get("deny", [])
        check(
            isinstance(old, list) and all(isinstance(v, str) for v in old),
            "Unrecognized tool permissions.",
        )
        required = [
            alias(other["id"]) + "__*"
            for other in agents
            if other["id"] != agent
            and (other["id"] == target or other["status"] != "missing")
        ]
        add = [item for item in required if item not in old]
        if add:
            changes.append(
                (
                    "agents.entries." + agent + ".tools.deny",
                    old if "deny" in tools else None,
                    old + add,
                )
            )
    return changes


def configure(agent=None, url=None, token_id=None, test=False, run=cli, probe=verify):
    report = inventory(run)
    if not agent:
        check(not test, "Select a single agent.")
        return report
    server = alias(agent)
    env = "BLOCKWART_" + server.upper() + "_TOKEN"
    row = next((x for x in report["agents"] if x["id"] == agent), None)
    check(row, "Target agent missing from profile.")
    if row["status"] != "missing":
        return {
            "agent": agent,
            "server": server,
            "status": row["status"],
            "changed": False,
            "next": "Review existing registration, permissions and token. No changes applied.",
        }
    check(
        not report["review"],
        "Another Blockwart entry exists. Check the assignment first.",
    )
    check(
        url and token_id and re.fullmatch("[0-9a-f]{24}", token_id),
        "Provide the MCP URL and public token ID from setup.",
    )
    endpoint(url)
    plan = restrictions(run, report["agents"], agent)
    conf = {
        "transport": "streamable-http",
        "url": url,
        "headers": {"Authorization": "Bearer $" + "{" + env + "}"},
    }
    plan.append(("mcp.servers." + server, None, conf))
    info = {
        "agent": agent,
        "server": server,
        "url": url,
        "env": env,
        "changed": False,
        "writes": [path for path, _, _ in plan],
    }
    if test:
        info["toolCount"] = probe(url, env, token_id)
    # Display argument arrays, never interpolate values via a shell.
    commands = []
    for path, old, value in plan:
        when = (
            ["--expect-current-absent"]
            if old is None
            else ["--expect-current-json", json.dumps(old)]
        )
        commands.append(
            [
                "openclaw",
                "config",
                "set",
                path,
                json.dumps(value),
                "--strict-json",
                *when,
            ]
        )
    return {**info, "status": "preview", "commands": commands}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--agent")
    p.add_argument("--url")
    p.add_argument(
        "--token-id", help="Use the public ID only. Never pass the token value."
    )
    p.add_argument(
        "--test",
        action="store_true",
        help="Test MCP access without changing OpenClaw configuration",
    )
    try:
        print(json.dumps(configure(**vars(p.parse_args())), ensure_ascii=True))
    except Stop as e:
        sys.exit(str(e))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.TimeoutExpired,
    ):
        sys.exit(
            "Check interrupted. Verify OpenClaw version, profile, token, MCP URL and existing settings locally."
        )
