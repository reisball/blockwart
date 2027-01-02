"""Only use with a disposable installation in an isolated test folder. No actual gateway."""

import sys, json, os, asyncio, uuid, urllib.request, urllib.error
from pathlib import Path

assert __debug__
root = Path(__file__).resolve().parents[1]
# This package's legacy stdio launcher is also named mcp.py.
sys.path.insert(0, str(root / "test-runtime/sdk-mcp"))
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from httpx import AsyncClient

sys.path.append(str(root / "agents"))
import openclaw_setup as oc

copy = os.environ.get("BW_TEST_COPY", "Setup Probe 10")
assert copy.startswith("Setup Probe ") and copy.removeprefix("Setup Probe ").isdigit()
folder = root / "test-runtime" / copy
port = (folder / "Port.txt").read_text()
assert port in ("39748", "39754", "39755", "39756", "39757", "39872")
url = f"http://127.0.0.1:{port}/mcp"
headers = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}
client = urllib.request.build_opener(urllib.request.ProxyHandler({}), oc.NoRedirect())


def req(path, data, auth="", expected=200, **extra):
    r = urllib.request.Request(
        url[:-3] + path,
        data=json.dumps(data).encode() if data is not None else None,
        headers={**headers, "Authorization": "Bearer " + auth, **extra},
    )
    try:
        resp = client.open(r, timeout=8)
    except urllib.error.HTTPError as ex:
        resp = ex
    assert resp.status == expected, (path, resp.status, expected)
    if expected == 200:
        return json.load(resp)


def api(op, data={}, auth="", expected=200):
    return req("api/" + op, data, auth, expected)


login = {"name": "TestMaster", "password": "Fixture-MCP-test-000001"}
if api("status")["setup"]:
    login["setup"] = (folder / "runtime/setup.key").read_text()
admin = api("login", login)["session"]


def create(name):
    return api(
        "account",
        {
            "kind": "agent",
            "active": True,
            "role": "reader",
            "name": name + "-" + uuid.uuid4().hex[:6],
            "token": {"label": "test", "mode": "read", "days": 1},
        },
        admin,
    )


access = create("nova")
agent = access["token"]
token = agent["value"]
other = create("peer")["token"]
body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
req("mcp", None, token, 405)
for bad in ["", admin, "bw_denied"]:
    req("mcp", body, bad, 401)
req("mcp", body, token, 403, Origin="https://invalid.example")
req("mcp", body, token, 406, Accept="text/event-stream")
req("mcp", body, token, 400, **{"MCP-Protocol-Version": "bad"})
req("mcp", [body], token, 400)
req("mcp", {"method": "tools/call", "jsonrpc": "2.0"}, token, 400)
req("mcp", {"method": "notifications/cancelled", "jsonrpc": "2.0"}, token, 202)
assert req("mcp", {**body, "method": "not-found"}, token)["error"]["code"] == -32601
assert (
    req(
        "mcp",
        {
            **body,
            "method": "tools/call",
            "params": {"name": "blockwart.accounts", "arguments": {}},
        },
        token,
    )["error"]["code"]
    == -32602
)


def last(t):
    return api("mcp_status", {"id": t["id"]}, admin)["last"]


api("mcp_status", {"id": agent["id"]}, token, 403)
env = "BLOCKWART_BW_NOVA_TOKEN"
os.environ[env] = token
assert oc.verify(url, env, agent["id"]) == 4
try:
    oc.verify(url, env, other["id"])
except oc.Stop:
    pass
else:
    raise AssertionError("crossed token")
assert last(agent) is None


async def sdk():
    async with AsyncClient(
        headers={"Authorization": "Bearer " + token}, trust_env=False
    ) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                intro = await session.initialize()
                assert intro.serverInfo.name == "blockwart-local"
                tools = await session.list_tools()
                assert {x.name for x in tools.tools} == {
                    "blockwart.find",
                    "blockwart.inspect",
                    "blockwart.trace",
                    "blockwart.history",
                }
                assert last(agent)["method"] == "tools/list"
                result = await session.call_tool(
                    "blockwart.find", {"q": "synthetic-nothing"}
                )
                assert (
                    not result.isError
                    and len(result.content) == 1
                    and not result.structuredContent
                )
                assert json.loads(result.content[0].text)["rows"] == []
                assert last(agent)["method"] == "tools/call" and last(other) is None
                print(
                    "SDK",
                    intro.protocolVersion,
                    "OK initialize, list, find and independent client status",
                )


asyncio.run(sdk())
api("token", {"id": access["id"], "old": agent["id"], "revoke": True}, admin)
req("mcp", body, token, 401)
api("mcp_status", {"id": agent["id"]}, admin, 404)
print(
    "OK rejected session, origin, accept, protocol, invalid notification, forbidden tool, wrong identity and revoked token"
)
