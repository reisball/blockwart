"""Measure the SDK result, not a document estimate or a client's character count."""

import json

import pytest
from mcp.types import CallToolResult
from test_object_context_batch import restricted_client as restricted_client
from test_object_context_batch import session_factory as session_factory

from blockwart.mcp.server import ToolInputError, call_tool
from blockwart.models import CatalogObject


def _size(result):
    return len(
        CallToolResult.model_validate(result)
        .model_dump_json(
            by_alias=True,
            exclude_none=True,
        )
        .encode()
    )


def _read(client, ids, **options):
    def request(method, path, body, headers):
        assert "max_result_bytes" not in body
        response = client.post(path, json=body)
        assert response.status_code == 200
        return response.json()

    return call_tool(
        "blockwart.get_object_contexts", {"object_ids": ids, **options}, requester=request
    )


def _body(result):
    return json.loads(result["content"][0]["text"])


def test_complete_serialization_or_retry(restricted_client, session_factory):
    client, _ = restricted_client
    with session_factory.begin() as session:
        for key in ("alpha", "beta"):
            session.get(CatalogObject, key).summary = '短"\\\n' * 1700
    ids = ["beta", "gamma", "delta", "beta", "missing", "alpha"]
    baseline = _read(client, ids)
    objects = _body(baseline)["objects"]
    assert objects[0]["project_status"] is None
    assert [item["visibility"] for item in objects] == [
        "detail",
        "stub",
        "concealed",
        "concealed",
        "detail",
    ]
    assert objects[0]["etag"] and objects[-1]["etag"]
    assert _size(baseline) > 48_000
    for extra in (0, 1):
        assert _read(client, ids, max_result_bytes=_size(baseline) + extra) == baseline
    for budget in (512, 48_000, _size(baseline) - 1):
        rejected = _read(client, ids, max_result_bytes=budget)
        assert rejected["isError"] and _size(rejected) <= budget
        assert _body(rejected)["error"]["code"] == "batch_result_too_large"
        assert not any(key in str(rejected) for key in [*ids, "短", "etag"])
    assert _read(client, ["alpha", "delta"], max_result_bytes=512) == _read(
        client,
        ["alpha", "missing"],
        max_result_bytes=512,
    )
    ordered = list(dict.fromkeys(ids))
    recovered = []
    for group in (ordered[:3], ordered[3:]):
        result = _read(client, group, max_result_bytes=48_000)
        assert not result["isError"] and _size(result) <= 48_000
        recovered.extend(_body(result)["objects"])
    assert recovered == objects
    narrow = _read(
        client, ids, max_result_bytes=48_000, projection="context", fields=["monitoring"]
    )
    assert not narrow["isError"] and _size(narrow) < 48_000
    assert "detail" not in _body(narrow)["objects"][0]

    for group in (ordered[:3], ordered[3:]):
        page = _body(_read(client, group, projection="compact", max_result_bytes=48_000))
        for projected in page["objects"]:
            original = next(o for o in objects if o["id"] == projected["id"])
            if original["visibility"] != "concealed":
                permissions = page["capability_sets"][projected["capability_set"]]
                assert permissions == original["capabilities"]


def test_single_terminal_error_and_minimum(restricted_client):
    client, _ = restricted_client
    result = _read(client, ["alpha", "alpha"], max_result_bytes=512)
    assert result["isError"] and _size(result) <= 512
    assert _body(result)["error"]["code"] == "object_result_too_large"
    for size in (511, 262145, True, "1000"):
        with pytest.raises(ToolInputError):
            _read(client, ["alpha"], max_result_bytes=size)
