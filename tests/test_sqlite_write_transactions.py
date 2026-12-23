"""SQLite transaction boundaries on independent connections to a disposable file."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from blockwart.db.session import (
    DatabaseTransactionError,
    build_engine,
    read_only_transaction,
    transaction,
)


@pytest.fixture(params=[True, False], ids=["wal", "delete"])
def engine(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[Engine]:
    engine = build_engine(
        f"sqlite:///{tmp_path / 'transactions.db'}",
        sqlite_busy_timeout_ms=100,
        sqlite_wal_enabled=request.param,
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE counter (value INTEGER)")
            connection.exec_driver_sql("INSERT INTO counter VALUES (0)")
        yield engine
    finally:
        engine.dispose()


def test_writer_reserves_before_checks_and_releases_after_commit(engine: Engine) -> None:
    with Session(engine) as writer, Session(engine) as peer:
        # A previous SELECT may have started SQLAlchemy's logical transaction only.
        assert writer.scalar(text("SELECT value FROM counter")) == 0
        with transaction(writer):
            checked = writer.scalar(text("SELECT value FROM counter"))
            with read_only_transaction(peer):
                assert peer.scalar(text("SELECT value FROM counter")) == checked
            with pytest.raises(DatabaseTransactionError) as error, transaction(peer):
                pytest.fail("competing writer entered before the first writer committed")
            assert isinstance(error.value.__cause__, OperationalError)
            assert error.value.__cause__.orig.sqlite_errorcode == sqlite3.SQLITE_BUSY
            assert not peer.in_transaction()
            writer.execute(text("UPDATE counter SET value = :n"), {"n": checked + 1})

        with transaction(peer):
            assert peer.scalar(text("SELECT value FROM counter")) == 1
            with read_only_transaction(writer):
                assert writer.scalar(text("SELECT value FROM counter")) == 1


@pytest.mark.parametrize("end_phase", ["commit", "rollback"])
def test_new_phase_reserves_again_only_when_database_work_resumes(
    engine: Engine, end_phase: str
) -> None:
    with Session(engine) as session, engine.connect() as peer:
        with transaction(session):
            session.execute(text("UPDATE counter SET value = 1"))
            if end_phase == "commit":
                session.commit()
            else:
                session.rollback()
            # No lock across a deliberate break between phases.
            assert not session.in_transaction()
            peer.exec_driver_sql("BEGIN IMMEDIATE")
            peer.rollback()

            assert session.scalar(text("SELECT value FROM counter")) == int(end_phase == "commit")
            with pytest.raises(OperationalError) as error:
                peer.exec_driver_sql("BEGIN IMMEDIATE")
            assert error.value.orig.sqlite_errorcode == sqlite3.SQLITE_BUSY
            peer.rollback()
            session.execute(text("UPDATE counter SET value = 2"))


def test_existing_driver_transaction_is_not_restarted_and_rolls_back(engine: Engine) -> None:
    with Session(engine) as session:
        session.execute(text("UPDATE counter SET value = 1"))
        with pytest.raises(ValueError, match="abort"), transaction(session):
            assert session.scalar(text("SELECT value FROM counter")) == 1
            raise ValueError("abort")
        assert not session.in_transaction()
        with Session(engine) as peer, transaction(peer):
            assert peer.scalar(text("SELECT value FROM counter")) == 0
            with read_only_transaction(session):
                assert session.scalar(text("SELECT value FROM counter")) == 0
