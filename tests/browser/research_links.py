"""Opt-in browser journey with two disposable projects; see docs/ci.md."""

import socket
import subprocess
from pathlib import Path
from threading import Thread

import uvicorn
from catalog_root_support import root_client, root_state  # noqa: F401
from test_project_records import _save
from test_project_research import UI, body, page, study  # noqa: F401
from test_research_links import links
from test_research_links_ui import _destination

from blockwart.config import Settings
from blockwart.main import create_app


def test_research_links_browser(study, alembic_database):  # noqa: F811
    client, state = study
    idea = page(client, state, "First proposal", body("idea", reason="Original rationale"))
    workspace, home = _destination(client, state, "pilot", "page")
    _save(
        client, state,
        {"kind": "page", "title": "Second proposal", "body": body("idea", reason="New rationale")},
        record_id=idea["id"],
    ).raise_for_status()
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
                    f"{UI}/record/{idea['id']}",
                    workspace,
                    home,
                ],
                check=True,
                timeout=120,
            )
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()

    uses = links(client, state, idea).json()["items"]
    assert len(uses) == 3
    citations = {u["source"]["version"]: u for u in uses if u["relation"] == "cite"}
    assert citations[1]["superseded_by"] == {"home_version": 1, "source_version": 2}
    assert citations[2]["home"]["record_id"] == home
    (task,) = [u for u in uses if u["created_task"]]
    assert task["home"]["title"] == "Review terms & consent"
    assert task["source"]["version"] == 1
