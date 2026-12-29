import re
from pathlib import Path
from typing import Annotated

import pytest
from alembic import command
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import event, make_url, select, text
from sqlalchemy.orm import Session

from blockwart import __version__
from blockwart.api.deps import get_session
from blockwart.config import Settings
from blockwart.db.migrations import (
    BASELINE_REVISION,
    build_alembic_config,
    check_database_revision,
    upgrade_database,
)
from blockwart.db.readiness import READINESS_LOCK_TIMEOUT_SECONDS
from blockwart.db.session import build_engine, transaction
from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.main import create_app
from blockwart.models import Principal
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_human_principal


def _options(url, options):
    return (
        make_url(url).update_query_dict({"options": options}).render_as_string(hide_password=False)
    )


def _add_complete_owner_coverage(
    database_url: str,
    *,
    catalog_owner: bool = True,
) -> None:
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                catalog_object = upsert_object(
                    session,
                    CatalogObjectIn(
                        id="ready-root",
                        kind="host",
                        label="Ready Root",
                        status="active",
                        data={"schema_version": 1},
                    ),
                )
                principal = create_human_principal(
                    session,
                    login="ready.owner",
                    display_name="Ready Owner",
                    password="ready-owner-password",
                    catalog_role=(CatalogRole.CATALOG_OWNER if catalog_owner else None),
                )
                create_object_grant(
                    session,
                    principal_id=principal.id,
                    object_id=catalog_object.id,
                    role=Role.OWNER,
                    scope=GrantScope.SELF,
                )
    finally:
        engine.dispose()


def _readiness(database_url: str):
    return TestClient(create_app(settings=Settings(database_url=database_url))).get(
        "/api/health/ready"
    )


def test_request_sessions_follow_each_apps_readiness_database(
    tmp_path: Path, pg_url_factory
) -> None:
    def make_app(name: str, timeout: int):
        url = pg_url_factory()
        upgrade_database(url)
        _add_complete_owner_coverage(url)
        app = create_app(Settings(database_url=_options(url, f"-c lock_timeout={timeout}")))

        @app.post("/marker/{value}")
        def mark(value: str, session: Annotated[Session, Depends(get_session)]):
            with transaction(session):
                session.execute(text("CREATE TABLE IF NOT EXISTS markers (value TEXT)"))
                session.execute(text("INSERT INTO markers VALUES (:value)"), {"value": value})
                return {
                    "markers": session.scalars(
                        text("SELECT value FROM markers ORDER BY value")
                    ).all(),
                    "timeout": session.scalar(
                        text("SELECT setting::int FROM pg_settings WHERE name='lock_timeout'")
                    ),
                }

        return app

    first, second = make_app("a", 750), make_app("b", 900)
    disposed = []
    for app in (first, second):
        event.listen(app.state.engine, "engine_disposed", disposed.append)
    with TestClient(first) as a:
        with TestClient(second) as b:
            assert a.get("/api/health/ready").status_code == 200
            assert b.get("/api/health/ready").status_code == 200
            assert a.post("/marker/a").json() == {"markers": ["a"], "timeout": 750}
            assert b.post("/marker/b").json() == {"markers": ["b"], "timeout": 900}
        assert disposed == [second.state.engine]
        assert a.post("/marker/c").json() == {"markers": ["a", "c"], "timeout": 750}
    assert disposed == [second.state.engine, first.state.engine]


def test_liveness_endpoints_do_not_depend_on_database(tmp_path: Path, pg_url_factory) -> None:
    missing_database = tmp_path / "missing" / "blockwart.db"
    client = TestClient(
        create_app(
            settings=Settings(
                database_url="postgresql://localhost:1/missing",
                build_revision="test-commit",
            )
        )
    )

    for endpoint in ("/api/health", "/api/health/live"):
        response = client.get(endpoint)

        assert response.status_code == 200
        assert response.json() == {
            "ok": True,
            "status": "alive",
            "service": "blockwart",
            "version": __version__,
            "build_revision": "test-commit",
        }
    assert not missing_database.exists()


