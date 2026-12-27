"""Success payloads stay ordinary, deterministic JSON on both MCP transports."""

from __future__ import annotations

import json

from blockwart.mcp.server import call_tool


def test_compact_result_preserves_json_values_and_whitespace_inside_strings() -> None:
    data = {"z": [True, None, 42, {"text": "  Größe:  2,  3\n\t "}], "a": []}

    result = call_tool(
        "blockwart.get_object_context", {"object_id": "demo"}, fetcher=lambda *_: data
    )
    expected = {"query": "demo", "count": 1, "objects": [data]}

    assert result["isError"] is False
    (content,) = result["content"]
    assert content["type"] == "text"
    assert json.loads(content["text"]) == expected
    assert content["text"] == json.dumps(expected, sort_keys=True, separators=(",", ":"))
