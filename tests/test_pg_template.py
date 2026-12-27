"""PostgreSQL template isolation and explicit migration coverage."""

from unittest.mock import Mock
from uuid import uuid4

import conftest
import pytest
from pg_template import database
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from blockwart.db.graph_storage import check_graph_types
from blockwart.db.migrations import check_database_revision, upgrade_database


def test_each_clone_has_current_schema_and_own_connection_settings(
    alembic_database, pg_template_name
):
    db = alembic_database
    assert db.engine.dialect.name == "postgresql"
    head = check_database_revision(db.database_url)
    with db.engine.begin() as conn:
        check_graph_types(conn)
        assert conn.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "off"
        conn.exec_driver_sql("CREATE TABLE clone_only (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO clone_only VALUES (1)")
        conn.exec_driver_sql("UPDATE alembic_version SET version_num='clone'")
    with db.sessions() as session:
        assert session.connection().exec_driver_sql("SELECT id FROM clone_only").scalar_one() == 1
    with database(pg_template_name) as other:
        assert other != db.database_url
        assert check_database_revision(other) == head
        engine = create_engine(other)
        try:
            assert not inspect(engine).has_table("clone_only")
        finally:
            engine.dispose()


def test_explicit_factory_still_migrates(monkeypatch, alembic_database_factory, alembic_database):
    class CustomSession(Session):
        pass

    migrate = Mock(wraps=upgrade_database)
    monkeypatch.setattr(conftest, "upgrade_database", migrate)
    fresh = alembic_database_factory("fresh", session_class=CustomSession)
    migrate.assert_called_once_with(fresh.database_url)
    assert fresh.engine is not alembic_database.engine
    assert check_database_revision(fresh.database_url) == check_database_revision(
        alembic_database.database_url
    )
    with fresh.sessions() as session:
        assert isinstance(session, CustomSession)


def test_missing_template_does_not_change_existing_database(alembic_database):
    url = alembic_database.database_url
    before = check_database_revision(url)
    with pytest.raises(DBAPIError), database("missing_" + uuid4().hex):
        pytest.fail("A missing source should never create a new template")
    assert check_database_revision(url) == before