def test_readiness_checks_database_revision_and_graph(alembic_database):
    database_url = alembic_database.database_url
    _add_complete_owner_coverage(database_url)

    def snapshot():
        with alembic_database.engine.connect() as conn:
            return (
                conn.exec_driver_sql("SELECT version_num FROM alembic_version").all(),
                *[
                    conn.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
                    for table in ("catalog_objects", "relationships", "audit_events", "graph_types")
                ],
            )

    before = snapshot()
    with TestClient(
        create_app(Settings(database_url=database_url, build_revision="test-commit"))
    ) as client:
        response = client.get("/api/health/ready")
    after = snapshot()

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "status": "ready",
        "service": "blockwart",
        "version": __version__,
        "build_revision": "test-commit",
        "checks": {
            "database": "ok",
            "schema": "ok",
            "authorization": "ok",
            "writable": "ok",
            "graph": "ok",
        },
        "revision": "20261223_0034",
        "error_code": None,
    }
    assert after == before


def test_readiness_uses_same_postgres_database_as_inspection(alembic_database):
    url = alembic_database.database_url
    _add_complete_owner_coverage(url)
    assert _readiness(url).json()["revision"] == check_database_revision(url, read_only=True)


def test_readiness_rejects_missing_database_without_creating_it(pg_url_factory):
    url = make_url(pg_url_factory()).set(database="missing_" + __import__("uuid").uuid4().hex)
    response = _readiness(url.render_as_string(hide_password=False))
    assert response.status_code == 503
    assert response.json()["error_code"] == "database_unavailable"
    assert response.json()["checks"]["database"] == "error"
    assert url.database not in response.text


def test_readiness_rejects_empty_catalog_with_stable_safe_code(
    tmp_path: Path, pg_url_factory
) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_catalog_empty"
    assert response.json()["checks"]["authorization"] == "error"
    assert "object_id" not in response.text


def test_readiness_rejects_catalog_without_owner(tmp_path: Path, pg_url_factory) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                upsert_object(
                    session,
                    CatalogObjectIn(
                        id="unowned",
                        kind="host",
                        label="Unowned",
                        status="active",
                        data={"schema_version": 1},
                    ),
                )
    finally:
        engine.dispose()

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_coverage_incomplete"
    assert "unowned" not in response.text


def test_readiness_rejects_inactive_owner(tmp_path: Path, pg_url_factory) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url, catalog_owner=False)
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                principal = session.scalar(
                    select(Principal).where(Principal.login == "ready.owner")
                )
                assert principal is not None
                principal.active = False
    finally:
        engine.dispose()

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_coverage_incomplete"


def test_readiness_rejects_self_only_and_disconnected_partial_coverage(
    tmp_path: Path,
    pg_url_factory,
) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url, catalog_owner=False)
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                for object_id, kind in (("child", "system"), ("disconnected", "host")):
                    upsert_object(
                        session,
                        CatalogObjectIn(
                            id=object_id,
                            kind=kind,
                            label=object_id.title(),
                            status="active",
                            data={"schema_version": 1},
                        ),
                    )
                create_relationship(
                    session,
                    from_ref="host:ready-root",
                    relation_type="hosts",
                    to_ref="system:child",
                )
    finally:
        engine.dispose()

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_coverage_incomplete"
    assert "child" not in response.text
    assert "disconnected" not in response.text


def test_readiness_rejects_complete_scoped_coverage_without_a_catalog_owner(
    tmp_path: Path,
    pg_url_factory,
) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url, catalog_owner=False)

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "catalog_owner_missing"
    assert response.json()["checks"]["authorization"] == "error"
    assert "ready.owner" not in response.text
    assert "ready-root" not in response.text


def test_readiness_rejects_an_inactive_catalog_owner(tmp_path: Path, pg_url_factory) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url, catalog_owner=False)
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                session.add(
                    Principal(
                        id="retired-catalog-owner",
                        principal_type="service_account",
                        login="retired.catalog.owner",
                        display_name="Retired Catalog Owner",
                        active=False,
                        catalog_role=CatalogRole.CATALOG_OWNER,
                        revision=1,
                    )
                )
    finally:
        engine.dispose()

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "catalog_owner_missing"


