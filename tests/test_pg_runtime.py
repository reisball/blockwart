from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from alembic import command
from sqlalchemy import event, text

from blockwart.cli import auth as auth_cli
from blockwart.config import Settings
from blockwart.db.migrations import BASELINE_REVISION, build_alembic_config, upgrade_database
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness
from blockwart.db.session import build_engine


@pytest.mark.parametrize("address", ["sqlite:///:memory:", "sqlite:///local.db", "mysql://db/app"])
def test_non_postgres_never_opens_runtime(address, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="PostgreSQL"):
        Settings(database_url=address)
    with pytest.raises(ValueError, match="PostgreSQL"):
        build_engine(address)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "name", ["BLOCKWART_SQLITE_BUSY_TIMEOUT_MS", "BLOCKWART_SQLITE_WAL_ENABLED"]
)
def test_retired_options_are_not_silently_ignored(monkeypatch, name):
    monkeypatch.setenv(name, "1")
    with pytest.raises(ValueError, match="BLOCKWART_SQLITE"):
        Settings()


def test_start_never_initializes_an_empty_database(monkeypatch, pg_url_factory):
    from sqlalchemy import inspect

    from blockwart.cli import start

    url = pg_url_factory()
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", url)
    monkeypatch.setattr(start.os, "execv", lambda *_: pytest.fail("unready server started"))
    assert start.main() == 1
    engine = build_engine(url)
    try:
        assert not inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_missing_configuration_does_not_create_a_catalog(tmp_path, monkeypatch, capsys):
    from blockwart.cli import start

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("BLOCKWART_DATABASE_URL", raising=False)
    assert start.main() == 1
    assert "BLOCKWART_DATABASE_URL" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_mvcc_allows_reader_and_bounded_competing_writer(alembic_database) -> None:
    engine = alembic_database.engine
    lock = "LOCK TABLE audit_events IN SHARE ROW EXCLUSIVE MODE"
    first_writer = engine.connect()
    first_writer.exec_driver_sql(lock)
    first_writer.execute(
        text(
            "INSERT INTO audit_events (object_id, action, actor, summary) "
            "VALUES (NULL, 'first', 'test', 'first writer')"
        )
    )
    competing_writer_started = Event()

    @event.listens_for(engine, "before_cursor_execute")
    def mark_competing_writer_attempt(
        _connection,
        _cursor,
        statement,
        _parameters,
        _context,
        _executemany,
    ) -> None:
        if statement == lock:
            competing_writer_started.set()

    def competing_writer() -> None:
        with engine.connect() as connection:
            connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            connection.exec_driver_sql(lock)
            connection.execute(
                text(
                    "INSERT INTO audit_events (object_id, action, actor, summary) "
                    "VALUES (NULL, 'second', 'test', 'second writer')"
                )
            )
            connection.commit()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(competing_writer)
            assert competing_writer_started.wait(timeout=10)

            with engine.connect() as reader:
                assert reader.scalar(text("SELECT count(*) FROM audit_events")) == 0
            assert not future.done()

            first_writer.commit()
            future.result(timeout=10)

        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM audit_events")) == 2
    finally:
        first_writer.close()
        engine.dispose()


def test_backup_restore_remains_readable_and_migratable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pg_url_factory,
) -> None:
    from test_graph_recovery import _dump, _pg_tool

    from blockwart.db.graph_migration import migrate_graph

    source_url = pg_url_factory()
    restored_url = pg_url_factory()
    backup_url = pg_url_factory()
    command.upgrade(build_alembic_config(source_url), BASELINE_REVISION)

    source_engine = build_engine(source_url)
    try:
        with source_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO catalog_objects "
                    "(id, kind, label, status, data_json) "
                    "VALUES ('preserved', 'system', 'Preserved', 'active', :data_json)"
                ),
                {"data_json": '{"future_field":{"keep":true}}'},
            )
    finally:
        source_engine.dispose()

    command.upgrade(build_alembic_config(source_url), "20261223_0034")
    archive = tmp_path / "source.dump"
    _dump(source_url, archive)
    for url in (backup_url, restored_url):
        _pg_tool("pg_restore", url, "--single-transaction", archive)
    assert migrate_graph(source_url, backup_url, restored_url, apply=True)["status"] == "migrated"

    assert upgrade_database(restored_url) == "20261223_0034"
    with pytest.raises(DatabaseReadinessError) as exc_info:
        check_database_readiness(Settings(database_url=restored_url))
    assert exc_info.value.code == "owner_coverage_incomplete"

    monkeypatch.setattr("sys.stdin", io.StringIO("restore bootstrap passphrase\n"))
    assert (
        auth_cli.main(
            [
                "--database-url",
                restored_url,
                "bootstrap-owner",
                "--login",
                "restore.owner",
                "--display-name",
                "Restore Owner",
                "--object-id",
                "preserved",
                "--scope",
                "self",
                "--password-stdin",
                "--catalog-owner",
            ]
        )
        == 0
    )
    readiness = check_database_readiness(Settings(database_url=restored_url))
    restored_engine = build_engine(restored_url)
    try:
        with restored_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT data_json FROM catalog_objects WHERE id = 'preserved'")
                ).scalar_one()
                == '{"future_field":{"keep":true}}'
            )
    finally:
        restored_engine.dispose()

    assert readiness.revision == "20261223_0034"
    assert set(readiness.checks.values()) == {"ok"}
