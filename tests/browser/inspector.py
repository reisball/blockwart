"""Opt-in browser proof of the UI 08 section editors and compact toolbar."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from catalog import seed
from network_sites_support import add_sites
from safe_ui_support import seed_safe

from blockwart.config import Settings
from blockwart.main import create_app
from blockwart.models import Relationship


def test_inspector_browser(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
        add_sites(session)
        seed_safe(session, "test-ref")
        session.add(Relationship(
            from_ref="service:web", relation_type="depends_on", to_ref="service:db"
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
