import asyncio
import json
import os
import re
import selectors
import subprocess
import sysconfig
import tempfile
import threading
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import mcp.types as mcp_types
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from blockwart.mcp import server as mcp_server
from blockwart.mcp.server import TOOLS, ToolInputError, call_tool


def _installed_entrypoint() -> Path:
    scripts_dir = Path(sysconfig.get_path("scripts"))
    entrypoint = scripts_dir / ("blockwart-mcp.exe" if os.name == "nt" else "blockwart-mcp")
    assert entrypoint.is_file(), "install the package before running the MCP transport tests"
    return entrypoint


def _server_environment(*, base_url: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    if base_url:
        env["BLOCKWART_API_BASE_URL"] = base_url
    return env


def _read_process_line(
    process: subprocess.Popen[bytes],
    selector: selectors.BaseSelector,
) -> bytes:
    assert selector.select(timeout=5), "server did not answer newline-delimited JSON-RPC"
    assert process.stdout is not None
    line = process.stdout.readline()
    assert line, "server closed stdout without a JSON-RPC response"
    assert line.endswith(b"\n")
    assert not line.startswith(b"Content-Length:")
    return line


@contextmanager
def _agent_api_server():
    requests: list[dict[str, object]] = []

    class AgentApiHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            query = parse_qs(parsed.query, keep_blank_values=True)
            requests.append(
                {
                    "method": "GET",
                    "path": parsed.path,
                    "query": query,
                    "authorization": self.headers.get("Authorization"),
                    "correlation_id": self.headers.get("X-Correlation-ID"),
                    "channel": self.headers.get("X-Blockwart-Channel"),
                }
            )

            if query.get("q") == ["cause-upstream-error"]:
                body = b'{"detail":"sensitive-upstream-detail"}'
                self.send_response(503)
            else:
                item = {"path": parsed.path, "query": query}
                payload = (
                    {
                        "items": [item],
                        "next_cursor": None,
                        "total": 1,
                        "sort": "id",
                        "direction": "asc",
                    }
                    if parsed.path
                    in {
                        "/api/v1/objects",
                        "/api/v1/context",
                        "/api/v1/projects",
                    }
                    else item
                )
                body = json.dumps(payload).encode()
                self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            self._write_response("POST")

        def do_PUT(self) -> None:
            self._write_response("PUT")

        def do_DELETE(self) -> None:
            self._write_response("DELETE")

        def _write_response(self, method: str) -> None:
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length)
            parsed_path = urlsplit(self.path).path
            requests.append(
                {
                    "method": method,
                    "path": parsed_path,
                    "authorization": self.headers.get("Authorization"),
                    "channel": self.headers.get("X-Blockwart-Channel"),
                    "if_match": self.headers.get("If-Match"),
                    "idempotency_key": self.headers.get("Idempotency-Key"),
                    "correlation_id": self.headers.get("X-Correlation-ID"),
                    "body": json.loads(raw_body or b"{}"),
                }
            )
            if parsed_path == "/api/v1/object-contexts":
                body = json.dumps(
                    {"objects": [{"id": "fabrik", "visibility": "concealed"}], "count": 1}
                ).encode()
            else:
                body = b'{"changed":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), AgentApiHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = httpd.server_address
        yield f"http://{host}:{port}", requests
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@contextmanager
def _redirect_server(location: str):
    requests: list[str | None] = []

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.headers.get("Authorization"))
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = httpd.server_address
        yield f"http://{host}:{port}", requests
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_mcp_console_entrypoint_uses_newline_delimited_jsonrpc() -> None:
    process = subprocess.Popen(
        [str(_installed_entrypoint())],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_server_environment(),
    )
    selector = selectors.DefaultSelector()
    try:
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "blockwart-transport-test", "version": "1.0"},
            },
        }
        assert process.stdin is not None
        process.stdin.write(json.dumps(request, separators=(",", ":")).encode() + b"\n")
        process.stdin.flush()

        assert process.stdout is not None
        selector.register(process.stdout, selectors.EVENT_READ)
        initialize_line = _read_process_line(process, selector)
        initialize = json.loads(initialize_line)
        assert initialize["id"] == 1
        assert initialize["result"]["protocolVersion"] == "2025-11-25"

        initialized = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }
        ping = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        process.stdin.write(json.dumps(initialized, separators=(",", ":")).encode() + b"\n")
        process.stdin.write(json.dumps(ping, separators=(",", ":")).encode() + b"\n")
        process.stdin.flush()

        ping_line = _read_process_line(process, selector)
        assert json.loads(ping_line) == {"jsonrpc": "2.0", "id": 2, "result": {}}
    finally:
        selector.close()
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)


