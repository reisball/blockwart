from blockwart.mcp.server import TOOL_DEFINITIONS


def test_safe_annotation_covers_the_most_consequential_supported_action():
    tool = TOOL_DEFINITIONS["blockwart.credential_safe"]
    assert "delete" in tool["inputSchema"]["properties"]["action"]["enum"]
    assert tool["annotations"]["readOnlyHint"] is False
    assert tool["annotations"]["destructiveHint"] is True
