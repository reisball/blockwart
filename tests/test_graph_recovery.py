"""End-to-end forward recovery from actual PostgreSQL archives on disposable databases."""

import json
import os
import sqlite3
import subprocess
from contextlib import ExitStack, closing
from datetime import datetime
from uuid import uuid4

import pytest
from alembic import command
from catalog_root_support import _authorization
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import Session
from test_authorized_writes import _successful_mcp_fetcher
from test_postgresql_compat_regressions import _create_pg_database, _drop_pg_database, _pg_url

from blockwart.config import Settings
from blockwart.db import graph_migration as migration
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import build_alembic_config, upgrade_database
from blockwart.domain.auth import CatalogRole
from blockwart.main import create_app
from blockwart.mcp.server import call_tool
from blockwart.models import AuditEvent, CatalogObject, ObjectComment, ObjectGrant, Relationship
from blockwart.services.identity import create_service_account, issue_service_token


@pytest.fixture
def new_pg():
    with ExitStack() as cleanup:

        def create():
            name = "test_recovery_" + uuid4().hex
            _create_pg_database(name)
            cleanup.callback(_drop_pg_database, name)
            return _pg_url(name)

        yield create


def _pg_tool(name, url, *args):
    # Keep connection credentials out of argv, even on failure. Inherit socket
    # settings from libpq when using a hostless disposable test URL.
    db = make_url(url)
    params = db.translate_connect_args(username="user")
    subprocess.run(
        [name, "--no-password", "--dbname", db.database, *args],
        env={**os.environ, **{f"PG{k.upper()}": str(v) for k, v in params.items()}},
        check=True,
        timeout=60,
    )


def _dump(url, archive):
    _pg_tool("pg_dump", url, "--format=custom", "--file", archive)


def _restore(new_pg, archive):
    url = new_pg()
    _pg_tool("pg_restore", url, "--single-transaction", archive)
    return url


def _seed(url, *, legacy):
    """Seed either schema directly; SQLite is only ever an offline 0034 fixture."""
    engine = create_engine(url)
    try:
        with Session(engine) as session, session.begin():
            owner = create_service_account(
                session, login="owner", display_name="Owner", catalog_role=CatalogRole.CATALOG_OWNER
            )
            reader = create_service_account(session, login="reader", display_name="Reader")
            for key, kind in (
                ("atlas", "host"),
                ("node", "system"),
                ("ledger", "service"),
                ("hidden", "service"),
            ):
                session.add(
                    CatalogObject(
                        id=key,
                        kind=kind,
                        label=key,
                        status="active",
                        lifecycle="active",
                        health="healthy",
                        data_json='{"schema_version":1}',
                        created_at=datetime(2026, 7, 1),
                        revision=7,
                    )
                )
            session.flush()
            for parent, child in (
                ("host:atlas", "system:node"),
                ("system:node", "service:ledger"),
                ("host:atlas", "service:hidden"),
            ):
                session.add(Relationship(from_ref=parent, relation_type="hosts", to_ref=child))
            for actor, key, role, scope in (
                (owner, "atlas", "owner", "subtree"),
                (reader, "atlas", "viewer", "self"),
                (reader, "node", "viewer", "subtree"),
            ):
                session.add(
                    ObjectGrant(principal_id=actor.id, object_id=key, role=role, scope=scope)
                )
            if legacy:
                _legacy_history(session, owner)
            return tuple(
                issue_service_token(session, principal_id=p.id, name="client").value
                for p in (owner, reader)
            )
    finally:
        engine.dispose()