def test_mcp_client_completes_handshake_and_calls_every_read_only_tool() -> None:
    async def exercise_client(base_url: str):
        with tempfile.TemporaryFile(mode="w+") as stderr:
            params = StdioServerParameters(
                command=str(_installed_entrypoint()),
                env=_server_environment(base_url=base_url),
            )
            async with stdio_client(params, errlog=stderr) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=timedelta(seconds=5),
                ) as session:
                    initialize = await session.initialize()
                    await session.send_ping()
                    listed = await session.list_tools()
                    results = {
                        "blockwart.describe_schema": await session.call_tool(
                            "blockwart.describe_schema",
                            {"kind": "device"},
                        ),
                        "blockwart.search": await session.call_tool(
                            "blockwart.search",
                            {"q": "brieftraeger", "kind": "system", "limit": 3},
                        ),
                        "blockwart.get_object_context": await session.call_tool(
                            "blockwart.get_object_context",
                            {"object_id": "host/fabrik"},
                        ),
                        "blockwart.get_object_contexts": await session.call_tool(
                            "blockwart.get_object_contexts",
                            {"object_ids": ["fabrik", "missing"]},
                        ),
                        "blockwart.list_comments": await session.call_tool(
                            "blockwart.list_comments",
                            {"object_id": "host/fabrik", "limit": 3},
                        ),
                        "blockwart.list_projects": await session.call_tool(
                            "blockwart.list_projects",
                            {"project_status": "active", "limit": 3},
                        ),
                        "blockwart.list_project_chronology": await session.call_tool(
                            "blockwart.list_project_chronology",
                            {"object_id": "project/demo", "limit": 3},
                        ),
                        "blockwart.list_audit_events": await session.call_tool(
                            "blockwart.list_audit_events",
                            {
                                "object_id": "host/fabrik",
                                "limit": 3,
                                "include_total": True,
                            },
                        ),
                        "blockwart.get_context": await session.call_tool(
                            "blockwart.get_context",
                            {"kind": "host", "limit": 2},
                        ),
                        "blockwart.get_source_coverage": await session.call_tool(
                            "blockwart.get_source_coverage",
                            {"classification": "operational", "limit": 2},
                        ),
                        "blockwart.get_attention": await session.call_tool(
                            "blockwart.get_attention",
                            {"category": "monitoring", "limit": 2},
                        ),
                        "blockwart.get_activity": await session.call_tool(
                            "blockwart.get_activity",
                            {"limit": 2},
                        ),
                        "blockwart.get_object_access": await session.call_tool(
                            "blockwart.get_object_access",
                            {"object_id": "host/fabrik"},
                        ),
                        "blockwart.search_principals": await session.call_tool(
                            "blockwart.search_principals",
                            {
                                "object_id": "host/fabrik",
                                "query": "kai",
                                "limit": 3,
                            },
                        ),
                        "blockwart.list_admin_principals": await session.call_tool(
                            "blockwart.list_admin_principals",
                            {
                                "query": "kai",
                                "principal_type": "human",
                                "limit": 3,
                                "cursor": "opaque-admin-cursor",
                            },
                        ),
                        "blockwart.get_admin_principal": await session.call_tool(
                            "blockwart.get_admin_principal",
                            {"principal_id": "principal/admin"},
                        ),
                        "blockwart.list_own_direct_grants": await session.call_tool(
                            "blockwart.list_own_direct_grants",
                            {"role": "owner", "limit": 3, "cursor": "opaque-own-cursor"},
                        ),
                        "blockwart.list_admin_principal_assignments": await session.call_tool(
                            "blockwart.list_admin_principal_assignments",
                            {
                                "principal_id": "principal/admin",
                                "assignment_type": "direct",
                                "limit": 2,
                                "cursor": "opaque-assignment-cursor",
                            },
                        ),
                        "blockwart.preview_grant_scope": await session.call_tool(
                            "blockwart.preview_grant_scope",
                            {"object_id": "host/fabrik", "scope": "subtree"},
                        ),
                        "blockwart.get_device_graph": await session.call_tool(
                            "blockwart.get_device_graph",
                            {"object_id": "host/fabrik"},
                        ),
                        "blockwart.query_graph": await session.call_tool(
                            "blockwart.query_graph",
                            {"start_ref": "host:fabrik", "direction": "impact"},
                        ),
                        "blockwart.get_inventory": await session.call_tool(
                            "blockwart.get_inventory",
                            {"inventory": "endpoints", "exposure": "public", "port": 443},
                        ),
                        "blockwart.get_network_path": await session.call_tool(
                            "blockwart.get_network_path",
                            {"object_id": "host/fabrik", "destination": "192.0.2.42"},
                        ),
                        "blockwart.get_network_topology": await session.call_tool(
                            "blockwart.get_network_topology",
                            {"object_id": "host/fabrik"},
                        ),
                    }
                    upstream_error = await session.call_tool(
                        "blockwart.search",
                        {"q": "cause-upstream-error"},
                    )
                    invalid_arguments = await session.call_tool(
                        "blockwart.get_object_context",
                        {},
                    )
                    schema_invalid_arguments = {
                        "invalid_kind": await session.call_tool(
                            "blockwart.search",
                            {"kind": "definitely-not-valid"},
                        ),
                        "limit_zero": await session.call_tool(
                            "blockwart.search",
                            {"limit": 0},
                        ),
                        "limit_above_maximum": await session.call_tool(
                            "blockwart.search",
                            {"limit": 51},
                        ),
                        "unknown_field": await session.call_tool(
                            "blockwart.search",
                            {"unexpected": "ignored"},
                        ),
                    }
                    unknown_tool = await session.call_tool("blockwart.delete", {})
            stderr.seek(0)
            error_output = stderr.read()
        return (
            initialize,
            listed,
            results,
            upstream_error,
            invalid_arguments,
            schema_invalid_arguments,
            unknown_tool,
            error_output,
        )

    with _agent_api_server() as (base_url, requests):
        (
            initialize,
            listed,
            results,
            upstream_error,
            invalid_arguments,
            schema_invalid_arguments,
            unknown_tool,
            stderr,
        ) = asyncio.run(exercise_client(base_url))

    assert initialize.protocolVersion == mcp_types.LATEST_PROTOCOL_VERSION
    assert initialize.serverInfo.name == "blockwart-mcp"
    tools = {tool.name: tool for tool in listed.tools}
    assert set(tools) == {
        "blockwart.credential_safe",
        "blockwart.describe_schema",
        "blockwart.search",
        "blockwart.get_object_context",
        "blockwart.get_object_contexts",
        "blockwart.list_comments",
        "blockwart.list_projects",
        "blockwart.list_project_chronology",
        "blockwart.list_audit_events",
        "blockwart.add_comment",
        "blockwart.append_project_chronology",
        "blockwart.get_context",
        "blockwart.get_attention",
        "blockwart.get_activity",
        "blockwart.get_source_coverage",
        "blockwart.create_child",
        "blockwart.create_root",
        "blockwart.update_object",
        "blockwart.relationship_batch",
        "blockwart.service_version",
        "blockwart.preview_object_update",
        "blockwart.rename_object",
        "blockwart.preview_object_rename",
        "blockwart.delete_object",
        "blockwart.create_relationship",
        "blockwart.delete_relationship",
        "blockwart.create_attached_device",
        "blockwart.create_service_credential_reference",
        "blockwart.get_device_graph",
        "blockwart.get_network_topology",
        "blockwart.get_inventory",
        "blockwart.get_network_path",
        "blockwart.query_graph",
        "blockwart.get_object_access",
        "blockwart.search_principals",
        "blockwart.list_admin_principals",
        "blockwart.get_admin_principal",
        "blockwart.list_own_direct_grants",
        "blockwart.list_admin_principal_assignments",
        "blockwart.preview_grant_scope",
        "blockwart.create_grant",
        "blockwart.update_grant",
        "blockwart.revoke_grant",
        "blockwart.adopt_ownerless_object",
        "blockwart.list_project_records",
        "blockwart.save_project_record",
        "blockwart.list_project_record_history",
        "blockwart.search_workspaces",
        "blockwart.search_project_workspace",
        "blockwart.get_project_record",
        "blockwart.get_project_overview",
        "blockwart.list_project_record_events",
        "blockwart.act_on_project_record",
        "blockwart.import_project_legacy",
    }
    assert all(
        tools[name].annotations and tools[name].annotations.readOnlyHint
        for name in {
            "blockwart.describe_schema",
            "blockwart.search",
            "blockwart.get_object_context",
            "blockwart.get_object_contexts",
            "blockwart.list_comments",
            "blockwart.list_projects",
            "blockwart.list_project_chronology",
            "blockwart.list_audit_events",
            "blockwart.get_context",
            "blockwart.get_attention",
            "blockwart.get_activity",
            "blockwart.get_source_coverage",
            "blockwart.get_object_access",
            "blockwart.search_principals",
            "blockwart.list_admin_principals",
            "blockwart.get_admin_principal",
            "blockwart.list_own_direct_grants",
            "blockwart.list_admin_principal_assignments",
            "blockwart.preview_grant_scope",
            "blockwart.get_device_graph",
            "blockwart.get_network_topology",
            "blockwart.get_inventory",
            "blockwart.get_network_path",
            "blockwart.query_graph",
            "blockwart.get_project_record",
            "blockwart.get_project_overview",
            "blockwart.list_project_record_events",
        }
    )
    assert all(
        tools[name].annotations and not tools[name].annotations.readOnlyHint
        for name in {
            "blockwart.create_child",
            "blockwart.create_root",
            "blockwart.add_comment",
            "blockwart.append_project_chronology",
            "blockwart.update_object",
            "blockwart.relationship_batch",
            "blockwart.service_version",
            "blockwart.delete_object",
            "blockwart.create_relationship",
            "blockwart.delete_relationship",
            "blockwart.create_attached_device",
            "blockwart.create_service_credential_reference",
            "blockwart.create_grant",
            "blockwart.update_grant",
            "blockwart.revoke_grant",
            "blockwart.adopt_ownerless_object",
        }
    )
    create_grant = tools["blockwart.create_grant"]
    assert "owner/subtree" in (create_grant.description or "")
    assert "owner/self" in (create_grant.description or "")
    assert "blockwart.preview_grant_scope" in (create_grant.description or "")
    assert "scope" in create_grant.inputSchema["required"]
    assert "default" not in create_grant.inputSchema["properties"]["scope"]
    assert all(not result.isError for result in results.values())

    result_payloads = {}
    for name, result in results.items():
        content = result.content[0]
        assert isinstance(content, mcp_types.TextContent)
        result_payloads[name] = json.loads(content.text)
    # The published schema contract is generated locally: it appears over the real
    # stdio transport without adding any upstream request below.
    schema_payload = result_payloads["blockwart.describe_schema"]
    assert schema_payload["requested_kind"] == "device"
    assert [kind["kind"] for kind in schema_payload["kinds"]] == ["device"]
    assert result_payloads["blockwart.search"]["results"][0]["path"] == ("/api/v1/objects")
    assert result_payloads["blockwart.get_object_context"]["objects"][0]["path"] == (
        "/api/v1/objects/host%2Ffabrik"
    )
    batch_payload = result_payloads["blockwart.get_object_contexts"]
    assert batch_payload["count"] == 1
    assert batch_payload["objects"][0]["visibility"] == "concealed"
    assert result_payloads["blockwart.list_audit_events"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/audit-events"
    )
    assert result_payloads["blockwart.list_projects"]["items"][0]["path"] == ("/api/v1/projects")
    assert result_payloads["blockwart.list_project_chronology"]["path"] == (
        "/api/v1/projects/project%2Fdemo/chronology"
    )
    assert result_payloads["blockwart.list_audit_events"]["query"] == {
        "include_total": ["True"],
        "limit": ["3"],
    }
    assert result_payloads["blockwart.get_context"]["objects"][0]["path"] == ("/api/v1/context")
    assert result_payloads["blockwart.get_source_coverage"]["path"] == ("/api/v1/source-coverage")
    assert result_payloads["blockwart.get_attention"]["path"] == ("/api/v1/attention")
    assert result_payloads["blockwart.get_activity"]["path"] == ("/api/v1/activity")
    assert result_payloads["blockwart.get_object_access"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/access"
    )
    assert result_payloads["blockwart.search_principals"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/access/principals"
    )
    assert result_payloads["blockwart.list_admin_principals"]["path"] == (
        "/api/v1/admin/principals"
    )
    assert result_payloads["blockwart.list_admin_principals"]["query"]["cursor"] == [
        "opaque-admin-cursor"
    ]
    assert result_payloads["blockwart.get_admin_principal"]["path"] == (
        "/api/v1/admin/principals/principal%2Fadmin"
    )
    assert result_payloads["blockwart.list_own_direct_grants"]["path"] == (
        "/api/v1/auth/me/direct-grants"
    )
    assert result_payloads["blockwart.list_own_direct_grants"]["query"]["cursor"] == [
        "opaque-own-cursor"
    ]
    assignment_payload = result_payloads["blockwart.list_admin_principal_assignments"]
    assert assignment_payload["path"] == ("/api/v1/admin/principals/principal%2Fadmin/assignments")
    assert assignment_payload["query"] == {
        "assignment_type": ["direct"],
        "limit": ["2"],
        "cursor": ["opaque-assignment-cursor"],
    }
    assert result_payloads["blockwart.preview_grant_scope"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/access/preview"
    )
    assert result_payloads["blockwart.get_device_graph"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/device-graph"
    )
    assert result_payloads["blockwart.get_inventory"]["path"] == "/api/v1/inventory"
    assert result_payloads["blockwart.get_inventory"]["query"] == {
        "inventory": ["endpoints"], "exposure": ["public"], "port": ["443"],
    }
    assert result_payloads["blockwart.query_graph"]["path"] == "/api/v1/graph"
    assert result_payloads["blockwart.query_graph"]["query"] == {
        "start_ref": ["host:fabrik"],
        "direction": ["impact"],
    }
    assert result_payloads["blockwart.get_network_topology"]["path"] == (
        "/api/v1/objects/host%2Ffabrik/network-topology"
    )

    upstream_content = upstream_error.content[0]
    assert isinstance(upstream_content, mcp_types.TextContent)
    assert upstream_error.isError is True
    assert json.loads(upstream_content.text) == {
        "error": {
            "code": "upstream_http_error",
            "message": "Blockwart Agent API returned an error.",
            "correlation_id": requests[-1]["correlation_id"],
        }
    }
    assert "sensitive-upstream-detail" not in upstream_content.text

    invalid_content = invalid_arguments.content[0]
    assert isinstance(invalid_content, mcp_types.TextContent)
    assert invalid_arguments.isError is True
    assert json.loads(invalid_content.text)["error"]["code"] == "invalid_arguments"

    for case in ("invalid_kind", "unknown_field"):
        result = schema_invalid_arguments[case]
        content = result.content[0]
        assert isinstance(content, mcp_types.TextContent)
        assert result.isError is True
        assert json.loads(content.text) == {
            "error": {
                "code": "invalid_arguments",
                "message": "Tool arguments are invalid.",
            }
        }

    # A rejected search page size is the one read argument published
    # field-accurately: the field, the allowed range, and the bounded received
    # value. Nothing else about the request is described.
    for case, received in (("limit_zero", 0), ("limit_above_maximum", 51)):
        result = schema_invalid_arguments[case]
        content = result.content[0]
        assert isinstance(content, mcp_types.TextContent)
        assert result.isError is True
        payload = json.loads(content.text)
        assert payload["error"]["code"] == "invalid_arguments"
        published = ("code", "field", "location", "maximum", "minimum", "received")
        assert [
            {key: detail[key] for key in published} for detail in payload["error"]["details"]
        ] == [
            {
                "code": "value_out_of_range",
                "field": "limit",
                "location": "limit",
                "maximum": 50,
                "minimum": 1,
                "received": received,
            }
        ]

    unknown_content = unknown_tool.content[0]
    assert isinstance(unknown_content, mcp_types.TextContent)
    assert unknown_tool.isError is True
    assert json.loads(unknown_content.text)["error"]["code"] == "tool_not_found"

    assert [request["method"] for request in requests] == [
        "GET",
        "GET",
        "POST",
        *["GET"] * 21,
    ]
    assert [request["path"] for request in requests] == [
        "/api/v1/objects",
        "/api/v1/objects/host%2Ffabrik",
        "/api/v1/object-contexts",
        "/api/v1/objects/host%2Ffabrik/comments",
        "/api/v1/projects",
        "/api/v1/projects/project%2Fdemo/chronology",
        "/api/v1/objects/host%2Ffabrik/audit-events",
        "/api/v1/context",
        "/api/v1/source-coverage",
        "/api/v1/attention",
        "/api/v1/activity",
        "/api/v1/objects/host%2Ffabrik/access",
        "/api/v1/objects/host%2Ffabrik/access/principals",
        "/api/v1/admin/principals",
        "/api/v1/admin/principals/principal%2Fadmin",
        "/api/v1/auth/me/direct-grants",
        "/api/v1/admin/principals/principal%2Fadmin/assignments",
        "/api/v1/objects/host%2Ffabrik/access/preview",
        "/api/v1/objects/host%2Ffabrik/device-graph",
        "/api/v1/graph",
        "/api/v1/inventory",
        "/api/v1/objects/host%2Ffabrik/network-path",
        "/api/v1/objects/host%2Ffabrik/network-topology",
        "/api/v1/objects",
    ]
    batch_request = next(
        request for request in requests if request["path"] == "/api/v1/object-contexts"
    )
    assert batch_request["body"] == {"object_ids": ["fabrik", "missing"]}
    assert all(request["channel"] == "mcp" for request in requests)
    assert all(
        isinstance(request["correlation_id"], str)
        and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", request["correlation_id"])
        for request in requests
    )
    assert "Content-Length:" not in stderr
    assert "sensitive-upstream-detail" not in stderr


