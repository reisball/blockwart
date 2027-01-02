from flow import call, password
import json, uuid, sys, os, subprocess
from pathlib import Path

assert __debug__
admin = call("login", {"name": "Admin", "password": password})["session"]
name = "Human" + uuid.uuid4().hex[:6]
human = {
    "name": name,
    "kind": "human",
    "role": "reader",
    "password": "Human-test-only-0001",
    "active": True,
}
user = call("account", human, admin)
session = call("login", human)["session"]
assert len(call("snapshot", token=session)["items"]) >= 16
call("accounts", token=session, status=403)
call(
    "save_object",
    {"data": {"kind": "host", "name": "Other"}, "key": "abc"},
    session,
    403,
)
tok = call(
    "token", {"id": user["id"], "mode": "read", "days": 1, "label": "stdio"}, admin
)["value"]
messages = [
    {"method": "initialize", "params": {"protocolVersion": "2025-06-18"}, "id": 1},
    {"method": "notifications/initialized"},
    {"method": "tools/list", "id": 2},
    {
        "method": "tools/call",
        "id": 3,
        "params": {"name": "blockwart.inspect", "arguments": {"id": "photos"}},
    },
]
result = subprocess.run(
    [sys.executable, "agents/mcp.py"],
    env={
        **os.environ,
        "BW_PORT": os.environ.get("BW_TEST_PORT","39742"),
        "BLOCKWART_TOKEN": tok,
    },
    input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages),
    text=True,
    capture_output=True,
    check=True,
)
responses = [json.loads(line) for line in result.stdout.splitlines()]
assert len(responses) == 3 and len(responses[1]["result"]["tools"]) == 4
assert json.loads(responses[2]["result"]["content"][0]["text"])["data"]["name"] == "Fotodienst"
assert tok not in result.stdout + result.stderr
changes = {**human, **user, "password": "", "role": "scoped"}
call("account", changes, admin)
assert call("snapshot", token=session)["items"] == {}
assert call("snapshot", token=tok)["items"] == {}
call("account", dict(changes, active=False, rev=2), admin)
for t in [session, tok]:
    call("snapshot", token=t, status=401)
call("login", human, status=401)
print(
    "OK human login, read-only, real stdio client, rights change, disabled login + session + token"
)
