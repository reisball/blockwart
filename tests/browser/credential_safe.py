"""Opt-in Safe flow. Only synthetic principals, an in-memory Safe and a mock clipboard."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from safe_ui_support import fake_safe, seed_safe

from blockwart.config import Settings
from blockwart.domain.auth import GrantScope, Role
from blockwart.main import create_app
from blockwart.services.access import create_object_grant
from blockwart.services.identity import create_human_principal


def test_safe_browser(alembic_database, monkeypatch):
    versions = []
    calls = fake_safe(monkeypatch, versions)
    with alembic_database.sessions.begin() as session:
        seed_safe(session, "synthetic-safe")
        for login, role in (("reader", Role.REFERENCE_CONTENT_READER),
                            ("writer", Role.REFERENCE_CONTENT_EDITOR),
                            ("viewer", Role.VIEWER)):
            human = create_human_principal(
                session, login=login, display_name=login, password="synthetic-browser-password",
            )
            create_object_grant(
                session, principal_id=human.id, object_id="synthetic-safe",
                role=role, scope=GrantScope.SELF,
            )
    app = create_app(Settings(
        _env_file=None, database_url=alembic_database.database_url,
        safe_url="https://example.invalid", safe_auth_file="/synthetic-489",
        monitoring_poller_enabled=False, release_monitoring_poller_enabled=False,
    ))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            subprocess.run(
                ["node", Path(__file__).with_suffix(".js"),
                 f"http://127.0.0.1:{sock.getsockname()[1]}"],
                check=True, timeout=90,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
    assert [version.get("preset") for version in versions] == [
        "key", "login", "token", "other", None, "key",
    ]
    assert set(versions[0]["fields"]) == {"key", "passphrase"}
    assert versions[1]["fields"] == {"username": "sample", "password": "synthetic-password"}
    assert versions[2]["fields"] == {"token": "synthetic-token"}
    assert versions[3]["fields"] == {"example": "one\ntwo\n", "__proto__": "custom"}
    assert versions[4]["deleted"] is True
    assert versions[5]["fields"] == versions[0]["fields"]
    # Two explicit reveals, one history request and only one internal restore read.
    assert sum(method == "GET" for method, _ in calls) == 4