def test_mcp_forwards_bearer_only_from_runtime_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_token = "bwst_00000000-0000-0000-0000-000000000001.runtime-secret"
    monkeypatch.setenv("BLOCKWART_API_TOKEN", runtime_token)
    monkeypatch.delenv("BLOCKWART_API_TOKEN_FILE", raising=False)

    with _agent_api_server() as (base_url, requests):
        result = mcp_server.fetch_json(
            "/api/v1/objects",
            {"limit": 1},
            base_url=base_url,
        )

    assert result["items"]
    assert requests[0]["authorization"] == f"Bearer {runtime_token}"
    assert runtime_token not in json.dumps(result)
    assert all("token" not in tool["inputSchema"].get("properties", {}) for tool in TOOLS)


def test_mcp_write_tools_forward_preconditions_without_credentials_in_arguments() -> None:
    calls = []
    fetches = []

    def fetcher(path, params):
        fetches.append((path, params))
        return {"id": "fabrik", "kind": "system", "ref": "system:fabrik"}

    def requester(method, path, body, headers):
        calls.append((method, path, body, headers))
        if path.endswith("/children"):
            return {
                "catalog_object": {**body, "revision": 1},
                "etag": '"rev-1"',
                "changed": True,
                "replayed": False,
            }
        return {"changed": True}

    object_payload = {
        "id": "demo",
        "kind": "service",
        "label": "Demo",
        "lifecycle": "active",
        "health": "healthy",
        "data": {"schema_version": 1},
    }
    created = call_tool(
        "blockwart.create_child",
        {
            "parent_id": "fabrik",
            "idempotency_key": "mcp-create-key-0001",
            "object": object_payload,
        },
        fetcher=fetcher,
        requester=requester,
    )
    call_tool(
        "blockwart.add_comment",
        {
            "object_id": "demo/with space",
            "body": "**MCP** work log",
            "idempotency_key": "mcp-comment-key-0001",
        },
        requester=requester,
    )
    call_tool(
        "blockwart.append_project_chronology",
        {
            "object_id": "project/demo with space",
            "kind": "implementation",
            "body": "**MCP** implementation log",
            "idempotency_key": "mcp-chronology-key-0001",
        },
        requester=requester,
    )
    call_tool(
        "blockwart.update_object",
        {
            "object_id": "demo",
            "if_match": '"rev-1"',
            "object": object_payload,
        },
        requester=requester,
    )
    call_tool(
        "blockwart.delete_object",
        {"object_id": "demo", "if_match": '"rev-2"'},
        requester=requester,
    )
    call_tool(
        "blockwart.create_grant",
        {
            "object_id": "demo",
            "principal_id": "00000000-0000-0000-0000-000000000001",
            "role": "viewer",
            "scope": "self",
            "if_match": '"rev-3"',
        },
        requester=requester,
    )
    call_tool(
        "blockwart.update_grant",
        {
            "object_id": "demo",
            "grant_id": 17,
            "role": "editor",
            "scope": "subtree",
            "if_match": '"rev-4"',
        },
        requester=requester,
    )
    call_tool(
        "blockwart.revoke_grant",
        {
            "object_id": "demo",
            "grant_id": 17,
            "if_match": '"rev-5"',
        },
        requester=requester,
    )

    normalized_calls = [
        (
            method,
            path,
            body,
            {key: value for key, value in headers.items() if key != "X-Correlation-ID"},
        )
        for method, path, body, headers in calls
    ]
    assert all(
        re.fullmatch(r"[A-Za-z0-9._-]{1,64}", headers["X-Correlation-ID"])
        for _, _, _, headers in calls
    )
    assert normalized_calls == [
        (
            "POST",
            "/api/v1/objects/fabrik/children",
            object_payload,
            {
                "Idempotency-Key": "mcp-create-key-0001",
                "X-Blockwart-Channel": "mcp",
            },
        ),
        (
            "POST",
            "/api/v1/objects/demo%2Fwith%20space/comments",
            {"body": "**MCP** work log"},
            {
                "Idempotency-Key": "mcp-comment-key-0001",
                "X-Blockwart-Channel": "mcp",
            },
        ),
        (
            "POST",
            "/api/v1/projects/project%2Fdemo%20with%20space/chronology",
            {"kind": "implementation", "body": "**MCP** implementation log"},
            {
                "Idempotency-Key": "mcp-chronology-key-0001",
                "X-Blockwart-Channel": "mcp",
            },
        ),
        (
            "PUT",
            "/api/v1/objects/demo",
            object_payload,
            {"If-Match": '"rev-1"', "X-Blockwart-Channel": "mcp"},
        ),
        (
            "DELETE",
            "/api/v1/objects/demo",
            {},
            {"If-Match": '"rev-2"', "X-Blockwart-Channel": "mcp"},
        ),
        (
            "POST",
            "/api/v1/objects/demo/access/grants",
            {
                "principal_id": "00000000-0000-0000-0000-000000000001",
                "role": "viewer",
                "scope": "self",
            },
            {"If-Match": '"rev-3"', "X-Blockwart-Channel": "mcp"},
        ),
        (
            "PUT",
            "/api/v1/objects/demo/access/grants/17",
            {"role": "editor", "scope": "subtree"},
            {"If-Match": '"rev-4"', "X-Blockwart-Channel": "mcp"},
        ),
        (
            "DELETE",
            "/api/v1/objects/demo/access/grants/17",
            {},
            {"If-Match": '"rev-5"', "X-Blockwart-Channel": "mcp"},
        ),
    ]
    assert all(
        not {"token", "authorization", "credential"}
        & set(tool["inputSchema"].get("properties", {}))
        for tool in TOOLS
    )
    assert fetches == [("/api/v1/objects/fabrik", {})]
    created_payload = json.loads(created["content"][0]["text"])
    assert created_payload == {
        "catalog_object": {**object_payload, "revision": 1},
        "changed": True,
        "etag": '"rev-1"',
        "owner_assignment": {
            "principal": "authenticated_caller",
            "role": "owner",
            "scope": "self",
        },
        "parent_ref": "system:fabrik",
        "relationship": {
            "from_ref": "system:fabrik",
            "metadata": {},
            "relation_type": "hosts",
            "to_ref": "service:demo",
        },
        "replayed": False,
        "revision": 1,
    }


