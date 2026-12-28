"""Research links share project tools, but never replace a workspace record."""

import json
from unittest.mock import Mock

import pytest

from blockwart.mcp.server import ToolInputError, call_tool

GET = "blockwart.get_project_record"
SAVE = "blockwart.save_project_record"
READ_ARGS = {"object_id": "project a", "record_id": "P/1"}
WRITE_ARGS = {
    "object_id": "project a",
    "if_match": '"rev-7"',
    "idempotency_key": "research-link-001",
}
CITATION = {
    "kind": "research_link",
    "relation": "cite",
    "source_project_id": "project-b",
    "source_record_id": "00000000-0000-4000-8000-000000000001",
    "source_version": 2,
    "home_record_id": "00000000-0000-4000-8000-000000000002",
}
ROOT = "/api/v1/projects/project%20a/workspace"


def result(tool, args, **transport):
    response = call_tool(tool, args, correlation_id="research-link-001", **transport)
    assert response["isError"] is False
    return json.loads(response["content"][0]["text"])


@pytest.mark.parametrize(
    ("direction", "options"),
    [
        ("incoming", {}),
        ("outgoing", {"limit": 50, "cursor": "opaque+cursor", "version": 2147483647}),
        ("incoming", {"limit": 1, "version": 1}),
    ],
)
def test_read_links_instead_of_record(direction, options):
    fetch = Mock(return_value={"items": [], "next_cursor": None})
    args = {**READ_ARGS, "link_direction": direction, **options}
    assert result(GET, args, fetcher=fetch) == fetch.return_value
    fetch.assert_called_once_with(
        f"{ROOT}/research-links/P%2F1", {"direction": direction, "limit": 20, **options}
    )


@pytest.mark.parametrize(
    "options",
    [
        {"limit": 1},
        {"cursor": "opaque"},
        {"version": 1},
        {"link_direction": "both"},
        {"link_direction": "incoming", "limit": 0},
        {"link_direction": "incoming", "limit": 51},
        {"link_direction": "outgoing", "cursor": "x" * 2049},
        {"link_direction": "incoming", "version": 0},
        {"link_direction": "outgoing", "version": 2147483648},
    ],
)
def test_invalid_link_read_never_fetches(options):
    fetch = Mock()
    with pytest.raises(ToolInputError):
        call_tool(GET, {**READ_ARGS, **options}, fetcher=fetch)
    fetch.assert_not_called()


@pytest.mark.parametrize(
    "record",
    [
        CITATION,
        {**CITATION, "relation": "promote", "preview": False},
        {
            **CITATION,
            "relation": "promote",
            "home_record_id": None,
            "new_task_title": "Evaluate platform",
            "preview": True,
        },
    ],
)
def test_link_commands_preserve_body_and_project_write_headers(record):
    request = Mock(return_value={"preview": record.get("preview", True), "replayed": False})
    assert result(SAVE, {**WRITE_ARGS, "record": record}, requester=request) == request.return_value
    request.assert_called_once_with(
        "POST",
        f"{ROOT}/research-links",
        record,
        {
            "If-Match": '"rev-7"',
            "Idempotency-Key": "research-link-001",
            "X-Blockwart-Channel": "mcp",
            "X-Correlation-ID": "research-link-001",
        },
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"record_id": CITATION["home_record_id"]},
        {"record": {**CITATION, "source_version": 0}},
        {"record": {**CITATION, "relation": "depends_on"}},
        {"record": {**CITATION, "unknown": "not allowed"}},
        {"record": {**CITATION, "preview": "false"}},
    ],
)
def test_invalid_link_write_never_requests(patch):
    request = Mock()
    with pytest.raises(ToolInputError):
        call_tool(SAVE, {**WRITE_ARGS, "record": CITATION, **patch}, requester=request)
    request.assert_not_called()


def test_unqualified_get_and_page_replacement_use_original_routes():
    fetch = Mock(return_value={"title": "Original"})
    request = Mock(return_value={"title": "Replacement"})
    assert result(GET, READ_ARGS, fetcher=fetch) == fetch.return_value
    fetch.assert_called_once_with(f"{ROOT}/record/P%2F1", {})
    page = {"kind": "page", "title": "Replacement"}
    args = {**WRITE_ARGS, **READ_ARGS, "record": page}
    assert result(SAVE, args, requester=request) == request.return_value
    assert request.call_args.args[:3] == ("PUT", f"{ROOT}/page/P%2F1", page)
