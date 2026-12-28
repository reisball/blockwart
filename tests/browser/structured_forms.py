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
from blockwart.services.catalog import get_object, upsert_object


def test_structured_forms(alembic_database):
    commands = ["\n  first\r\nsecond\n", "  other\nline  "]
    procedure = [
        {"id": f"c{i}", "title": "Check", "expected_effect": "None", "command": command}
        for i, command in enumerate(commands)
    ]
    # Same displayed command, different stored bytes: ID and order cannot disambiguate edits.
    rows = [
        {**procedure[0], "id": f"c{i}", "command": command}
        for i, command in enumerate(["first\nsecond\n", "first\r\nsecond\n", "first\nsecond\r\n"])
    ]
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
                    "steps": procedure,
                    "rollback": procedure,
                    "recovery": procedure,
                },
            ),
            (
                "renumber",
                "runbook",
                {
                    "runbook_status": "draft",
                    "approval_required": False,
                    "steps": rows,
                    "rollback": rows,
                    "recovery": rows,
                },
            ),
            ("legacy", "system", {"platform": "KVM"}),
            ("replace", "system", {"platform": "KVM"}),
            ("sensor", "device", {"device": {"category": "sensor"}}),
            ("study", "project", {"category": "research", "project_status": "planned"}),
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
    with alembic_database.sessions() as session:
        study = get_object(session, "study").data
        assert study["current_summary"] == "No findings yet" and "findings" not in study
        manual = get_object(session, "manual").data
        for table in ("steps", "rollback", "recovery"):
            expected = commands if table != "rollback" else [commands[0], "\r\n  edited  \r\n"]
            assert [row["command"] for row in manual[table]] == expected
        renumber = get_object(session, "renumber").data
        assert renumber["purpose"] == "Renumbered"
        for table in ("steps", "rollback", "recovery"):
            assert renumber[table] == [
                {**rows[2], "id": "c1"},
                {**rows[1], "id": "updated"},
                {**rows[0], "command": "first\r\nsecond\r\n"},
            ]
        legacy = get_object(session, "legacy")
        assert legacy.summary == "Changed" and "platform" not in legacy.data
        assert get_object(session, "replace").data["platform"] == "VM"