def test_mcp_device_tools_preserve_metadata_headers_and_graph_parity() -> None:
    requests = []
    fetches = []

    def requester(method, path, body, headers):
        requests.append((method, path, body, headers))
        if path.endswith("/attached-devices"):
            return {
                "catalog_object": {**body["device"], "revision": 1},
                "etag": '"rev-1"',
                "changed": True,
                "replayed": False,
            }
        return {"changed": True}

    def fetcher(path, params):
        fetches.append((path, params))
        if path == "/api/v1/objects/fabrik%2Froot":
            return {
                "id": "fabrik/root",
                "kind": "host",
                "ref": "host:fabrik/root",
            }
        return {"object_ref": "host:fabrik", "nodes": [], "edges": []}

    device = {
        "id": "sensor",
        "kind": "device",
        "label": "Sensor",
        "lifecycle": "active",
        "health": "healthy",
        "data": {"schema_version": 1, "device": {"category": "sensor"}},
    }
    attached = call_tool(
        "blockwart.create_attached_device",
        {
            "parent_id": "fabrik/root",
            "idempotency_key": "mcp-device-create-0001",
            "device": device,
            "metadata": {"link_kind": "zigbee", "primary": True},
        },
        fetcher=fetcher,
        requester=requester,
    )
    call_tool(
        "blockwart.create_relationship",
        {
            "object_id": "sensor",
            "if_match": '"rev-1"',
            "from_ref": "device:sensor",
            "relation_type": "attached_to",
            "to_ref": "host:fabrik/root",
            "metadata": {"note": "installed"},
        },
        requester=requester,
    )
    call_tool(
        "blockwart.get_device_graph",
        {"object_id": "fabrik/root"},
        fetcher=fetcher,
    )
    call_tool(
        "blockwart.get_network_topology",
        {"object_id": "fabrik/root"},
        fetcher=fetcher,
    )

    assert [(method, path, body) for method, path, body, _ in requests] == [
        (
            "POST",
            "/api/v1/objects/fabrik%2Froot/attached-devices",
            {
                "device": device,
                "metadata": {"link_kind": "zigbee", "primary": True},
            },
        ),
        (
            "POST",
            "/api/v1/objects/sensor/relationships",
            {
                "from_ref": "device:sensor",
                "relation_type": "attached_to",
                "to_ref": "host:fabrik/root",
                "metadata": {"note": "installed"},
            },
        ),
    ]
    assert requests[0][3]["Idempotency-Key"] == "mcp-device-create-0001"
    assert requests[1][3]["If-Match"] == '"rev-1"'
    assert all(headers["X-Blockwart-Channel"] == "mcp" for *_, headers in requests)
    assert fetches == [
        ("/api/v1/objects/fabrik%2Froot", {}),
        ("/api/v1/objects/fabrik%2Froot/device-graph", {}),
        ("/api/v1/objects/fabrik%2Froot/network-topology", {}),
    ]
    attached_payload = json.loads(attached["content"][0]["text"])
    assert attached_payload == {
        "catalog_object": {**device, "revision": 1},
        "changed": True,
        "etag": '"rev-1"',
        "owner_assignment": {
            "principal": "authenticated_caller",
            "role": "owner",
            "scope": "self",
        },
        "parent_ref": "host:fabrik/root",
        "relationship": {
            "from_ref": "device:sensor",
            "metadata": {"link_kind": "zigbee", "primary": True},
            "relation_type": "attached_to",
            "to_ref": "host:fabrik/root",
        },
        "replayed": False,
        "revision": 1,
    }


def test_mcp_create_rejects_mismatched_parent_proof() -> None:
    object_payload = {
        "id": "demo",
        "kind": "service",
        "label": "Demo",
        "lifecycle": "active",
        "health": "healthy",
        "data": {"schema_version": 1},
    }

    def requester(method, path, body, headers):
        assert method == "POST"
        assert path == "/api/v1/objects/fabrik/children"
        return {
            "catalog_object": {**body, "revision": 1},
            "etag": '"rev-1"',
            "changed": True,
            "replayed": False,
        }

    def fetcher(path, params):
        assert path == "/api/v1/objects/fabrik"
        return {"id": "another-parent", "kind": "system", "ref": "system:another-parent"}

    with pytest.raises(mcp_server.UpstreamError) as exc_info:
        call_tool(
            "blockwart.create_child",
            {
                "parent_id": "fabrik",
                "idempotency_key": "mcp-create-key-0002",
                "object": object_payload,
            },
            fetcher=fetcher,
            requester=requester,
        )

    assert exc_info.value.code == "upstream_invalid_response"


def test_unexpected_mcp_failure_logs_only_allowlisted_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canary = "canary-secret-password-cookie-value"
    records: list[str] = []

    def fail(*_args, **_kwargs):
        raise RuntimeError(canary)

    monkeypatch.setattr(mcp_server, "call_tool", fail)
    monkeypatch.setattr(
        mcp_server.logger,
        "error",
        lambda message, *args: records.append(message % args),
    )
    result = asyncio.run(mcp_server.handle_call_tool("blockwart.search", {}))

    content = result.content[0]
    assert isinstance(content, mcp_types.TextContent)
    rendered = content.text + " " + " ".join(records)
    assert canary not in rendered
    assert "Traceback" not in rendered
    assert "operation=blockwart.search" in rendered
    assert "code=internal_error" in rendered


def test_mcp_write_transport_uses_runtime_bearer_and_mcp_channel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_token = "bwst_00000000-0000-0000-0000-000000000001.write-secret"
    monkeypatch.setenv("BLOCKWART_API_TOKEN", runtime_token)
    monkeypatch.delenv("BLOCKWART_API_TOKEN_FILE", raising=False)

    with _agent_api_server() as (base_url, requests):
        result = mcp_server.request_json(
            "PUT",
            "/api/v1/objects/demo",
            {"id": "demo"},
            {
                "If-Match": '"rev-7"',
                "X-Blockwart-Channel": "mcp",
            },
            base_url=base_url,
        )

    assert result == {"changed": True}
    correlation_id = requests[0].pop("correlation_id")
    assert isinstance(correlation_id, str)
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", correlation_id)
    assert requests == [
        {
            "method": "PUT",
            "path": "/api/v1/objects/demo",
            "authorization": f"Bearer {runtime_token}",
            "channel": "mcp",
            "if_match": '"rev-7"',
            "idempotency_key": None,
            "body": {"id": "demo"},
        }
    ]


def test_mcp_rejects_redirect_without_forwarding_bearer_to_second_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_token = "bwst_00000000-0000-0000-0000-000000000001.redirect-secret"
    monkeypatch.setenv("BLOCKWART_API_TOKEN", runtime_token)
    monkeypatch.delenv("BLOCKWART_API_TOKEN_FILE", raising=False)

    with _agent_api_server() as (target_url, target_requests):
        with _redirect_server(f"{target_url}/api/v1/objects") as (
            redirect_url,
            redirect_requests,
        ):
            with pytest.raises(mcp_server.UpstreamError) as exc_info:
                mcp_server.fetch_json(
                    "/api/v1/objects",
                    {},
                    base_url=redirect_url,
                )

    assert exc_info.value.code == "upstream_http_error"
    assert redirect_requests == [f"Bearer {runtime_token}"]
    assert target_requests == []


def test_mcp_requires_https_for_non_loopback_bearer_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "BLOCKWART_API_TOKEN",
        "bwst_00000000-0000-0000-0000-000000000001.transport-secret",
    )
    monkeypatch.delenv("BLOCKWART_API_TOKEN_FILE", raising=False)

    with pytest.raises(mcp_server.UpstreamError) as exc_info:
        mcp_server.fetch_json(
            "/api/v1/objects",
            {},
            base_url="http://blockwart.example.test",
        )

    assert exc_info.value.code == "credential_configuration_error"


def test_mcp_token_file_is_reloaded_and_ambiguous_configuration_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token_path = tmp_path / "blockwart.token"
    first = "bwst_00000000-0000-0000-0000-000000000001.first-secret"
    second = "bwst_00000000-0000-0000-0000-000000000001.second-secret"
    token_path.write_text(first, encoding="utf-8")
    monkeypatch.delenv("BLOCKWART_API_TOKEN", raising=False)
    monkeypatch.setenv("BLOCKWART_API_TOKEN_FILE", str(token_path))

    with _agent_api_server() as (base_url, requests):
        mcp_server.fetch_json("/api/v1/objects", {}, base_url=base_url)
        token_path.write_text(second, encoding="utf-8")
        mcp_server.fetch_json("/api/v1/objects", {}, base_url=base_url)

    assert [request["authorization"] for request in requests] == [
        f"Bearer {first}",
        f"Bearer {second}",
    ]

    monkeypatch.setenv("BLOCKWART_API_TOKEN", "ambiguous")
    with pytest.raises(
        mcp_server.UpstreamError,
        match="ambiguous",
    ) as exc_info:
        mcp_server.fetch_json("/api/v1/objects", {}, base_url="http://127.0.0.1:1")
    assert exc_info.value.code == "credential_configuration_error"