def _legacy_history(session, owner):
    # Frozen receipt, independent of the application's current comment writer.
    row = session.get(CatalogObject, "ledger")
    stamp = datetime(2026, 8, 1, 12, 0, 0, 123456)
    comment_id = str(uuid4())
    session.add(
        ObjectComment(
            id=comment_id,
            object_id=row.id,
            object_instance_id=row.instance_id,
            object_created_at=row.created_at,
            author_principal_id=owner.id,
            author_login=owner.login,
            author_display_name=owner.display_name,
            author_principal_type="service_account",
            origin="api",
            format="markdown",
            body="Before cutover",
            created_at=stamp,
        )
    )
    session.add(
        AuditEvent(
            object_id=row.id,
            action="comment_create",
            actor=owner.id,
            summary="Comment",
            created_at=stamp,
            details_json=json.dumps(
                {
                    "event": "comment_create",
                    "version": 1,
                    "comment_id": comment_id,
                    "channel": "api",
                    "principal_id": owner.id,
                    "new_revision": row.revision,
                }
            ),
        )
    )


def _upgrade_legacy(backend, new_pg, tmp_path, monkeypatch):
    file = tmp_path / "source.sqlite"
    source = new_pg() if backend == "postgresql" else f"sqlite:///{file}"
    command.upgrade(build_alembic_config(source), SOURCE_REVISION)
    tokens = _seed(source, legacy=True)
    if backend == "postgresql":
        archive = tmp_path / "legacy.dump"
        _dump(source, archive)
        backup = _restore(new_pg, archive)
        target = _restore(new_pg, archive)
    else:
        saved = tmp_path / "backup.sqlite"
        with closing(sqlite3.connect(file)) as src, closing(sqlite3.connect(saved)) as dst:
            src.backup(dst)
        backup = f"sqlite:///{saved}"
        target = new_pg()
        command.upgrade(build_alembic_config(target), SOURCE_REVISION)

    urls = source, backup, target
    report = migration.migrate_graph(*urls)
    assert report["status"] == "ready"
    assert report["source"] == backend
    assert report["counts"]["catalog_objects"] == 4
    assert report["counts"]["relationships"] == 3
    assert report["counts"]["object_grants"] == 3
    assert report["counts"]["audit_events"] == 1
    assert report["counts"]["unbound_legacy_audit"] == 0
    check = migration.check_graph_types
    disconnected = False

    def disconnect(conn):
        nonlocal disconnected
        check(conn)
        # Lose the actual target connection after backfill but before commit.
        conn.invalidate()
        disconnected = True
        raise InterruptedError

    with monkeypatch.context() as mp:
        mp.setattr(migration, "check_graph_types", disconnect)
        with pytest.raises(migration.MigrationError, match="^migration_failed$"):
            migration.migrate_graph(*urls, apply=True)

    assert disconnected
    assert migration.migrate_graph(*urls) == report
    assert migration.migrate_graph(*urls, apply=True) == {**report, "status": "migrated"}
    assert migration.migrate_graph(*urls, apply=True) == {**report, "status": "already_migrated"}
    return target, tokens


def _client(url):
    settings = Settings(
        _env_file=None,
        database_url=url,
        monitoring_poller_enabled=False,
        release_monitoring_poller_enabled=False,
    )
    return TestClient(create_app(settings))


def _comment(client, owner, body, expected_status=201):
    response = client.post(
        "/api/v1/objects/ledger/comments",
        headers={**_authorization(owner), "Idempotency-Key": "recovery-" + body.replace(" ", "-")},
        json={"body": body},
    )
    assert response.status_code == expected_status, response.text
    return response.json()


