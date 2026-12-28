"""Opt-in Playwright flows; run explicitly with pytest tests/browser/catalog.py."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn

from blockwart.config import Settings
from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.main import create_app
from blockwart.models import Relationship
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import upsert_object
from blockwart.services.identity import create_human_principal


def seed(session):
    create_human_principal(
        session,
        login="operator",
        display_name="Operator",
        password="synthetic-browser-password",
        catalog_role=CatalogRole.CATALOG_OWNER,
    )
    viewer = create_human_principal(
        session, login="reader", display_name="Reader", password="synthetic-browser-password"
    )
    for key, kind, label in [
        ("edge-a", "host", "Edge A"),
        ("edge-b", "host", "Edge B " + "Fertigungssteuerung" * 6),
        ("runtime", "system", "Runtime"),
        ("web", "service", "Web"),
        ("db", "service", "Database"),
        ("plan", "project", "Rollout"),
        ("spare", "host", "Unlinked spare"),
    ]:
        data = {"schema_version": 1}
        if kind == "project":
            data.update(category="implementation", project_status="planned")
        upsert_object(
            session,
            CatalogObjectIn(id=key, kind=kind, label=label, data=data),
            write_audit=False,
        )
        create_object_grant(
            session, principal_id=viewer.id, object_id=key, role=Role.VIEWER, scope=GrantScope.SELF
        )
    for source, target in [
        ("host:edge-b", "system:runtime"),
        ("system:runtime", "service:web"),
        ("host:edge-a", "service:db"),
    ]:
        session.add(Relationship(from_ref=source, relation_type="hosts", to_ref=target))


def test_catalog_browser(alembic_database):
    with alembic_database.sessions.begin() as session:
        seed(session)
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