def test_mcp_rejects_oversized_token_file_without_an_upstream_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token_path = tmp_path / "oversized.token"
    token_path.write_text("x" * 514, encoding="utf-8")
    monkeypatch.delenv("BLOCKWART_API_TOKEN", raising=False)
    monkeypatch.setenv("BLOCKWART_API_TOKEN_FILE", str(token_path))

    with pytest.raises(
        mcp_server.UpstreamError,
        match="invalid",
    ) as exc_info:
        mcp_server.fetch_json(
            "/api/v1/objects",
            {},
            base_url="http://127.0.0.1:1",
        )

    assert exc_info.value.code == "credential_configuration_error"


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("blockwart.search", {"kind": "definitely-not-valid"}),
        ("blockwart.search", {"kind": "decision"}),
        ("blockwart.search", {"decision_status": "accepted"}),
        ("blockwart.search", {"applies_to": "service:example"}),
        ("blockwart.search", {"related_object": "decision:example"}),
        ("blockwart.get_context", {"kind": "decision"}),
        ("blockwart.get_context", {"decision_status": "accepted"}),
        ("blockwart.get_context", {"applies_to": "service:example"}),
        ("blockwart.get_context", {"related_object": "decision:example"}),
        ("blockwart.describe_schema", {"kind": "decision"}),
        ("blockwart.get_activity", {"kind": "decision"}),
        ("blockwart.get_attention", {"kind": "decision"}),
        ("blockwart.get_source_coverage", {"target_kind": "decision"}),
        ("blockwart.search", {"limit": 0}),
        ("blockwart.search", {"limit": 51}),
        ("blockwart.search", {"unexpected": "ignored"}),
        ("blockwart.get_context", {"port": 0}),
        ("blockwart.get_object_context", {"object_id": 123}),
        ("blockwart.list_project_chronology", {"object_id": "demo", "limit": 0}),
        ("blockwart.list_project_chronology", {"object_id": "demo", "limit": 101}),
        (
            "blockwart.list_project_chronology",
            {"object_id": "demo", "cursor": "x" * 2049},
        ),
        (
            "blockwart.append_project_chronology",
            {
                "object_id": "demo",
                "kind": "not-a-chronology-kind",
                "body": "Rejected kind.",
                "idempotency_key": "mcp-chronology-key-0001",
            },
        ),
        (
            "blockwart.append_project_chronology",
            {
                "object_id": "demo",
                "kind": "intent",
                "body": "",
                "idempotency_key": "mcp-chronology-key-0001",
            },
        ),
        (
            "blockwart.append_project_chronology",
            {
                "object_id": "demo",
                "kind": "intent",
                "body": "x" * 4001,
                "idempotency_key": "mcp-chronology-key-0001",
            },
        ),
        (
            "blockwart.append_project_chronology",
            {
                "object_id": "demo",
                "kind": "intent",
                "body": "Bounded key.",
                "idempotency_key": "short",
            },
        ),
        ("blockwart.list_audit_events", {"object_id": "demo", "limit": 0}),
        ("blockwart.list_audit_events", {"object_id": "demo", "limit": 101}),
        (
            "blockwart.list_audit_events",
            {"object_id": "demo", "cursor": "x" * 2049},
        ),
        (
            "blockwart.list_audit_events",
            {"object_id": "demo", "direction": "asc"},
        ),
        ("blockwart.search_principals", {"object_id": "demo", "query": "x"}),
        (
            "blockwart.create_grant",
            {
                "object_id": "demo",
                "principal_id": "principal",
                "role": "administrator",
                "scope": "self",
                "if_match": '"rev-1"',
            },
        ),
    ],
)
def test_mcp_rejects_schema_invalid_arguments_without_fetching(name, arguments) -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {}

    with pytest.raises(ToolInputError):
        call_tool(name, arguments, fetcher=fake_fetch)

    assert calls == []


def test_mcp_tools_publish_explicit_read_write_and_delete_hints() -> None:
    names = {tool["name"] for tool in TOOLS}

    assert names == {
        "blockwart.credential_safe",
        "blockwart.describe_schema",
        "blockwart.search",
        "blockwart.get_object_context",
        "blockwart.get_object_contexts",
        "blockwart.list_comments",
        "blockwart.list_projects",
        "blockwart.list_project_records",
        "blockwart.list_project_record_history",
        "blockwart.search_workspaces",
        "blockwart.search_project_workspace",
        "blockwart.get_project_record",
        "blockwart.get_project_overview",
        "blockwart.list_project_record_events",
        "blockwart.act_on_project_record",
        "blockwart.import_project_legacy",
        "blockwart.list_project_chronology",
        "blockwart.list_audit_events",
        "blockwart.add_comment",
        "blockwart.save_project_record",
        "blockwart.append_project_chronology",
        "blockwart.get_context",
        "blockwart.get_attention",
        "blockwart.get_activity",
        "blockwart.get_source_coverage",
        "blockwart.create_child",
        "blockwart.create_root",
        "blockwart.update_object",
        "blockwart.relationship_batch",
        "blockwart.service_version",
        "blockwart.preview_object_update",
        "blockwart.rename_object",
        "blockwart.preview_object_rename",
        "blockwart.delete_object",
        "blockwart.create_relationship",
        "blockwart.delete_relationship",
        "blockwart.create_attached_device",
        "blockwart.create_service_credential_reference",
        "blockwart.get_device_graph",
        "blockwart.get_network_topology",
        "blockwart.get_inventory",
        "blockwart.get_network_path",
        "blockwart.query_graph",
        "blockwart.get_object_access",
        "blockwart.search_principals",
        "blockwart.list_admin_principals",
        "blockwart.get_admin_principal",
        "blockwart.list_own_direct_grants",
        "blockwart.list_admin_principal_assignments",
        "blockwart.preview_grant_scope",
        "blockwart.create_grant",
        "blockwart.update_grant",
        "blockwart.revoke_grant",
        "blockwart.adopt_ownerless_object",
    }
    tools = {tool["name"]: tool for tool in TOOLS}
    assert all(
        tools[name]["annotations"]["readOnlyHint"]
        for name in {
            "blockwart.describe_schema",
            "blockwart.search",
            "blockwart.get_object_context",
            "blockwart.get_object_contexts",
            "blockwart.list_comments",
            "blockwart.list_projects",
            "blockwart.list_project_chronology",
            "blockwart.list_audit_events",
            "blockwart.get_context",
            "blockwart.get_attention",
            "blockwart.get_activity",
            "blockwart.get_source_coverage",
            "blockwart.get_object_access",
            "blockwart.search_principals",
            "blockwart.list_admin_principals",
            "blockwart.get_admin_principal",
            "blockwart.list_own_direct_grants",
            "blockwart.list_admin_principal_assignments",
            "blockwart.preview_grant_scope",
            "blockwart.get_device_graph",
            "blockwart.get_network_topology",
            "blockwart.get_inventory",
            "blockwart.get_network_path",
            "blockwart.query_graph",
            "blockwart.preview_object_update",
            "blockwart.preview_object_rename",
        }
    )
    assert tools["blockwart.delete_object"]["annotations"]["destructiveHint"]
    assert tools["blockwart.delete_relationship"]["annotations"]["destructiveHint"]
    assert tools["blockwart.revoke_grant"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.update_object"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.preview_object_update"]["annotations"]["destructiveHint"]
    assert tools["blockwart.preview_object_update"]["annotations"]["idempotentHint"]
    assert not tools["blockwart.rename_object"]["annotations"]["readOnlyHint"]
    assert not tools["blockwart.rename_object"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.preview_object_rename"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.update_grant"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.add_comment"]["annotations"]["destructiveHint"]
    assert not tools["blockwart.append_project_chronology"]["annotations"]["destructiveHint"]


def test_project_chronology_tools_publish_the_closed_rest_contract() -> None:
    tools = {tool["name"]: tool for tool in TOOLS}

    assert "blockwart.add_project_chronology" not in tools
    assert tools["blockwart.list_project_chronology"] == {
        "name": "blockwart.list_project_chronology",
        "description": (
            "List one authorized Project's curated append-only professional chronology. "
            "Legacy Project comments are projected losslessly as note entries."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                "cursor": {"type": "string", "maxLength": 2048},
                "include_total": {"type": "boolean", "default": False},
            },
            "required": ["object_id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": True,
        },
    }
    assert tools["blockwart.append_project_chronology"]["inputSchema"] == {
        "type": "object",
        "properties": {
            "object_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "kind": {
                "type": "string",
                "enum": [
                    "intent",
                    "implementation",
                    "result",
                    "decision",
                    "milestone",
                    "blocker",
                    "note",
                ],
            },
            "body": {"type": "string", "minLength": 1, "maxLength": 4000},
            "idempotency_key": {
                "type": "string",
                "minLength": 16,
                "maxLength": 128,
                "pattern": "^[!-~]+$",
            },
        },
        "required": ["object_id", "kind", "body", "idempotency_key"],
        "additionalProperties": False,
    }


def test_mcp_descriptions_route_fresh_agent_read_and_create_intents() -> None:
    tools = {tool["name"]: tool for tool in TOOLS}

    assert "search summaries" in tools["blockwart.search"]["description"]
    assert "when its id is known" in tools["blockwart.get_object_context"]["description"]
    assert "newest-first" in tools["blockwart.list_audit_events"]["description"]
    assert "comment content stays separate" in tools["blockwart.list_audit_events"]["description"]
    assert "sanitized details in one call" in tools["blockwart.get_context"]["description"]
    assert "single agent call" in tools["blockwart.create_child"]["description"]
    assert "single agent call" in tools["blockwart.create_attached_device"]["description"]
    assert not {
        "blockwart.get_asset_details",
        "blockwart.get_service_details",
    } & set(tools)


def test_mcp_read_descriptions_match_published_projection_defaults() -> None:
    tools = {tool["name"]: tool for tool in TOOLS}
    read_names = (
        "blockwart.search",
        "blockwart.get_context",
        "blockwart.get_object_contexts",
    )

    for name in read_names:
        tool = tools[name]
        description = tool["description"]
        properties = tool["inputSchema"]["properties"]
        default = properties["projection"]["default"]
        assert default == "full"
        assert f"projection defaults to {default}" in description.lower()
        assert "projection=compact" in description
        assert "projection=context" in description

    search = tools["blockwart.search"]
    assert "not full object details" in search["description"]
    assert "include_recent_comments" not in search["inputSchema"]["properties"]
    for name in ("blockwart.get_context", "blockwart.get_object_contexts"):
        tool = tools[name]
        assert "include_recent_comments" in tool["inputSchema"]["properties"]
        assert "include_recent_comments" in tool["description"]


