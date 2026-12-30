"""Opt-in site, network table and route focus checks."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from catalog import seed
from network_sites_support import add_sites

from blockwart.config import Settings
from blockwart.main import create_app
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import create_relationship, upsert_object


def test_site_browser(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
        add_sites(session)
        upsert_object(session, CatalogObjectIn(
            id="extra", kind="network", label="Second overlay",
            data={"network": {"category": "segment", "topology_v1": {"role": "overlay"}}},
        ))
        create_relationship(
            session, from_ref="host:desk", relation_type="member_of", to_ref="network:extra",
            metadata={"memberships": [{"kind": "overlay", "interface": "vpn1"}]},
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
