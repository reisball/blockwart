"""Read-only graph discovery and transport, without a live catalog."""

import asyncio
import json
from io import BytesIO
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from blockwart.db.graph_types import builtin_types
from blockwart.mcp import server

TOOL = "blockwart.query_graph"


def test_graph_discovery_only_advertises_canonical_filters() -> None:
    tool = next(t for t in asyncio.run(server.list_tools()) if t.name == TOOL)
    assert tool.annotations.readOnlyHint and not tool.annotations.destructiveHint
    assert tool.inputSchema["required"] == ["start_ref"]
    assert tool.inputSchema["additionalProperties"] is False
    props = tool.inputSchema["properties"]
    assert props["direction"]["enum"] == ["outgoing", "incoming", "both", "impact"]
    assert {k: v["default"] for k, v in props.items() if "default" in v} == {
        "direction": "outgoing",
        "depth": 2,
        "max_paths": 256,
        "max_nodes": 512,
        "timeout_ms": 2000,
    }
    registered = {row["type_key"] for row in builtin_types() if "inverse" in row["definition"]}
    assert set(props["relations"]["items"]["enum"]) == registered | {
        "catalog.references",
        "project.references",
        "project.contains",
        "project.evidence_binding",
        "project.parent",
    }


def test_graph_get_omits_unspecified_filters_and_budgets() -> None:
    fetch = Mock(return_value={})
    server.call_tool(TOOL, {"start_ref": "host:abc"}, fetcher=fetch)
    fetch.assert_called_once_with("/api/v1/graph", {"start_ref": "host:abc"})


def test_graph_get_repeats_relations_and_preserves_public_paths(monkeypatch) -> None:
    source = {"ref": "project:p", "record_id": "doc", "record_kind": "page", "revision": 3}
    target = {**source, "record_id": "req", "record_kind": "item", "revision": 5}
    args = {
        "start_ref": target["ref"],
        "record_id": target["record_id"],
        "direction": "incoming",
        "relations": ["project.documents", "project.references"],
        "depth": 4,
        "max_paths": 1,
        "max_nodes": 2,
        "timeout_ms": 5000,
    }
    step = {
        "source": source,
        "target": target,
        "origin": source,
        "relation": "project.documents",
        "incoming": True,
        "target_version": 4,
    }
    payload = {
        "start_ref": target["ref"],
        "direction": "incoming",
        "nodes": [source],
        "paths": [[step]],
        "truncated": ["paths"],
        "observed": False,
    }
    http = Mock(return_value=payload)
    monkeypatch.setattr(server, "_http_json", http)
    result = server.call_tool(TOOL, args, base_url="https://example.invalid")
    http.assert_called_once()
    method, url = http.call_args.args
    assert method == "GET" and http.call_args.kwargs["write_operation"] is False
    assert urlsplit(url).path == "/api/v1/graph"
    assert parse_qs(urlsplit(url).query, keep_blank_values=True) == {
        k: v if k == "relations" else [str(v)] for k, v in args.items()
    }
    assert not result["isError"]
    assert json.loads(result["content"][0]["text"]) == payload


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"start_ref": "abc"},
        {"start_ref": "unknown:abc"},
        {"start_ref": "host:"},
        {"start_ref": "host:abc", "record_id": ""},
        {"start_ref": "host:abc", "direction": "inverse"},
        {"start_ref": "host:abc", "relations": "catalog.hosts"},
        {"start_ref": "host:abc", "relations": ["depends_on"]},
        {"start_ref": "host:abc", "relations": ["catalog.hosted_by"]},
        {"start_ref": "host:abc", "relations": ["project.contains"] * 33},
        {"start_ref": "host:abc", "expected_instance": "private"},
        {"start_ref": "host:abc", "depth": True},
        {"start_ref": "host:abc", "depth": 0},
        {"start_ref": "host:abc", "depth": 5},
        {"start_ref": "host:abc", "max_paths": 0},
        {"start_ref": "host:abc", "max_paths": 257},
        {"start_ref": "host:abc", "max_nodes": 1},
        {"start_ref": "host:abc", "max_nodes": 513},
        {"start_ref": "host:abc", "timeout_ms": 0},
        {"start_ref": "host:abc", "timeout_ms": 5001},
    ],
)
def test_graph_rejects_bad_arguments_before_io(arguments) -> None:
    fetch = Mock()
    result = asyncio.run(server.execute_tool(TOOL, arguments, fetcher=fetch))
    fetch.assert_not_called()
    assert result.isError
    assert json.loads(result.content[0].text)["error"]["code"] == "invalid_arguments"


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "not_found"), (422, "validation_error"), (503, "service_unavailable")],
)
def test_graph_keeps_public_api_errors(monkeypatch, status, code) -> None:
    monkeypatch.delenv(server.API_TOKEN_ENV, raising=False)
    monkeypatch.delenv(server.API_TOKEN_FILE_ENV, raising=False)
    monkeypatch.setenv("BLOCKWART_API_BASE_URL", "https://example.invalid")
    error = {"code": code, "message": "Graph query failed."}
    body = json.dumps({"error": error, "internal": "private"}).encode()
    opener = Mock()
    opener.open.side_effect = HTTPError("https://example.invalid", status, "", {}, BytesIO(body))
    monkeypatch.setattr(server, "build_opener", lambda *_: opener)
    result = asyncio.run(
        server.execute_tool(TOOL, {"start_ref": "host:abc"}, correlation_id="graph-test")
    )
    assert result.isError
    assert json.loads(result.content[0].text) == {
        "error": {**error, "correlation_id": "graph-test"}
    }