def test_mcp_search_and_context_support_host_and_structured_filters() -> None:
    tools_by_name = {tool["name"]: tool for tool in TOOLS}

    for name in ("blockwart.search", "blockwart.get_context"):
        properties = tools_by_name[name]["inputSchema"]["properties"]
        assert set(properties["kind"]["enum"]) == {
            "host",
            "system",
            "network",
            "device",
            "service",
            "credential_reference",
            "runbook",
            "project",
        }
        assert not {"decision_status", "applies_to"} & set(properties)
        assert set(properties) >= {
            "runbook_status",
            "runbook_risk",
            "related_object",
            "project_category",
            "project_status",
            "q",
            "kind",
            "parent",
            "ip",
            "port",
            "endpoint_type",
            "protocol",
            "exposure",
            "status",
            "lifecycle",
            "health",
            "source_type",
            "stale",
            "cursor",
            "sort",
            "direction",
            "include_total",
            "limit",
        }


@pytest.mark.parametrize("kind", ["credential_reference", "runbook", "project"])
@pytest.mark.parametrize(
    ("tool_name", "endpoint", "items_field"),
    [
        ("blockwart.search", "/api/v1/objects", "results"),
        ("blockwart.get_context", "/api/v1/context", "objects"),
    ],
)
def test_mcp_search_and_context_accept_every_knowledge_kind(
    tool_name, endpoint, items_field, kind
) -> None:
    calls = []
    # Represents what an authorized-but-concealed upstream response looks like: the
    # v1 API already applied per-object authorization/concealment and secret-field
    # redaction before this reaches MCP, which must forward it unchanged.
    upstream_item = {
        "ref": f"{kind}:demo",
        "kind": kind,
        "data": {"password": "[redacted-secret-field]"},
    }

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "items": [upstream_item],
            "next_cursor": None,
            "total": 1,
            "sort": "id",
            "direction": "asc",
        }

    response = call_tool(
        tool_name,
        {"kind": kind, "limit": 1},
        fetcher=fake_fetch,
    )

    assert calls == [(endpoint, {"q": None, "kind": kind, "limit": 1})]
    payload = json.loads(response["content"][0]["text"])
    assert payload["kind"] == kind
    assert payload["count"] == 1
    assert payload[items_field] == [upstream_item]
    assert response["isError"] is False


def test_mcp_search_calls_read_only_agent_search_endpoint() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "items": [{"ref": "system:brieftraeger"}],
            "next_cursor": None,
            "total": None,
            "sort": "id",
            "direction": "asc",
        }

    response = call_tool(
        "blockwart.search",
        {
            "q": "brieftraeger",
            "kind": "system",
            "source_type": "import",
            "stale": False,
            "limit": 3,
        },
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/objects",
            {
                "q": "brieftraeger",
                "kind": "system",
                "source_type": "import",
                "stale": False,
                "limit": 3,
            },
        )
    ]
    payload = json.loads(response["content"][0]["text"])
    assert payload["results"][0]["ref"] == "system:brieftraeger"
    assert response["isError"] is False


def test_mcp_source_coverage_forwards_the_exact_read_only_filter_contract() -> None:
    calls = []
    page = {"summary": {"total": 0}, "items": [], "next_cursor": None}

    def fake_fetch(path, params):
        calls.append((path, params))
        return page

    response = call_tool(
        "blockwart.get_source_coverage",
        {
            "source": "workspace://TOOLS.md",
            "classification": "research",
            "state": "intentionally_unmapped",
            "target_kind": "runbook",
            "scope": "all",
            "limit": 7,
            "cursor": "opaque-coverage-cursor",
            "direction": "desc",
            "include_total": True,
        },
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/source-coverage",
            {
                "source": "workspace://TOOLS.md",
                "classification": "research",
                "state": "intentionally_unmapped",
                "target_kind": "runbook",
                "scope": "all",
                "limit": 7,
                "cursor": "opaque-coverage-cursor",
                "direction": "desc",
                "include_total": True,
            },
        )
    ]
    assert json.loads(response["content"][0]["text"]) == page
    assert response["isError"] is False


def test_mcp_get_object_context_calls_read_only_agent_object_endpoint() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "ref": "service:n8n-web-ui",
            "parent_path": [
                {"ref": "host:fabrik"},
                {"ref": "system:n8n"},
            ],
        }

    response = call_tool(
        "blockwart.get_object_context",
        {"object_id": "n8n"},
        fetcher=fake_fetch,
    )

    assert calls == [("/api/v1/objects/n8n", {})]
    payload = json.loads(response["content"][0]["text"])
    assert payload["objects"][0]["ref"] == "service:n8n-web-ui"
    assert [node["ref"] for node in payload["objects"][0]["parent_path"]] == [
        "host:fabrik",
        "system:n8n",
    ]


@pytest.mark.parametrize("revision", [10, 19])
def test_mcp_full_read_etag_is_reused_unchanged_for_preview_and_update(
    revision: int,
) -> None:
    requests = []
    object_payload = {
        "id": "n8n",
        "kind": "service",
        "label": "n8n",
        "lifecycle": "active",
        "health": "healthy",
        "data": {"schema_version": 1},
    }

    def fake_fetch(path, params):
        assert (path, params) == ("/api/v1/objects/n8n", {})
        return {
            **object_payload,
            "visibility": "detail",
            "revision": revision,
            "etag": f'"rev-{revision}"',
        }

    def fake_request(method, path, body, headers):
        requests.append((method, path, body, headers))
        return {"changed": True}

    read = call_tool(
        "blockwart.get_object_context",
        {"object_id": "n8n"},
        fetcher=fake_fetch,
    )
    current = json.loads(read["content"][0]["text"])["objects"][0]
    call_tool(
        "blockwart.preview_object_update",
        {
            "object_id": current["id"],
            "if_match": current["etag"],
            "object": object_payload,
        },
        requester=fake_request,
    )
    call_tool(
        "blockwart.update_object",
        {
            "object_id": current["id"],
            "if_match": current["etag"],
            "object": object_payload,
        },
        requester=fake_request,
    )

    assert [request[0:3] for request in requests] == [
        (
            "POST",
            "/api/v1/objects/n8n/update-preview",
            object_payload,
        ),
        (
            "PUT",
            "/api/v1/objects/n8n",
            object_payload,
        ),
    ]
    assert all(request[3]["If-Match"] == current["etag"] for request in requests)
    assert current["etag"] == f'"rev-{revision}"'


@pytest.mark.parametrize(
    "if_match",
    ['"rev-', "rev-19", '"rev-0"', 'W/"rev-19"'],
)
def test_mcp_preview_rejects_malformed_etag_before_request(if_match: str) -> None:
    proposed = {
        "id": "preview-service",
        "kind": "service",
        "label": "Preview service",
        "data": {"schema_version": 1},
    }

    def unexpected_request(method, path, body, headers):
        raise AssertionError("malformed ETags must be rejected before any request")

    with pytest.raises(ToolInputError) as exc_info:
        call_tool(
            "blockwart.preview_object_update",
            {
                "object_id": proposed["id"],
                "if_match": if_match,
                "object": proposed,
            },
            requester=unexpected_request,
        )

    assert {detail["location"] for detail in exc_info.value.details} == {"if_match"}


def test_mcp_list_audit_events_projects_the_v1_page_without_comment_content() -> None:
    calls = []
    redacted_page = {
        "items": [
            {
                "id": 42,
                "action": "comment_create",
                "actor": "principal-1",
                "summary": "Added object comment",
                "details": {
                    "comment_id": "comment-1",
                    "event": "comment_create",
                    "password": "[redacted-secret-field]",
                    "version": 1,
                },
                "created_at": "2026-08-05T12:34:56Z",
            }
        ],
        "next_cursor": "opaque-audit-cursor",
        "total": 3,
        "sort": "created_at",
        "direction": "desc",
    }

    def fake_fetch(path, params):
        calls.append((path, params))
        return redacted_page

    response = call_tool(
        "blockwart.list_audit_events",
        {
            "object_id": "demo/with space",
            "limit": 1,
            "cursor": "previous-audit-cursor",
            "include_total": True,
        },
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/objects/demo%2Fwith%20space/audit-events",
            {
                "limit": 1,
                "cursor": "previous-audit-cursor",
                "include_total": True,
            },
        )
    ]
    payload = json.loads(response["content"][0]["text"])
    assert payload == redacted_page
    assert "body" not in json.dumps(payload)

    calls.clear()
    call_tool(
        "blockwart.list_audit_events",
        {"object_id": "demo"},
        fetcher=fake_fetch,
    )
    assert calls == [
        (
            "/api/v1/objects/demo/audit-events",
            {"limit": 50, "cursor": None, "include_total": False},
        )
    ]


def test_mcp_context_calls_read_only_agent_context_endpoint() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "items": [{"ref": "service:one"}, {"ref": "service:two"}],
            "next_cursor": None,
            "total": 2,
            "sort": "id",
            "direction": "asc",
        }

    response = call_tool(
        "blockwart.get_context",
        {"q": "paperless", "kind": "service", "limit": 2},
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/context",
            {"q": "paperless", "kind": "service", "limit": 2},
        )
    ]
    assert json.loads(response["content"][0]["text"])["count"] == 2


def test_mcp_grant_read_tools_use_minimized_access_endpoints() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {"path": path, "params": params}

    call_tool(
        "blockwart.get_object_access",
        {"object_id": "fabrik/root"},
        fetcher=fake_fetch,
    )
    call_tool(
        "blockwart.search_principals",
        {"object_id": "fabrik/root", "query": "kai", "limit": 7},
        fetcher=fake_fetch,
    )
    call_tool(
        "blockwart.preview_grant_scope",
        {"object_id": "fabrik/root", "scope": "subtree"},
        fetcher=fake_fetch,
    )

    assert calls == [
        ("/api/v1/objects/fabrik%2Froot/access", {}),
        (
            "/api/v1/objects/fabrik%2Froot/access/principals",
            {"q": "kai", "limit": 7},
        ),
        (
            "/api/v1/objects/fabrik%2Froot/access/preview",
            {"scope": "subtree"},
        ),
    ]


