"""Shared serialization for MCP successes and complete SDK result budgets."""

import json

from mcp.types import CallToolResult

from blockwart.mcp.tool_support import JSON


def success_result(payload: JSON) -> JSON:
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(payload, sort_keys=True, separators=(",", ":")),
            }
        ],
        "isError": False,
    }


def result_size(result: JSON) -> int:
    # Count the actual envelope, including escaping of the inner JSON text.
    wire = CallToolResult.model_validate(result).model_dump_json(
        by_alias=True, exclude_none=True,
    )
    return len(wire.encode("utf-8"))
