"""Opt-in Playwright journeys across pages; see docs/ci.md."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from catalog import seed
from sqlalchemy import select

from blockwart.config import Settings
from blockwart.domain.auth import GrantScope, Role
from blockwart.main import create_app
from blockwart.models import Principal
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object


def test_navigation_browser(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
        upsert_object(session, CatalogObjectIn(
            id="switch", kind="network", label="Switch",
            data={"schema_version": 1, "network": {"category": "switch"}},
        ))
        create_relationship(
            session, from_ref="host:edge-a", relation_type="attached_to",
            to_ref="network:switch", metadata={"link_kind": "ethernet", "primary": True},
        )
        operator = session.scalar(select(Principal.id).where(Principal.login == "operator"))
        create_object_grant(
            session, principal_id=operator, object_id="edge-a",
            role=Role.OWNER, scope=GrantScope.SELF,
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
