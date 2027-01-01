"""Shared controls in CI; run explicitly with pytest tests/browser/inventory.py."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from catalog import seed

from blockwart.config import Settings
from blockwart.main import create_app
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_human_principal


def test_inventory_browser(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
        create_human_principal(
            session, login="empty", display_name="No grants", password="synthetic-browser-password"
        )
        upsert_object(session, CatalogObjectIn(
            id="gate-demo", kind="service", label="Application",
            data={"schema_version": 1, "endpoints": [
                {"id": "public", "type": "web", "url": "https://demo.example.test/data",
                 "exposure": "public"},
                {"id": "local", "type": "api", "url": "http://app.example.test:8081/inside",
                 "exposure": "lan"},
            ]},
        ))
        upsert_object(session, CatalogObjectIn(
            id="screen", kind="host", label="Screen",
            data={"schema_version": 1, "labels": ["role:tv", "room:Studio"]},
        ))
        upsert_object(session, CatalogObjectIn(
            id="check", kind="runbook", label="Check storage",
            data={"schema_version": 1, "runbook_status": "draft", "approval_required": False,
                  "steps": [{"id": "disk", "title": "Check space",
                             "expected_effect": "Free space"}]},
        ))
    app = create_app(
        Settings(
            _env_file=None,
            database_url=alembic_database.database_url,
            monitoring_poller_enabled=False,
            release_monitoring_poller_enabled=False,
        )
    )
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            subprocess.run(
                [
                    "node",
                    Path(__file__).with_suffix(".js"),
                    f"http://127.0.0.1:{sock.getsockname()[1]}",
                ],
                check=True,
                timeout=120,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