def _snapshot(client, tokens, bodies):
    owner, reader = tokens
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200, ready.text
    scoped = _successful_mcp_fetcher(client, reader)
    graph_args = {"start_ref": "host:atlas", "direction": "impact", "depth": 2}
    full = _successful_mcp_fetcher(client, owner)("/api/v1/graph", graph_args)
    assert {node["ref"] for node in full["nodes"]} == {
        "system:node",
        "service:ledger",
        "service:hidden",
    }
    graph = scoped("/api/v1/graph", graph_args)
    assert {node["ref"] for node in graph["nodes"]} == {"system:node", "service:ledger"}
    assert "hidden" not in json.dumps(graph)
    hidden = client.get("/api/v1/objects/hidden", headers=_authorization(reader))
    assert hidden.status_code == 404

    # Existing public APIs and the MCP adapter use the pre-backup identities.
    detail = scoped("/api/v1/objects/ledger", {})
    assert detail["label"] == "ledger"
    comments = scoped("/api/v1/objects/ledger/comments", {})
    assert [item["body"] for item in comments["items"]] == bodies
    result = call_tool("blockwart.list_audit_events", {"object_id": "ledger"}, fetcher=scoped)
    audits = json.loads(result["content"][0]["text"])
    assert [item["details"]["comment_id"] for item in audits["items"]] == [
        item["id"] for item in comments["items"]
    ]
    return graph, detail["etag"], comments, audits


@pytest.mark.parametrize("origin", ["clean", "postgresql", "sqlite"])
def test_forward_recovery(origin, new_pg, tmp_path, monkeypatch):
    if origin == "clean":
        target = new_pg()
        upgrade_database(target)
        tokens = _seed(target, legacy=False)
        bodies = []
    else:
        target, tokens = _upgrade_legacy(origin, new_pg, tmp_path, monkeypatch)
        bodies = ["Before cutover"]

    # Once writes reopen, recovery must include those writes, not replay 0034.
    bodies.insert(0, "After cutover")
    with _client(target) as client:
        receipt = _comment(client, tokens[0], bodies[0])
        assert receipt["revision"] == 8
        expected = _snapshot(client, tokens, bodies)
    archive = tmp_path / "current.dump"
    _dump(target, archive)
    recovered = _restore(new_pg, archive)
    with _client(recovered) as client:
        assert _snapshot(client, tokens, bodies) == expected
        replay = _comment(client, tokens[0], bodies[0], expected_status=200)
        assert replay == {**receipt, "replayed": True}
        next_write = _comment(client, tokens[0], "After recovery")
        assert next_write["revision"] == receipt["revision"] + 1
        _snapshot(client, tokens, ["After recovery", *bodies])


def test_interrupted_clean_install_leaves_empty_database(new_pg, monkeypatch):
    from sqlalchemy import inspect

    from blockwart.db import migrations

    url = new_pg()
    install = migrations.install_graph_storage

    def interrupt(connection):
        install(connection)
        raise InterruptedError

    with monkeypatch.context() as mp:
        mp.setattr(migrations, "install_graph_storage", interrupt)
        with pytest.raises(migrations.DatabaseMigrationError):
            upgrade_database(url)
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
        assert upgrade_database(url) == SOURCE_REVISION
        assert upgrade_database(url) == SOURCE_REVISION
        with engine.connect() as conn:
            migration.check_graph_types(conn)
    finally:
        engine.dispose()


def test_prepare_import_is_explicit_and_never_converts_legacy(new_pg, monkeypatch, capsys):
    from sqlalchemy import inspect

    from blockwart.cli.database import main
    from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness

    url = new_pg()
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", url)
    monkeypatch.delenv("BLOCKWART_MIGRATION_TARGET_URL", raising=False)
    assert main(["prepare-import"]) == 1
    assert main(["prepare-import", "--database-url", url]) == 1
    engine = create_engine(url)
    try:
        assert inspect(engine).get_table_names() == []
        monkeypatch.setenv("BLOCKWART_MIGRATION_TARGET_URL", url)
        assert main(["prepare-import"]) == 0
        assert main(["prepare-import"]) == 1
        _seed(url, legacy=True)
        assert main(["upgrade", "--database-url", url]) == 1
        assert "use_migrate_graph_with_verified_backup" in capsys.readouterr().err
        with pytest.raises(DatabaseReadinessError) as exc:
            check_database_readiness(Settings(_env_file=None, database_url=url))
        assert exc.value.code == "graph_migration_required"
        assert not inspect(engine).has_table("graph_types")
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM catalog_objects").scalar() == 4
    finally:
        engine.dispose()
