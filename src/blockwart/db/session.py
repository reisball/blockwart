from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from blockwart.config import get_settings, postgres_url


class DatabaseTransactionError(RuntimeError):
    """Stable public error for failed database transactions."""


def build_engine(database_url: str | None = None) -> Engine:
    url = get_settings().database_url if database_url is None else database_url
    return create_engine(postgres_url(url), pool_pre_ping=True)


def build_read_only_engine(database_url: str | None = None) -> Engine:
    """Run inspection transactions with PostgreSQL read-only enforcement."""
    return build_engine(database_url).execution_options(postgresql_readonly=True)


@contextmanager
def transaction(session: Session) -> Iterator[None]:
    """Commit one application use case or roll back all of its changes."""

    try:
        yield
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseTransactionError("Database transaction failed") from exc
    except Exception:
        session.rollback()
        raise


@contextmanager
def read_only_transaction(session: Session) -> Iterator[None]:
    """Run one truly read-only use case and end its transaction without writing.

    The block is never committed, so it can neither flush pending state nor
    leave an open transaction behind on PostgreSQL. A block that did
    stage any object mutation fails closed instead of silently discarding it,
    because staging one at all would mean a read-only path grew a write.
    """

    try:
        yield
        if _has_pending_mutations(session):
            raise DatabaseTransactionError("read-only use case staged a mutation")
    except SQLAlchemyError as exc:
        raise DatabaseTransactionError("Database transaction failed") from exc
    finally:
        session.rollback()


def _has_pending_mutations(session: Session) -> bool:
    if session.new or session.deleted:
        return True
    return any(
        session.is_modified(instance, include_collections=False)
        for instance in session.dirty
    )
