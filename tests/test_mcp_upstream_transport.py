"""Simulate stdio wrapper transport failures without contacting the API."""

import asyncio
import json
import sys
from http.client import IncompleteRead, RemoteDisconnected
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest

from blockwart.mcp import server


@pytest.fixture(
    params=["open", "wrapped", "disconnect", "read", "incomplete", "short", "error_body"]
)
def attempts(request, monkeypatch):
    calls = []

    class BrokenResponse(BytesIO):
        headers = {"Content-Length": "50"}

        def read(self, *args):
            if request.param == "short":
                return b"{}"
            if request.param == "incomplete":
                raise IncompleteRead(b"private-marker")
            raise TimeoutError("private-marker")

    class Opener:
        def open(self, req, timeout):
            calls.append(req.get_method())
            if request.param == "open":
                raise TimeoutError("private-marker")
            if request.param == "wrapped":
                raise URLError(TimeoutError("private-marker"))
            if request.param == "disconnect":
                raise RemoteDisconnected("private-marker")
            if request.param == "error_body":
                raise HTTPError(req.full_url, 503, "failed", {}, BrokenResponse())
            return BrokenResponse()

    monkeypatch.setattr(server, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(server, "_api_token", lambda: None)
    monkeypatch.setenv("BLOCKWART_API_BASE_URL", "https://example.invalid")
    return calls


@pytest.mark.parametrize(
    ("name", "arguments", "method", "write"),
    [
        ("search", {}, "GET", False),
        ("get_object_contexts", {"object_ids": ["demo"]}, "POST", False),
        (
            "add_comment",
            {"object_id": "demo", "body": "Example", "idempotency_key": "test-comment-0001"},
            "POST",
            True,
        ),
        ("delete_object", {"object_id": "demo", "if_match": '"rev-2"'}, "DELETE", True),
    ],
)
def test_tool_reports_lost_response_without_replaying(
    attempts, caplog, name, arguments, method, write
):
    result = asyncio.run(
        server.execute_tool(f"blockwart.{name}", arguments, correlation_id="transport-test")
    )
    assert attempts == [method]
    assert result.isError
    assert "private-marker" not in result.model_dump_json() + caplog.text
    error = json.loads(result.content[0].text)["error"]
    assert error["code"] == "upstream_unavailable"
    assert error["correlation_id"] == "transport-test"
    assert ("Write outcome is unknown" in error["message"]) is write
    assert ("before retrying" in error["message"]) is write


_RESEARCH_LINK = {
    "kind": "research_link",
    "relation": "promote",
    "source_project_id": "source",
    "source_record_id": "01234567-89ab-cdef-0123-456789abcdef",
    "source_version": 1,
    "new_task_title": "Check result",
}


@pytest.mark.parametrize(
    ("record", "write"),
    [
        (_RESEARCH_LINK, False),
        ({**_RESEARCH_LINK, "preview": True}, False),
        ({**_RESEARCH_LINK, "preview": False}, True),
        ({"kind": "page", "title": "Notes"}, True),
    ],
)
def test_project_save_failure_uses_effective_write_intent(attempts, record, write):
    result = asyncio.run(
        server.execute_tool(
            "blockwart.save_project_record",
            {
                "object_id": "home",
                "record": record,
                "if_match": '"rev-2"',
                "idempotency_key": "test-project-save-0001",
            },
            correlation_id="transport-test",
        )
    )
    assert attempts == ["POST"]
    assert result.isError
    error = json.loads(result.content[0].text)["error"]
    assert error["code"] == "upstream_unavailable"
    assert ("Write outcome is unknown" in error["message"]) is write


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ([], "unknown"),
        (23, "unknown"),
        ("not an object", "unknown"),
        (False, "unknown"),
        (None, "unknown"),
        ({"tool_count": 1}, "unknown"),
        (server.local_contract_metadata(), "compatible"),
        ({**server.local_contract_metadata(), "contract_version": "different"}, "incompatible"),
    ],
)
def test_doctor_checks_json_shape(monkeypatch, capsys, tmp_path, metadata, expected):
    calls = []

    class Response(BytesIO):
        headers = {}

    class Opener:
        def open(self, req, timeout):
            calls.append((req.get_method(), req.selector))
            return Response(json.dumps(metadata).encode())

    monkeypatch.setattr(server, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(server, "_api_token", lambda: None)
    monkeypatch.setenv("BLOCKWART_API_BASE_URL", "https://example.invalid")
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps(server.TOOLS))
    argv = ["blockwart-mcp", "--doctor", "--runtime-catalog", str(catalog)]
    monkeypatch.setattr(sys, "argv", argv)
    server.main()
    stdout, stderr = capsys.readouterr()
    assert calls == [("GET", "/api/v1/mcp-contract")]
    assert not stderr
    report = json.loads(stdout)
    assert report["api_status"] == expected
    assert report["local"] == server.local_contract_metadata()
    assert report["runtime_catalog_status"] == "compatible"


def test_doctor_reports_unknown_without_traceback(attempts, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["blockwart-mcp", "--doctor"])
    server.main()
    stdout, stderr = capsys.readouterr()
    assert attempts == ["GET"]
    assert not stderr
    assert "private-marker" not in stdout
    assert json.loads(stdout)["api_status"] == "unknown"


def test_followup_read_failure_does_not_repeat_creation(attempts):
    writes = []

    def create(method, path, body, headers):
        writes.append(method)
        return {"changed": True}

    result = asyncio.run(
        server.execute_tool(
            "blockwart.create_child",
            {
                "parent_id": "parent",
                "idempotency_key": "test-create-0001",
                "object": {
                    "id": "demo",
                    "kind": "service",
                    "label": "Demo",
                    "data": {"schema_version": 1},
                },
            },
            requester=create,
        )
    )
    assert writes == ["POST"] and attempts == ["GET"]
    assert result.isError and "Write outcome is unknown" in result.content[0].text


@pytest.mark.parametrize("declared_length", ["100", "80000"])
def test_short_http_error_preserves_unknown_write_outcome(monkeypatch, declared_length):
    calls = []

    class Opener:
        def open(self, req, timeout):
            calls.append(req.get_method())
            # Even valid JSON is not authoritative when the response ended early.
            body = BytesIO(b'{"error":{"code":"conflict","message":"private-marker"}}')
            headers = {"Content-Length": declared_length}
            raise HTTPError(req.full_url, 409, "Conflict", headers, body)

    monkeypatch.setattr(server, "build_opener", lambda *args: Opener())
    monkeypatch.setattr(server, "_api_token", lambda: None)
    monkeypatch.setenv("BLOCKWART_API_BASE_URL", "https://example.invalid")
    result = asyncio.run(
        server.execute_tool(
            "blockwart.delete_object",
            {"object_id": "demo", "if_match": '"rev-2"'},
            correlation_id="transport-test",
        )
    )
    assert calls == ["DELETE"]
    assert result.isError
    assert "private-marker" not in result.model_dump_json()
    error = json.loads(result.content[0].text)["error"]
    assert error["code"] == "upstream_unavailable"
    assert error["correlation_id"] == "transport-test"
    assert "Write outcome is unknown" in error["message"]
    assert "before retrying" in error["message"]


def test_http_error_read_cap_is_not_premature_eof():
    body = BytesIO(b"x" * 80000)
    headers = {"Content-Length": "80000"}
    with HTTPError("https://example.invalid", 503, "failed", headers, body) as exc:
        assert server._translate_http_error(exc).code == "upstream_http_error"
        assert body.tell() == 65537