def test_mcp_admin_tools_are_read_only_and_never_expose_credential_operations() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {"path": path, "params": params}

    call_tool(
        "blockwart.list_admin_principals",
        {
            "query": "kai",
            "principal_type": "human",
            "active": True,
            "limit": 7,
            "cursor": "opaque-next-page",
        },
        fetcher=fake_fetch,
    )
    call_tool(
        "blockwart.get_admin_principal",
        {"principal_id": "principal/root"},
        fetcher=fake_fetch,
    )
    call_tool(
        "blockwart.list_admin_principal_assignments",
        {
            "principal_id": "principal/root",
            "assignment_type": "direct",
            "limit": 7,
            "cursor": "opaque-assignment-cursor",
        },
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/admin/principals",
            {
                "q": "kai",
                "principal_type": "human",
                "active": True,
                "limit": 7,
                "cursor": "opaque-next-page",
            },
        ),
        ("/api/v1/admin/principals/principal%2Froot", {}),
        (
            "/api/v1/admin/principals/principal%2Froot/assignments",
            {
                "assignment_type": "direct",
                "limit": 7,
                "cursor": "opaque-assignment-cursor",
            },
        ),
    ]
    schema = next(
        tool["inputSchema"]
        for tool in TOOLS
        if tool["name"] == "blockwart.list_admin_principal_assignments"
    )
    assert schema["properties"]["assignment_type"]["enum"] == ["direct", "effective"]
    assert schema["properties"]["limit"]["maximum"] == 50
    assert "cursor" in schema["properties"]
    assert not any("password" in tool["name"] or "token" in tool["name"] for tool in TOOLS)


def test_mcp_forwards_structured_filters_to_the_read_only_agent_api() -> None:
    calls = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "items": [{"ref": "host:baremetal-01"}],
            "next_cursor": None,
            "total": 1,
            "sort": "id",
            "direction": "asc",
        }

    response = call_tool(
        "blockwart.get_context",
        {
            "kind": "host",
            "parent": "host:rack-01",
            "ip": "10.20.0.10",
            "port": 8443,
            "endpoint_type": "REST API",
            "protocol": "https",
            "exposure": "lan",
            "status": "active",
            "lifecycle": "active",
            "health": "healthy",
            "limit": 4,
        },
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/context",
            {
                "q": None,
                "kind": "host",
                "parent": "host:rack-01",
                "ip": "10.20.0.10",
                "port": 8443,
                "endpoint_type": "REST API",
                "protocol": "https",
                "exposure": "lan",
                "status": "active",
                "lifecycle": "active",
                "health": "healthy",
                "limit": 4,
            },
        )
    ]
    assert json.loads(response["content"][0]["text"])["objects"][0]["ref"] == ("host:baremetal-01")


def test_mcp_rejects_unknown_tools_without_fetching() -> None:
    def fake_fetch(path, params):
        raise AssertionError("fetcher should not be called")

    try:
        call_tool("blockwart.delete", {}, fetcher=fake_fetch)
    except ValueError as exc:
        assert "Unknown tool" in str(exc)
    else:
        raise AssertionError("unknown tool should fail")


def test_mcp_translates_stable_api_error_without_leaking_details() -> None:
    upstream_error = HTTPError(
        "http://127.0.0.1/api/agent/objects/missing",
        404,
        "Not Found",
        {},
        BytesIO(
            json.dumps(
                {
                    "error": {
                        "code": "not_found",
                        "message": "Catalog object not found",
                        "correlation_id": "mcp-proof-47",
                        "details": [{"internal": "must-not-leak"}],
                    }
                }
            ).encode()
        ),
    )

    translated = mcp_server._translate_http_error(upstream_error)
    result = mcp_server._tool_error_result(
        translated.code,
        translated.public_message,
        correlation_id=translated.correlation_id,
    )
    payload = json.loads(result.content[0].text)

    assert result.isError is True
    assert payload == {
        "error": {
            "code": "not_found",
            "message": "Catalog object not found",
            "correlation_id": "mcp-proof-47",
        }
    }
    assert "must-not-leak" not in result.content[0].text


