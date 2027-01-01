"""Local MCP stdio transport. The server authorizes each request again."""

import json
import os
import sys
from pathlib import Path
import urllib.request
from urllib.error import URLError


def main():
    # Each client can narrow its catalog without minting another token.
    # This is presentation only. The server independently checks permissions.
    selection = {
        v.strip().removeprefix("blockwart.")
        for v in os.environ.get("BW_TOOLS", "").split(",")
        if v.strip()
    }
    key = os.environ.get("BLOCKWART_TOKEN", "")
    if not key.startswith("bw_"):
        sys.exit("Missing BLOCKWART_TOKEN")
    config = Path(__file__).with_name("Port.txt")
    port = int(
        os.environ.get("BW_PORT")
        or (config.read_text("ascii") if config.is_file() else "39741")
    )
    url = f"http://127.0.0.1:{port}/mcp"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    version = "2025-11-25"
    for line in sys.stdin.buffer:
        msg = {}
        try:
            msg = json.loads(line)
            if not isinstance(msg, dict):
                raise ValueError()
            request = urllib.request.Request(
                url,
                data=line,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": version,
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {key}",
                },
            )
            with client.open(request, timeout=30) as reply:
                if reply.status == 202 or "id" not in msg:
                    continue
                result = json.load(reply)
        except (ValueError, TypeError):
            result = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Invalid JSON"},
            }
        except (URLError, TimeoutError, ConnectionError):
            if "id" not in msg:
                continue
            result = {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {
                    "code": -32001,
                    "message": "Blockwart unavailable or access denied",
                },
            }
        data = result.get("result")
        if isinstance(data, dict):
            if selection and "tools" in data:
                data["tools"] = [
                    t
                    for t in data["tools"]
                    if t["name"].removeprefix("blockwart.") in selection
                ]
            if msg.get("method") == "initialize" and "protocolVersion" in data:
                version = data["protocolVersion"]
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
