"""Contract of the opt-in SQLite fixture, independent of test execution order."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from unittest.mock import Mock

import conftest
import pytest
from sqlalchemy.orm import Session
from sqlite_template import clone_template

from blockwart.db.migrations import check_database_revision, upgrade_database


@pytest.fixture(params=["wal", "delete"])
def journal_mode(request, monkeypatch):
    # The session template must already exist before function-level patches.
    monkeypatch.setattr(conftest, "upgrade_database", lambda url: pytest.fail(url))
    monkeypatch.setenv("BLOCKWART_SQLITE_WAL_ENABLED", str(request.param == "wal"))
    monkeypatch.setenv("BLOCKWART_SQLITE_BUSY_TIMEOUT_MS", "1234")
    return request.param


def test_each_clone_has_current_schema_and_own_connection_settings(
    journal_mode, alembic_database, _sqlite_template, tmp_path
):
    db = alembic_database
    assert db.engine.url.database == str(tmp_path / "blockwart.sqlite3")
    head = check_database_revision(db.database_url)
    with db.engine.begin() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == journal_mode
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 1234
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert conn.exec_driver_sql("PRAGMA integrity_check").scalar_one() == "ok"
        conn.exec_driver_sql("CREATE TABLE clone_only (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO clone_only VALUES (1)")
        conn.exec_driver_sql("UPDATE alembic_version SET version_num='clone'")

    with db.sessions() as session:
        assert session.connection().exec_driver_sql("SELECT id FROM clone_only").scalar_one() == 1
    # Another backup after a committed write must still be pristine, even if
    # only one parameter is run or tests are reordered.
    next_path = tmp_path / "next.sqlite3"
    clone_template(_sqlite_template, next_path)
    with closing(sqlite3.connect(next_path)) as other:
        assert other.execute("SELECT version_num FROM alembic_version").fetchone() == (head,)
        assert not other.execute("SELECT 1 FROM sqlite_schema WHERE name='clone_only'").fetchall()


def test_explicit_factory_still_migrates(monkeypatch, alembic_database_factory, alembic_database):
    class CustomSession(Session):
        pass

    migrate = Mock(wraps=upgrade_database)
    monkeypatch.setattr(conftest, "upgrade_database", migrate)
    fresh = alembic_database_factory("extra/fresh.sqlite3", session_class=CustomSession)
    migrate.assert_called_once_with(fresh.database_url)
    assert fresh.engine is not alembic_database.engine
    assert check_database_revision(fresh.database_url) == check_database_revision(
        alembic_database.database_url
    )
    with fresh.sessions() as session:
        assert isinstance(session, CustomSession)


def test_clone_never_creates_missing_source_or_overwrites_existing_target(tmp_path):
    source = tmp_path / "missing.sqlite3"
    target = tmp_path / "target.sqlite3"
    target.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        clone_template(source, target)
    assert target.read_bytes() == b"existing"
    with pytest.raises(sqlite3.OperationalError):
        clone_template(source, tmp_path / "another.sqlite3")
    assert not source.exists()