def test_http_transport_re_raise_keeps_published_error_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The re-raise inside ``_http_json`` must carry the translated details.

    Regression for a drop where ``_http_json`` re-raised ``UpstreamError``
    without ``details=``, so every field-accurate upstream rejection reached
    an MCP client with no ``details[]`` at all. The earlier coverage called
    ``_translate_http_error`` and ``_tool_error_result`` directly and thus
    bypassed the very re-raise that dropped the details.
    """
    runtime_token = "bwst_00000000-0000-0000-0000-000000000001.details-secret"
    monkeypatch.setenv("BLOCKWART_API_TOKEN", runtime_token)
    monkeypatch.delenv("BLOCKWART_API_TOKEN_FILE", raising=False)

    upstream_payload = {
        "error": {
            "code": "validation_error",
            "message": "Request validation failed.",
            "correlation_id": "mcp-details-1",
            "details": [
                {
                    "code": "value_not_allowed",
                    "location": "body.data.endpoints[0].exposure",
                    "path": "data.endpoints[0].exposure",
                    "rule": None,
                },
                {"internal": "must-not-leak"},
            ],
        }
    }

    class RejectingHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            body = json.dumps(upstream_payload).encode()
            self.send_response(422)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), RejectingHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = httpd.server_address
        with pytest.raises(mcp_server.UpstreamError) as exc_info:
            mcp_server.request_json(
                "POST",
                "/api/v1/objects/lxc210/children",
                {"id": "demo"},
                {"Idempotency-Key": "details-key-1"},
                base_url=f"http://{host}:{port}",
            )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)

    assert exc_info.value.code == "validation_error"
    assert re.fullmatch(r"[A-Za-z0-9._-]{1,64}", exc_info.value.correlation_id)
    assert exc_info.value.details == [
        {
            "code": "value_not_allowed",
            "location": "body.data.endpoints[0].exposure",
            "message": "The value at this path is not one of the values this field allows.",
            "path": "data.endpoints[0].exposure",
            "rule": None,
        }
    ]
    assert "must-not-leak" not in json.dumps(exc_info.value.details)


def test_read_tools_forward_the_closed_projection_arguments() -> None:
    """The wrapper must pass a projection through, not reinterpret it."""
    calls: list[tuple[str, dict]] = []

    def fake_fetch(path, params):
        calls.append((path, params))
        return {
            "items": [{"ref": "host:alpha", "id": "alpha", "capability_set": "cap-dr"}],
            "next_cursor": None,
            "total": None,
            "sort": "id",
            "direction": "asc",
            "projection": {
                "version": 1,
                "profile": "compact",
                "sections": ["identity", "state", "knowledge"],
            },
            "capability_sets": {"cap-dr": ["discover", "read"]},
        }

    response = call_tool(
        "blockwart.search",
        {"projection": "compact", "fields": ["knowledge"], "limit": 50},
        fetcher=fake_fetch,
    )

    assert calls == [
        (
            "/api/v1/objects",
            {
                "q": None,
                "kind": None,
                "limit": 50,
                "projection": "compact",
                "fields": ["knowledge"],
            },
        )
    ]
    payload = json.loads(response["content"][0]["text"])
    # An agent cannot resolve `capability_set` without the table, so neither
    # the descriptor nor the table may be dropped by the wrapper.
    assert payload["projection"]["profile"] == "compact"
    assert payload["capability_sets"] == {"cap-dr": ["discover", "read"]}


@pytest.mark.parametrize(
    ("tool_name", "endpoint"),
    [
        ("blockwart.search", "/api/v1/objects"),
        ("blockwart.get_context", "/api/v1/context"),
    ],
)
def test_mcp_get_tools_send_an_explicit_empty_field_mask_to_the_server(
    tool_name: str,
    endpoint: str,
) -> None:
    """An empty mask is core-only, never the omitted/full compatibility path."""
    with _agent_api_server() as (base_url, requests):
        call_tool(tool_name, {"fields": []}, base_url=base_url)
        call_tool(tool_name, {}, base_url=base_url)

    assert requests[0]["path"] == endpoint
    assert requests[0]["query"]["fields"] == [""]
    assert "fields" not in requests[1]["query"]


def test_the_known_id_batch_forwards_its_projection_in_the_request_body() -> None:
    bodies: list[dict] = []

    def fake_request(method, path, body, headers):
        del method, path, headers
        bodies.append(body)
        return {"objects": [], "count": 0}

    call_tool(
        "blockwart.get_object_contexts",
        {
            "object_ids": ["alpha"],
            "projection": "compact",
            "include_recent_comments": False,
        },
        requester=fake_request,
    )

    assert bodies == [
        {
            "object_ids": ["alpha"],
            "projection": "compact",
            "include_recent_comments": False,
        }
    ]


def test_a_default_batch_call_still_sends_no_projection_at_all() -> None:
    bodies: list[dict] = []

    def fake_request(method, path, body, headers):
        del method, path, headers
        bodies.append(body)
        return {"objects": [], "count": 0}

    call_tool(
        "blockwart.get_object_contexts",
        {"object_ids": ["alpha"]},
        requester=fake_request,
    )

    assert bodies == [{"object_ids": ["alpha"]}]


def test_an_unpublished_projection_argument_is_rejected_before_any_request() -> None:
    def fail_fetch(path, params):  # pragma: no cover - must never run
        raise AssertionError("rejected arguments must not reach the API")

    for arguments in (
        {"projection": "everything"},
        {"fields": ["data"]},
        {"fields": ["knowledge", "knowledge"]},
    ):
        with pytest.raises(ToolInputError):
            call_tool("blockwart.search", arguments, fetcher=fail_fetch)


def test_describe_schema_scopes_one_kind_and_one_write_intent() -> None:
    response = call_tool(
        "blockwart.describe_schema",
        {
            "kind": "system",
            "write_intent": "blockwart.create_child",
            "sections": ["object_fields", "minimal_example"],
        },
    )
    payload = json.loads(response["content"][0]["text"])

    assert payload["requested_kind"] == "system"
    assert payload["requested_write_intent"] == "blockwart.create_child"
    assert payload["sections"] == ["object_fields", "minimal_example"]
    assert [kind["kind"] for kind in payload["kinds"]] == ["system"]
    assert [intent["tool"] for intent in payload["write_intents"]] == ["blockwart.create_child"]
    # No foreign intent contract and no relationship registry was loaded.
    assert "relationships" not in payload
    assert "violation_policy" not in payload


def test_a_scoped_schema_read_is_a_fraction_of_the_complete_contract() -> None:
    complete = json.dumps(mcp_server.describe_schema_payload())
    scoped = json.dumps(
        mcp_server.describe_schema_payload(
            "system",
            write_intent="blockwart.create_child",
            sections=["object_fields", "minimal_example"],
        )
    )
    example_only = json.dumps(
        mcp_server.describe_schema_payload(
            "system",
            write_intent="blockwart.create_child",
            sections=["minimal_example"],
        )
    )

    assert len(scoped) < len(complete) / 10
    assert len(example_only) < 1_000


def test_describe_schema_without_a_scope_still_returns_the_complete_contract() -> None:
    payload = mcp_server.describe_schema_payload()

    assert payload["requested_kind"] is None
    assert "requested_write_intent" not in payload
    assert "sections" not in payload
    for section in ("kinds", "violation_policy", "write_intents", "relationships"):
        assert section in payload
    assert all("minimal_example" in kind for kind in payload["kinds"])
    assert all("required_arguments" in intent for intent in payload["write_intents"])


def test_describe_schema_sections_keep_relationships_and_errors_independent() -> None:
    relationships = mcp_server.describe_schema_payload(sections=["relationships"])
    errors = mcp_server.describe_schema_payload(sections=["errors"])
    combined = mcp_server.describe_schema_payload(sections=["relationships", "errors"])

    assert relationships["sections"] == ["relationships"]
    assert "violation_policy" not in relationships
    assert "rejection_policy" not in relationships["relationships"]
    assert all(
        "violations" not in field
        for relationship_type in relationships["relationships"]["types"]
        for field in relationship_type["metadata"]["fields"]
    )

    assert errors["sections"] == ["errors"]
    assert "relationships" not in errors
    assert errors["relationship_errors"]["rejection_policy"]["rejections"]
    assert errors["relationship_errors"]["metadata_field_violations"]

    assert combined["relationships"] == relationships["relationships"]
    assert combined["relationship_errors"] == errors["relationship_errors"]


def test_unscoped_describe_schema_keeps_the_historical_payload_byte_for_byte() -> None:
    """New section filtering must not alter the established unscoped contract."""
    projection = mcp_server.object_schema_projection()
    expected = {
        **projection,
        "requested_kind": None,
        "write_intents": mcp_server._write_intents(None),
        "relationships": mcp_server.relationship_projection(None),
    }

    assert mcp_server.describe_schema_payload() == expected


def test_an_unknown_schema_section_is_rejected_by_the_published_tool_schema() -> None:
    with pytest.raises(ToolInputError):
        call_tool("blockwart.describe_schema", {"sections": ["everything"]})


def _schema_call(arguments: dict) -> dict:
    response = call_tool("blockwart.describe_schema", arguments)
    return json.loads(response["content"][0]["text"])


def _relation_type_details(arguments: dict) -> list[dict]:
    with pytest.raises(ToolInputError) as raised:
        call_tool("blockwart.describe_schema", arguments)
    return raised.value.details


def test_describe_schema_relation_type_input_schema_is_the_registry() -> None:
    from blockwart.domain.relationships import RELATIONSHIP_TYPES

    schema = next(t for t in TOOLS if t["name"] == "blockwart.describe_schema")["inputSchema"]
    assert schema["properties"]["relation_type"]["enum"] == list(RELATIONSHIP_TYPES)
    assert "relation_type" not in schema.get("required", [])


def test_describe_schema_relation_type_returns_only_that_type() -> None:
    from blockwart.domain.relationship_projection import relationship_type_projection
    from blockwart.domain.relationships import (
        RELATIONSHIP_RULES,
        RELATIONSHIP_TYPES,
        allowed_endpoint_pairs,
    )

    accepting = [
        t for t in RELATIONSHIP_TYPES if any("device" in pair for pair in allowed_endpoint_pairs(t))
    ]
    assert accepting
    for relation_type in accepting:
        payload = _schema_call(
            {"kind": "device", "sections": ["relationships"], "relation_type": relation_type}
        )
        relationships = payload["relationships"]
        assert payload["requested_relation_type"] == relation_type
        assert payload["sections"] == ["relationships"]
        assert [t["relation_type"] for t in relationships["types"]] == [relation_type]
        assert relationships["types"][0]["direction"]["directed_pairs"]
        assert relationships["types"][0] == {
            **relationship_type_projection(relation_type),
            "metadata": {
                **relationship_type_projection(relation_type)["metadata"],
                "fields": relationships["types"][0]["metadata"]["fields"],
            },
        }
        rule = RELATIONSHIP_RULES[relation_type]
        assert [p["name"] for p in relationships["endpoint_predicates"]] == [
            rule.endpoint_predicate_name
        ]
        assert [g["rule"] for g in relationships["graph_rules"]] == sorted(rule.graph_rules)
        # The closed vocabulary is never narrowed.
        assert relationships["relation_types"] == list(RELATIONSHIP_TYPES)
        assert "rejection_policy" not in relationships


def test_describe_schema_relation_type_leaves_errors_independent() -> None:
    both = _schema_call({"sections": ["relationships", "errors"], "relation_type": "hosts"})
    errors = _schema_call({"sections": ["errors"]})
    assert both["relationship_errors"] == errors["relationship_errors"]
    assert [t["relation_type"] for t in both["relationships"]["types"]] == ["hosts"]


def test_describe_schema_unknown_relation_type_is_a_field_accurate_error() -> None:
    details = _relation_type_details({"relation_type": "friends_with"})
    assert [(d["location"], d["code"]) for d in details] == [("relation_type", "value_not_allowed")]
    assert "friends_with" not in json.dumps(details)


def test_describe_schema_unknown_relation_type_via_runtime_check() -> None:
    with pytest.raises(ToolInputError) as raised:
        mcp_server.describe_schema_payload(relation_type="friends_with")
    assert [d["location"] for d in raised.value.details] == ["relation_type"]


def test_describe_schema_kind_incompatible_relation_type_is_rejected_not_broadened() -> None:
    from blockwart.domain.relationships import RELATIONSHIP_TYPES, allowed_endpoint_pairs

    mismatched = [
        (kind, t)
        for kind in mcp_server.ALL_OBJECT_KINDS
        for t in RELATIONSHIP_TYPES
        if not any(kind in pair for pair in allowed_endpoint_pairs(t))
    ]
    assert mismatched, "registry has no kind/type mismatch to exercise"
    for kind, relation_type in mismatched:
        details = _relation_type_details(
            {"kind": kind, "sections": ["relationships"], "relation_type": relation_type}
        )
        assert [(d["location"], d["code"]) for d in details] == [
            ("relation_type", "value_not_allowed")
        ]


def test_describe_schema_relation_type_requires_the_relationships_section() -> None:
    details = _relation_type_details(
        {"sections": ["object_fields", "errors"], "relation_type": "hosts"}
    )
    assert [(d["location"], d["code"]) for d in details] == [("relation_type", "field_not_allowed")]


def test_describe_schema_relation_type_without_sections_uses_the_complete_scope() -> None:
    payload = _schema_call({"relation_type": "hosts"})
    assert payload["sections"] == list(mcp_server.SCHEMA_SECTIONS)
    assert [t["relation_type"] for t in payload["relationships"]["types"]] == ["hosts"]


def test_describe_schema_other_invalid_arguments_stay_opaque() -> None:
    assert _relation_type_details({"sections": ["everything"]}) == []
    assert _relation_type_details({"kind": "nonsense", "relation_type": "hosts"}) == []


def test_describe_schema_relation_type_keeps_unfiltered_results_unchanged() -> None:
    assert mcp_server.describe_schema_payload(relation_type=None) == (
        mcp_server.describe_schema_payload()
    )
    assert mcp_server.relationship_projection("device", None) == (
        mcp_server.relationship_projection("device")
    )


def test_describe_schema_relation_type_size_comparison(capsys) -> None:
    """Synthetic size evidence: the filter is a strict reduction of the kind-scoped read."""
    scenarios = {
        "complete (no scope)": {},
        "kind=device, sections=[relationships]": {
            "kind": "device",
            "sections": ["relationships"],
        },
        "kind=device, sections=[relationships], relation_type=attached_to": {
            "kind": "device",
            "sections": ["relationships"],
            "relation_type": "attached_to",
        },
    }
    sizes = {}
    with capsys.disabled():
        print("\ndescribe_schema relation_type size comparison (compact JSON, bytes / ~tokens@4B):")
        for label, arguments in scenarios.items():
            text = json.dumps(_schema_call(arguments), separators=(",", ":"))
            sizes[label] = len(text.encode())
            print(f"  {label}: {sizes[label]} bytes / ~{sizes[label] // 4} tokens")
    complete, kind_scoped, filtered = sizes.values()
    assert filtered < kind_scoped < complete
