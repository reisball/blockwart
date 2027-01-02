"""Boot the packaged Linux server in isolation, using only files from the ZIP."""

import json
import os
import select
import socket
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

assert __debug__
os.umask(0o077)
http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
with tempfile.TemporaryDirectory(prefix="Blockwart CI ") as tmp:
    with zipfile.ZipFile("Blockwart-lokal.zip") as archive:
        archive.extractall(tmp)
    root = Path(tmp) / "Blockwart"
    assert (root / "LICENSE").is_file()
    assert not (root / "runtime").exists()
    subprocess.run([sys.executable, "tests/docs.py"], cwd=root, check=True)
    for folder in ("agents", "deploy", "deploy/linux", "deploy/windows"):
        for source in (root / folder).iterdir():
            if source.is_file():
                assert (root / source.name).read_bytes() == source.read_bytes(), source
    binary = root / "bin/blockwart-mcp"
    binary.chmod(0o700)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    env = {"BW_PORT": str(port), "BW_DIR": str(root / "runtime")}

    def post(path, body, token=""):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token:
            headers["Authorization"] = "Bearer " + token
        req = urllib.request.Request(url + path, json.dumps(body).encode(), headers)
        with http.open(req, timeout=10) as response:
            return json.load(response)

    with subprocess.Popen([binary], cwd=root, env=env, stdout=subprocess.PIPE) as proc:
        try:
            assert select.select([proc.stdout], [], [], 30)[0], "no startup message"
            assert proc.stdout.readline().decode().strip() == "Blockwart " + url
            assert post("api/status", {}) == {"ready": True, "setup": True}
            for path in (
                "index.html",
                "app.js",
                "app.css",
                "SKILL.md",
                "example.json",
                "plattenblick.svg",
            ):
                with http.open(
                    url if path == "index.html" else url + path, timeout=5
                ) as res:
                    assert res.read() == (root / "dist" / path).read_bytes(), path
            try:
                http.open(url + "setup.key", timeout=5)
            except urllib.error.HTTPError as error:
                assert error.code == 404
            else:
                raise AssertionError("Setup key served over HTTP")
            key = root / "runtime/setup.key"
            session = post(
                "api/login",
                {
                    "name": "Smoke",
                    "password": "Synthetic-only-123",
                    "setup": key.read_text(),
                },
            )["session"]
            assert not key.exists()
            token = post(
                "api/account",
                {
                    "name": "Reader",
                    "kind": "agent",
                    "role": "reader",
                    "token": {"mode": "read", "label": "fixture", "days": 1},
                },
                session,
            )["token"]["value"]
            result = post(
                "mcp",
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "smoke", "version": "1"},
                    },
                },
                token,
            )["result"]
            package = tomllib.loads((root / "Cargo.toml").read_text())["package"]
            assert result["serverInfo"] == {k: package[k] for k in ("name", "version")}
            print("OK packaged UI, isolated setup, MCP identity", package["version"])
        finally:
            proc.terminate()
            proc.wait(timeout=15)
