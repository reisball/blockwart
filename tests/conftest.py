from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Protocol

import pytest
from fastapi import Depends, FastAPI, Request
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlite_template import FRESH_CASES, TEMPLATE_MODULES, clone_template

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


@dataclass(frozen=True)
class AlembicTestDatabase:
    database_url: str
    engine: Engine
    sessions: sessionmaker[Session]


class AlembicDatabaseFactory(Protocol):
    def __call__(
        self,
        name: str = "blockwart.sqlite3",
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
def alembic_database_factory(tmp_path: Path) -> Iterator[AlembicDatabaseFactory]:
    databases: list[AlembicTestDatabase] = []

    def create_database(
        name: str = "blockwart.sqlite3",
        *,
        session_class: type[Session] = Session,
    ) -> AlembicTestDatabase:
        database_path = tmp_path / name
        database_path.parent.mkdir(parents=True, exist_ok=True)
        database_url = f"sqlite:///{database_path}"
        upgrade_database(database_url)
        database = _open_database(database_url, session_class)
        databases.append(database)
        return database

    yield create_database

    for database in reversed(databases):
        database.engine.dispose()


@pytest.fixture(scope="session")
def _sqlite_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("sqlite-template") / "empty.sqlite3"
    upgrade_database(f"sqlite:///{path}")
    return path


@pytest.fixture(scope="module")
def _module_template(request: pytest.FixtureRequest) -> Path | None:
    # Resolve before function-scoped monkeypatches and seeds, and only for
    # opted-in modules that actually request the standard database fixture.
    if request.path.parent == Path(__file__).parent and request.path.name in TEMPLATE_MODULES:
        return request.getfixturevalue("_sqlite_template")
    return None


@pytest.fixture
def alembic_database(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    _module_template: Path | None,
    alembic_database_factory: AlembicDatabaseFactory,
) -> Iterator[AlembicTestDatabase]:
    if _module_template is None or request.function.__name__ in FRESH_CASES:
        yield alembic_database_factory()
        return

    path = tmp_path / "blockwart.sqlite3"
    clone_template(_module_template, path)
    database = _open_database(f"sqlite:///{path}")
    try:
        yield database
    finally:
        database.engine.dispose()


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
            _permissions={
                object_id: frozenset(Permission)
                for object_id in object_ids
            },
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