def test_readiness_rejects_a_catalog_owner_without_any_object_grant(
    tmp_path: Path,
    pg_url_factory,
) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    engine = build_engine(database_url)
    try:
        with Session(engine) as session:
            with transaction(session):
                upsert_object(
                    session,
                    CatalogObjectIn(
                        id="global-root",
                        kind="host",
                        label="Global Root",
                        status="active",
                        data={"schema_version": 1},
                    ),
                )
                create_human_principal(
                    session,
                    login="global.owner",
                    display_name="Global Owner",
                    password="global-owner-password",
                    catalog_role=CatalogRole.CATALOG_OWNER,
                )
    finally:
        engine.dispose()

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_coverage_incomplete"
    assert response.json()["checks"]["authorization"] == "error"


def _assert_database_redacted(response, database_url: str) -> None:
    # Each disposable database has a unique name, also visible in a partial DSN.
    name = make_url(database_url).database
    assert name and name not in response.text
    assert database_url not in response.text


def test_readiness_rejects_wrong_alembic_revision(pg_url_factory) -> None:
    database_url = pg_url_factory()
    command.upgrade(build_alembic_config(database_url), BASELINE_REVISION)
    client = TestClient(create_app(settings=Settings(database_url=database_url)))

    response = client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json()["error_code"] == "schema_revision_mismatch"
    assert response.json()["revision"] == BASELINE_REVISION
    assert response.json()["checks"]["database"] == "ok"
    assert response.json()["checks"]["schema"] == "error"
    _assert_database_redacted(response, database_url)


def test_readiness_rejects_locked_database_with_safe_error(pg_url_factory) -> None:
    database_url = pg_url_factory()
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url)
    engine = build_engine(database_url)
    try:
        with engine.connect() as blocker:
            blocker.exec_driver_sql("SELECT * FROM alembic_version FOR UPDATE")
            response = _readiness(database_url)
    finally:
        engine.dispose()

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_not_writable"
    assert response.json()["checks"]["writable"] == "error"
    _assert_database_redacted(response, database_url)


def test_readiness_rejects_read_only_transactions(alembic_database):
    url = alembic_database.database_url
    _add_complete_owner_coverage(url)
    database_url = _options(url, "-c default_transaction_read_only=on")
    response = _readiness(database_url)
    assert response.status_code == 503
    assert response.json()["error_code"] == "database_not_writable"
    assert response.json()["checks"]["writable"] == "error"
    _assert_database_redacted(response, database_url)


def _assert_deadlines(wait: int, http: int, container: int) -> None:
    # A zero PostgreSQL timeout disables the bound entirely.
    assert 0 < wait < http < container


def test_container_healthcheck_deadlines_exceed_postgres_lock_wait() -> None:
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    docker_timeout_match = re.search(r"HEALTHCHECK .*--timeout=(\d+)s", dockerfile)
    http_timeout_match = re.search(r"urlopen\(.*timeout=(\d+)\)", dockerfile)
    assert docker_timeout_match is not None
    assert http_timeout_match is not None

    http = int(http_timeout_match.group(1))
    container = int(docker_timeout_match.group(1))
    _assert_deadlines(READINESS_LOCK_TIMEOUT_SECONDS, http, container)
    with pytest.raises(AssertionError):
        _assert_deadlines(http, http, container)
    with pytest.raises(AssertionError):
        _assert_deadlines(READINESS_LOCK_TIMEOUT_SECONDS, http, http)


def test_index_page(
    alembic_session_factory,
    install_unrestricted_read_access,
) -> None:
    app = create_app()
    install_unrestricted_read_access(app)

    def override_get_session():
        with alembic_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    client = TestClient(app)

    response = client.get("/")

    assert response.status_code == 200
    assert "Blockwart" in response.text
