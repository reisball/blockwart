"""Remote transport tests use disposable principals and the real v1 routes."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from blockwart.config import Settings
from blockwart.domain.auth import CatalogRole
from blockwart.main import create_app
from blockwart.mcp.server import TOOLS, call_tool
from blockwart.models import CatalogObject, Principal, ServiceToken
from blockwart.services.identity import create_service_account, issue_service_token, utc_now


@pytest.fixture
def remote(alembic_database):
    db = alembic_database
    with db.sessions.begin() as s:
        viewer = create_service_account(
            s, login="remote.viewer", display_name="Viewer", catalog_role=CatalogRole.CATALOG_VIEWER
        )
        other = create_service_account(s, login="remote.other", display_name="Other")
        tokens = [
            issue_service_token(s, principal_id=p.id, name=a, audience=a)
            for p, a in [(viewer, "mcp"), (other, "mcp"), (viewer, "api")]
        ]
        s.add(
            CatalogObject(
                id="demo",
                kind="host",
                status="active",
                lifecycle="active",
                health="unknown",
                label="Demo host",
                data_json='{"schema_version":1}',
            )
        )
    app = create_app(Settings(mcp_http_host="testserver", database_url=db.database_url))
    with TestClient(app) as client:
        yield client, db.sessions, viewer.id, tokens


def rpc(client, token, method="tools/list", params=None, **headers):
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(
        "/mcp",
        headers={"Accept": "application/json, text/event-stream", **auth, **headers},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def tool(client, token, name, **args):
    response = rpc(client, token, "tools/call", {"name": "blockwart." + name, "arguments": args})
    assert response.status_code == 200
    return response.json()["result"]


def test_transport(remote):
    client, _, _, (viewer, _, api) = remote
    for invalid in [None, "invalid"]:
        assert rpc(client, invalid).status_code == 401
    assert rpc(client, api.value).status_code == 403
    assert rpc(client, viewer.value, Origin="https://other.invalid").status_code == 403
    assert rpc(client, viewer.value, Host="other.invalid").status_code == 421
    assert rpc(client, viewer.value, **{"Mcp-Session-Id": "foreign"}).status_code == 404
    assert rpc(client, viewer.value, **{"MCP-Protocol-Version": "bad"}).status_code == 400
    assert rpc(client, viewer.value, params={"pad": "a" * 1048576}).status_code == 413
    init = rpc(
        client,
        viewer.value,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "example", "version": "1"},
        },
    )
    assert init.json()["result"]["protocolVersion"] == "2025-11-25"
    assert "mcp-session-id" not in init.headers
    assert "no-store" in init.headers["cache-control"]
    names = rpc(client, viewer.value).json()["result"]["tools"]
    assert [t["name"] for t in names] == [t["name"] for t in TOOLS]
    assert [t["inputSchema"] for t in names] == [t["inputSchema"] for t in TOOLS]
    assert client.get("/mcp").status_code == 405


def test_viewer(remote):
    client, sessions, viewer_id, (viewer, other, _) = remote

    def read(token):
        return tool(client, token.value, "get_object_context", object_id="demo")

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(read, [viewer, other, viewer, other]))
    assert [not r["isError"] for r in results] == [True, False, True, False]
    assert "Demo host" in str(results[0]) and "Demo host" not in str(results[1])
    with sessions.begin() as s:
        s.get(Principal, viewer_id).catalog_role = None
    assert read(viewer)["isError"]
    with sessions.begin() as s:
        s.get(Principal, viewer_id).catalog_role = CatalogRole.CATALOG_VIEWER
    assert not read(viewer)["isError"]


@pytest.mark.parametrize("column", ["expires_at", "revoked_at"])
def test_token_changes(remote, column, caplog):
    client, sessions, _, (viewer, _, _) = remote
    assert rpc(client, viewer.value).status_code == 200
    with sessions.begin() as s:
        setattr(s.get(ServiceToken, viewer.token_id), column, utc_now() - timedelta(seconds=5))
    assert rpc(client, viewer.value).status_code == 401
    assert viewer.value not in caplog.text


def seed_workspace(client, sessions):
    with sessions.begin() as s:
        owner = create_service_account(
            s, login="remote.owner", display_name="Owner", catalog_role=CatalogRole.CATALOG_OWNER
        )
        token = issue_service_token(s, principal_id=owner.id, name="owner", audience="mcp")
    project = {
        "id": "future",
        "kind": "project",
        "label": "Future project",
        "data": {"schema_version": 1, "category": "implementation", "project_status": "planned"},
    }
    created = tool(
        client, token.value, "create_root", object=project, idempotency_key="new-project-00001"
    )
    assert not created["isError"], created
    record = tool(
        client,
        token.value,
        "save_project_record",
        object_id="future",
        record={"kind": "page", "title": "Read me", "body": "Workspace proof"},
        if_match=json.loads(created["content"][0]["text"])["etag"],
        idempotency_key="new-page-00000001",
    )
    assert not record["isError"], record
    return project


def test_future_workspace_and_write_boundaries(remote):
    client, sessions, _, (viewer, other, _) = remote
    assert not tool(client, viewer.value, "list_projects")["isError"]
    project = seed_workspace(client, sessions)
    assert "Future project" in str(tool(client, viewer.value, "list_projects"))
    page = tool(client, viewer.value, "list_project_records", object_id="future", kind="page")
    assert "Workspace proof" in str(page)
    assert "Workspace proof" not in str(
        tool(client, other.value, "list_project_records", object_id="future", kind="page")
    )
    for name, args in [
        (
            "create_root",
            dict(object={**project, "id": "forbidden"}, idempotency_key="no-project-0000001"),
        ),
        (
            "add_comment",
            dict(object_id="demo", body="Not permitted", idempotency_key="no-comment-0000001"),
        ),
    ]:
        denied = tool(client, viewer.value, name, **args)
        assert denied["isError"] and "forbidden" in str(denied), denied
    with sessions.begin() as s:
        assert s.get(CatalogObject, "forbidden") is None
        s.add(
            CatalogObject(
                id="reference",
                kind="credential_reference",
                label="Visible metadata",
                status="active",
                data_json=json.dumps(
                    {
                        "schema_version": 1,
                        "provider": "infisical",
                        "reference": {"path": "/private/marker"},
                    }
                ),
            )
        )
    meta = tool(client, viewer.value, "get_object_context", object_id="reference")
    assert "Visible metadata" in str(meta) and "/private/marker" not in str(meta)
    assert tool(client, viewer.value, "credential_safe", object_id="reference", action="read")[
        "isError"
    ]


def test_disabled_by_default(alembic_database):
    app = create_app(Settings(database_url=alembic_database.database_url, mcp_http_host=""))
    with TestClient(app) as client:
        assert rpc(client, None).status_code == 404


@pytest.fixture
def loopback(remote):
    """Run a separate HTTP server on an ephemeral loopback port and the disposable DB."""
    import socket
    import threading
    import time

    import uvicorn

    client, sessions, _, (viewer, _, _) = remote
    seed_workspace(client, sessions)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        host = f"127.0.0.1:{sock.getsockname()[1]}"
        app = create_app(
            Settings(mcp_http_host=host, database_url=client.app.state.settings.database_url)
        )
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False, ws="none"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert worker.is_alive() and time.monotonic() < deadline
                time.sleep(0.01)
            yield f"http://{host}/mcp", viewer.value
        finally:
            server.should_exit = True
            worker.join(timeout=10)
            assert not worker.is_alive()


def test_streamable_client(loopback):
    import asyncio

    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    url, token = loopback

    async def smoke():
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, trust_env=False
        ) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, get_id):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    assert get_id() is None
                    assert len((await session.list_tools()).tools) == len(TOOLS)
                    for name, args, expect in [
                        ("get_object_context", {"object_id": "demo"}, "Demo host"),
                        (
                            "list_project_records",
                            {"object_id": "future", "kind": "page"},
                            "Workspace proof",
                        ),
                    ]:
                        result = await session.call_tool(f"blockwart.{name}", args)
                        assert not result.isError and expect in result.content[0].text

    asyncio.run(asyncio.wait_for(smoke(), timeout=30))


def _snapshot(sessions):
    # Tuple versions detect even a timestamp update restored to its former value.
    with sessions() as session:
        return {
            table: session.execute(text(f'SELECT ctid, xmin FROM "{table}" ORDER BY ctid')).all()
            for table in inspect(session.get_bind()).get_table_names()
        }


@pytest.mark.parametrize("operation", ["update", "rename"])
def test_http_object_preview_is_read_only_like_stdio(remote, operation):
    client, sessions, _, (viewer, _, _) = remote
    with sessions.begin() as s:
        owner = create_service_account(
            s, login="remote.writer", display_name="Owner", catalog_role=CatalogRole.CATALOG_OWNER
        )
        writer = issue_service_token(s, principal_id=owner.id, name="writer", audience="mcp")
    current = tool(client, viewer.value, "get_object_context", object_id="demo")
    etag = json.loads(current["content"][0]["text"])["objects"][0]["etag"]
    args = {"object_id": "demo", "if_match": etag}
    if operation == "update":
        args["object"] = {
            "id": "demo", "kind": "host", "label": "New host", "data": {"schema_version": 1}
        }
    else:
        args["new_label"] = "New host"
    name = f"preview_object_{operation}"

    def request(method, path, body, headers):
        response = client.request(
            method, path, json=body, headers={**headers, "Authorization": f"Bearer {writer.value}"}
        )
        assert response.status_code == 200
        return response.json()

    before = _snapshot(sessions)
    stdio = call_tool(f"blockwart.{name}", args, requester=request)
    assert not stdio["isError"]
    assert _snapshot(sessions) == before
    preview = tool(client, writer.value, name, **args)
    assert not preview["isError"]
    projected = json.loads(preview["content"][0]["text"])
    assert projected == json.loads(stdio["content"][0]["text"])
    assert projected["changed"]
    assert _snapshot(sessions) == before

    mutation = tool(client, writer.value, f"{operation}_object", **args)
    assert not mutation["isError"]
    with sessions() as s:
        assert s.get(ServiceToken, writer.token_id).last_used_at is not None
        assert s.get(CatalogObject, "demo").label == "New host"


def test_http_environment_update_respects_object_permissions(remote):
    client, sessions, _, (viewer, _, _) = remote
    with sessions.begin() as s:
        owner = create_service_account(
            s, login="remote.editor", display_name="Owner", catalog_role=CatalogRole.CATALOG_OWNER
        )
        writer = issue_service_token(s, principal_id=owner.id, name="writer", audience="mcp")

    def read_host():
        result = tool(client, viewer.value, "get_object_context", object_id="demo")
        assert not result["isError"]
        return json.loads(result["content"][0]["text"])["objects"][0]

    def classify(token, etag, value):
        return tool(
            client,
            token.value,
            "update_object",
            object_id="demo",
            if_match=etag,
            object={
                "id": "demo",
                "kind": "host",
                "label": "Demo host",
                "data": {"schema_version": 1, "blockwart_operating_environment": value},
            },
        )

    initial = read_host()
    assert initial["environment"] == "unclassified"
    assert not classify(writer, initial["etag"], "production")["isError"]
    updated = read_host()
    assert updated["environment"] == "production"
    assert updated["etag"] != initial["etag"]
    denied = classify(viewer, updated["etag"], "test")
    assert denied["isError"] and "forbidden" in str(denied)
    after = read_host()
    assert after["etag"] == updated["etag"]
    assert after["data"]["blockwart_operating_environment"] == "production"
