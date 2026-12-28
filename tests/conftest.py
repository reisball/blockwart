from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Annotated, Protocol

import pytest
from fastapi import Depends, FastAPI, Request
from pg_template import database as pg_database
from sqlalchemy import make_url, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from blockwart.api.deps import get_session
from blockwart.api.security import require_api_read_access
from blockwart.db.migrations import upgrade_database
from blockwart.db.session import build_engine
from blockwart.domain.auth import CatalogRole, Permission, PrincipalContext, PrincipalType
from blockwart.models import CatalogObject, Principal
from blockwart.services.policy import PolicySnapshot
from blockwart.services.read_access import ReadAccess
from blockwart.ui.security import (
    require_browser_read_access,
    require_browser_write_csrf,
)

# Never route a default test client to an operator's application catalog.
# Tests that use SQL bind their own disposable database via fixtures.
os.environ["BLOCKWART_DATABASE_URL"] = "postgresql:///bw_unbound_test_client"


@dataclass(frozen=True)
class AlembicTestDatabase:
    database_url: str
    engine: Engine
    sessions: sessionmaker[Session]


class AlembicDatabaseFactory(Protocol):
    def __call__(
        self,
        name: str = "blockwart",
        *,
        session_class: type[Session] = Session,
    ) -> AlembicTestDatabase: ...


def _open_database(
    database_url: str,
    session_class: type[Session] = Session,
) -> AlembicTestDatabase:
    engine = build_engine(database_url)
    return AlembicTestDatabase(
        database_url=database_url,
        engine=engine,
        sessions=sessionmaker(
            bind=engine,
            class_=session_class,
            autoflush=False,
            autocommit=False,
        ),
    )


@pytest.fixture
def pg_url_factory():
    with ExitStack() as stack:
        yield lambda: stack.enter_context(pg_database())


@pytest.fixture
def alembic_database_factory(pg_url_factory) -> Iterator[AlembicDatabaseFactory]:
    with ExitStack() as stack:

        def create_database(
            name: str = "blockwart",
            *,
            session_class: type[Session] = Session,
        ) -> AlembicTestDatabase:
            # A caller's descriptive name must never select an existing database.
            url = pg_url_factory()
            upgrade_database(url)
            db = _open_database(url, session_class)
            stack.callback(db.engine.dispose)
            return db

        yield create_database


@pytest.fixture(scope="session")
def pg_template_name() -> Iterator[str]:
    with pg_database() as url:
        upgrade_database(url)
        name = make_url(url).database
        assert name
        yield name


@pytest.fixture
def alembic_database(pg_template_name: str) -> Iterator[AlembicTestDatabase]:
    with pg_database(pg_template_name) as url:
        db = _open_database(url)
        try:
            yield db
        finally:
            db.engine.dispose()


@pytest.fixture
def alembic_session_factory(
    alembic_database: AlembicTestDatabase,
) -> sessionmaker[Session]:
    return alembic_database.sessions


def _unrestricted_read_access(session: Session) -> ReadAccess:
    if session.get(Principal, "test-unrestricted-principal") is None:
        session.add(
            Principal(
                id="test-unrestricted-principal",
                principal_type=PrincipalType.HUMAN,
                login="test-unrestricted",
                display_name="Test Unrestricted",
                active=True,
                catalog_role=CatalogRole.CATALOG_OWNER,
            )
        )
        session.flush()
    object_ids = session.scalars(select(CatalogObject.id)).all()
    return ReadAccess(
        principal=PrincipalContext(
            id="test-unrestricted-principal",
            principal_type=PrincipalType.HUMAN,
            login="test-unrestricted",
            display_name="Test Unrestricted",
        ),
        policy=PolicySnapshot(
            principal_id="test-unrestricted-principal",
            _permissions={object_id: frozenset(Permission) for object_id in object_ids},
            _grants={},
        ),
    )


@pytest.fixture
def unrestricted_read_access():
    return _unrestricted_read_access


@pytest.fixture
def install_unrestricted_read_access():
    def install(
        app: FastAPI,
    ) -> None:
        def api_access(
            session: Annotated[Session, Depends(get_session)],
        ) -> ReadAccess:
            return _unrestricted_read_access(session)

        def browser_access(
            request: Request,
            session: Annotated[Session, Depends(get_session)],
        ) -> ReadAccess:
            access = _unrestricted_read_access(session)
            request.state.read_access = access
            return access

        app.dependency_overrides[require_api_read_access] = api_access
        app.dependency_overrides[require_browser_read_access] = browser_access
        app.dependency_overrides[require_browser_write_csrf] = lambda: None

    return install


@pytest.fixture
def legacy_database(pg_url_factory) -> Iterator[AlembicTestDatabase]:
    """Dedicated pre-graph PostgreSQL database for historical Alembic tests."""
    from alembic import command

    from blockwart.db.graph_storage import SOURCE_REVISION
    from blockwart.db.migrations import build_alembic_config

    url = pg_url_factory()
    command.upgrade(build_alembic_config(url), SOURCE_REVISION)
    db = _open_database(url)
    try:
        yield db
    finally:
        db.engine.dispose()
