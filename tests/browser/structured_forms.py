"""Opt-in native browser exercise of the catalog wire format; see docs/ci.md."""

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


def test_structured_forms(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
        for key, kind, fields in [
            (
                "manual",
                "runbook",
                {
                    "runbook_status": "draft",
                    "approval_required": False,
                    "applies_to": ["host:edge-a"],
                },
            ),
            ("sensor", "device", {"device": {"category": "sensor"}}),
        ]:
            upsert_object(
                session,
                CatalogObjectIn(
                    id=key,
                    kind=kind,
                    label=key,
                    data={"schema_version": 1, **fields},
                ),
            )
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
