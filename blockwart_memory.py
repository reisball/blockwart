"""Opt-in maintenance of one private workspace's Blockwart section."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.error
import subprocess
from openclaw_setup import alias, check, cli, connect, Stop

START = "<!-- blockwart:start -->"
END = "<!-- blockwart:end -->"


def private_workspace(agent):
    rows = cli("agents", "list", "--json")
    if isinstance(rows, dict):
        rows = rows["agents"]
    spaces = {
        r["id"]: Path(r["workspace"]).expanduser().resolve(strict=True) for r in rows
    }
    target = spaces.get(agent)
    check(
        target and target.is_dir() and list(spaces.values()).count(target) == 1,
        "Agent workspace missing or shared.",
    )
    return target


def replace(path, before, new):
    if new == before:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(new)
    try:
        check(
            not path.is_symlink()
            and (path.read_bytes() if path.exists() else b"") == before,
            "Concurrent memory update. Check again.",
        )
        if path.exists():
            os.replace(temp, path)
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def clean(value):
    # No free-form Markdown, endpoints, secrets, or embedded instructions.
    return (
        isinstance(value, str)
        and re.fullmatch(r"[\w.-]{1,48}", value)
        and not value.lower().startswith("bw_")
        and not re.fullmatch(r"[\d.]+", value)
    )


def refresh(folder, agent, url, token_id, pins=None, apply=False):
    key = alias(agent)
    path = folder / "MEMORY.md"
    check(not path.is_symlink(), "Refusing to edit a symbolic link.")
    raw = path.read_bytes() if path.exists() else b""
    text = raw.decode("utf8")
    nl = "\r\n" if "\r\n" in text else "\n"
    check(
        text.count(START) == text.count(END) <= 1
        and text.find(START) <= text.find(END),
        "Ambiguous memory markers.",
    )
    before, _, rest = text.partition(START)
    block, _, after = rest.partition(END)
    marker = "## Blockwart · " + agent + " · "
    if block:
        check(
            block.startswith(nl + marker),
            "Another agent owns this section.",
        )
    if pins is None:
        pins = [
            line.split(" | ")[0][2:]
            for line in block.splitlines()
            if line.startswith("- ")
        ]
    check(
        len(set(pins)) == len(pins) <= 8
        and all(clean(i) and re.fullmatch(r"[a-zA-Z0-9._-]+", i) for i in pins),
        "Use up to eight distinct short object IDs.",
    )
    if not pins:
        return {"status": "empty", "count": 0}

    def update(content):
        if apply:
            prefix = (
                before
                if block
                else before
                + ("" if not before or before.endswith(nl + nl) else nl + nl)
            )
            replace(
                path, raw, (prefix + content + (after if block else nl)).encode("utf8")
            )

    try:
        send = connect(url, "BLOCKWART_" + key.upper() + "_TOKEN", token_id)
        res = send(
            "tools/call",
            {
                "name": "blockwart.inspect",
                "arguments": {"ids": pins, "sections": ["name", "kind"]},
            },
            2,
        )
        check(not res.get("isError"), "MCP sync failed.")
        rows = json.loads(res["content"][0]["text"])["rows"]
        check(
            isinstance(rows, list)
            and all(row["id"] in pins and isinstance(row["name"], str) for row in rows),
            "Incomplete MCP response.",
        )
        allowed = {
            "site",
            "device",
            "network",
            "system",
            "host",
            "service",
            "component",
        }
        entries = {r["id"]: r for r in rows if r["kind"] in allowed}
    except (OSError, ValueError, TypeError, KeyError, IndexError, Stop) as err:
        if block:
            if isinstance(err, urllib.error.HTTPError) and err.code in (401, 403):
                update("")
            else:
                update(
                    START
                    + re.sub(
                        r"(?m)^(## Blockwart · [^\r\n]+?)(?: · STALE)?\r?$",
                        r"\1 · STALE",
                        block,
                        count=1,
                    )
                    + END
                )
        raise Stop("Sync failed. Check permissions and connectivity.")
    date = datetime.now(timezone.utc).date().isoformat()
    lines = [START, marker + date + " UTC"]
    for i in pins:
        if i not in entries:
            continue
        row = entries[i]
        name = row["name"] if clean(row["name"]) else "–"
        lines.append("- " + i + " | " + name + " | " + row["kind"])
    lines.append(END)
    update(nl.join(lines) if entries else "")
    return {
        "status": "synced" if apply else "preview",
        "count": len(entries),
        "removed": len(pins) - len(entries),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--token-id", required=True)
    parser.add_argument(
        "--pin",
        action="append",
        dest="pins",
        help="Repeat this option for multiple IDs. Replaces the selection.",
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = refresh(private_workspace(args.agent), **vars(args))
        print(json.dumps(result))
    except Stop as e:
        sys.exit(str(e))
    except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
        sys.exit("Check private workspace and file permissions.")
