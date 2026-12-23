import json
import os
import pwd
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

import pytest
from alembic import command
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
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
from blockwart.db.session import build_engine, transaction
from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.main import create_app
from blockwart.models import Principal
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.catalog import create_relationship, upsert_object
from blockwart.services.identity import create_human_principal


def _database_url(path: Path) -> str:
    return f"sqlite:///{path}"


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
                    catalog_role=(
                        CatalogRole.CATALOG_OWNER if catalog_owner else None
                    ),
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
    return TestClient(
        create_app(settings=Settings(database_url=database_url))
    ).get("/api/health/ready")


def test_request_sessions_follow_each_apps_readiness_database(tmp_path: Path) -> None:
    def make_app(name: str, timeout: int):
        url = _database_url(tmp_path / f"{name}.sqlite3")
        upgrade_database(url)
        _add_complete_owner_coverage(url)
        app = create_app(Settings(database_url=url, sqlite_busy_timeout_ms=timeout))

        @app.post("/marker/{value}")
        def mark(value: str, session: Annotated[Session, Depends(get_session)]):
            with transaction(session):
                session.execute(text("CREATE TABLE IF NOT EXISTS markers (value TEXT)"))
                session.execute(text("INSERT INTO markers VALUES (:value)"), {"value": value})
                return {
                    "markers": session.scalars(
                        text("SELECT value FROM markers ORDER BY rowid")
                    ).all(),
                    "timeout": session.scalar(text("PRAGMA busy_timeout")),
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


def test_liveness_endpoints_do_not_depend_on_database(tmp_path: Path) -> None:
    missing_database = tmp_path / "missing" / "blockwart.sqlite3"
    client = TestClient(
        create_app(
            settings=Settings(
                database_url=_database_url(missing_database),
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


def test_readiness_checks_database_revision_and_sqlite_runtime(tmp_path: Path) -> None:
    database_path = tmp_path / "ready.sqlite3"
    database_url = _database_url(database_path)
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url)
    with sqlite3.connect(database_path) as connection:
        before = {
            "revision": connection.execute("SELECT version_num FROM alembic_version").fetchall(),
            "catalog": connection.execute("SELECT count(*) FROM catalog_objects").fetchone()[0],
            "relationships": connection.execute("SELECT count(*) FROM relationships").fetchone()[0],
            "audits": connection.execute("SELECT count(*) FROM audit_events").fetchone()[0],
        }
    client = TestClient(
        create_app(
            settings=Settings(
                database_url=database_url,
                build_revision="test-commit",
                sqlite_busy_timeout_ms=750,
            )
        )
    )

    response = client.get("/api/health/ready")
    with sqlite3.connect(database_path) as connection:
        after = {
            "revision": connection.execute("SELECT version_num FROM alembic_version").fetchall(),
            "catalog": connection.execute("SELECT count(*) FROM catalog_objects").fetchone()[0],
            "relationships": connection.execute("SELECT count(*) FROM relationships").fetchone()[0],
            "audits": connection.execute("SELECT count(*) FROM audit_events").fetchone()[0],
        }
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]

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
            "sqlite": "ok",
        },
        "revision": "20261111_0033",
        "error_code": None,
    }
    assert after == before
    assert integrity == "ok"


def test_readiness_uses_the_same_local_sqlite_file_as_inspection(tmp_path: Path) -> None:
    path = tmp_path / "ready #%.sqlite3"
    database_url = _database_url(path)
    revision = upgrade_database(database_url)
    _add_complete_owner_coverage(database_url)
    encoded = quote(str(path), safe="/")
    for url in (
        database_url,
        f"sqlite:///file:{encoded}?uri=true",
        f"sqlite:///file://localhost{encoded}?mode=rw&uri=true",
    ):
        assert check_database_revision(url, read_only=True) == revision
        response = _readiness(url)
        assert response.status_code == 200
        assert response.json()["revision"] == revision


@pytest.mark.parametrize(
    ("filename", "code"),
    [
        ("file:absent%20database?uri=true", "database_missing"),
        ("file::memory:disk?uri=true", "database_missing"),
        ("file::memory:?uri=false", "database_missing"),
        ("file:absent#fragment?mode=memory&uri=true", "database_missing"),
        ("file://remote.invalid/path?uri=true", "database_unavailable"),
        (":memory:", "schema_revision_mismatch"),
        ("file::memory:?uri=true", "schema_revision_mismatch"),
        ("file:named?mode=memory&uri=true", "schema_revision_mismatch"),
    ],
)
def test_readiness_never_creates_a_sqlite_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, filename: str, code: str
) -> None:
    monkeypatch.chdir(tmp_path)
    response = _readiness(f"sqlite:///{filename}")

    assert response.status_code == 503
    assert response.json()["error_code"] == code
    assert "remote.invalid" not in response.text
    assert not list(tmp_path.iterdir())


def test_readiness_rejects_missing_database_without_creating_it(tmp_path: Path) -> None:
    missing_database = tmp_path / "missing.sqlite3"
    client = TestClient(
        create_app(settings=Settings(database_url=_database_url(missing_database)))
    )

    response = client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_missing"
    assert response.json()["checks"]["database"] == "error"
    assert str(tmp_path) not in response.text
    assert not missing_database.exists()


def test_readiness_rejects_empty_catalog_with_stable_safe_code(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "empty.sqlite3")
    upgrade_database(database_url)

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "owner_catalog_empty"
    assert response.json()["checks"]["authorization"] == "error"
    assert "object_id" not in response.text


def test_readiness_rejects_catalog_without_owner(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "unowned.sqlite3")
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


def test_readiness_rejects_inactive_owner(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "inactive.sqlite3")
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
) -> None:
    database_url = _database_url(tmp_path / "partial.sqlite3")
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
) -> None:
    database_url = _database_url(tmp_path / "no-catalog-owner.sqlite3")
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url, catalog_owner=False)

    response = _readiness(database_url)

    assert response.status_code == 503
    assert response.json()["error_code"] == "catalog_owner_missing"
    assert response.json()["checks"]["authorization"] == "error"
    assert "ready.owner" not in response.text
    assert "ready-root" not in response.text


def test_readiness_rejects_an_inactive_catalog_owner(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "inactive-catalog-owner.sqlite3")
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
) -> None:
    database_url = _database_url(tmp_path / "global-owner-only.sqlite3")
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


def test_readiness_rejects_wrong_alembic_revision(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "old.sqlite3")
    command.upgrade(build_alembic_config(database_url), BASELINE_REVISION)
    client = TestClient(create_app(settings=Settings(database_url=database_url)))

    response = client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json()["error_code"] == "schema_revision_mismatch"
    assert response.json()["revision"] == BASELINE_REVISION
    assert response.json()["checks"]["database"] == "ok"
    assert response.json()["checks"]["schema"] == "error"
    assert str(tmp_path) not in response.text


def test_readiness_rejects_locked_database_with_safe_error(tmp_path: Path) -> None:
    database_url = _database_url(tmp_path / "locked.sqlite3")
    upgrade_database(database_url)
    _add_complete_owner_coverage(database_url)
    engine = build_engine(
        database_url,
        sqlite_busy_timeout_ms=100,
        sqlite_wal_enabled=True,
    )
    blocker = engine.connect()
    blocker.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        client = TestClient(
            create_app(
                settings=Settings(
                    database_url=database_url,
                    sqlite_busy_timeout_ms=100,
                )
            )
        )

        response = client.get("/api/health/ready")
    finally:
        blocker.exec_driver_sql("ROLLBACK")
        blocker.close()
        engine.dispose()

    assert response.status_code == 503
    assert response.json()["error_code"] == "database_not_writable"
    assert response.json()["checks"]["writable"] == "error"
    assert str(tmp_path) not in response.text


def test_readiness_rejects_files_that_allow_lock_but_not_write() -> None:
    with tempfile.TemporaryDirectory(prefix="blockwart-read-only-") as directory:
        database_directory = Path(directory)
        database_directory.chmod(0o755)
        database_path = database_directory / "read-only.sqlite3"
        database_url = _database_url(database_path)
        upgrade_database(database_url)
        _add_complete_owner_coverage(database_url)
        keeper = sqlite3.connect(database_path)
        keeper.execute("SELECT version_num FROM alembic_version").fetchall()
        sqlite_files = (
            database_path,
            Path(f"{database_path}-wal"),
            Path(f"{database_path}-shm"),
        )
        assert all(path.exists() for path in sqlite_files)
        for path in sqlite_files:
            path.chmod(0o444)
        database_directory.chmod(0o555)

        try:
            status_code, payload = _readiness_response_for_read_only_database(database_url)
        finally:
            database_directory.chmod(0o755)
            for path in sqlite_files:
                if path.exists():
                    path.chmod(0o644)
            keeper.close()

        assert status_code == 503
        assert payload["error_code"] == "database_not_writable"
        assert payload["checks"]["writable"] == "error"
        assert str(database_directory) not in json.dumps(payload)


def _readiness_response_for_read_only_database(database_url: str) -> tuple[int, dict]:
    if os.geteuid() != 0:
        response = TestClient(
            create_app(
                settings=Settings(
                    database_url=database_url,
                    sqlite_busy_timeout_ms=100,
                )
            )
        ).get("/api/health/ready")
        return response.status_code, response.json()

    script = """
import json
import sys
from typing import Annotated
from urllib.parse import quote

import pytest

from fastapi import Depends
from fastapi.testclient import TestClient
from blockwart.config import Settings
from blockwart.main import create_app

response = TestClient(
    create_app(
        settings=Settings(
            database_url=sys.argv[1],
            sqlite_busy_timeout_ms=100,
        )
    )
).get("/api/health/ready")
print(json.dumps({"status_code": response.status_code, "payload": response.json()}))
"""
    nobody = pwd.getpwnam("nobody")
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "-c", script, database_url],
        capture_output=True,
        check=True,
        cwd="/",
        env=environment,
        group=nobody.pw_gid,
        text=True,
        user=nobody.pw_uid,
    )
    result = json.loads(completed.stdout)
    return int(result["status_code"]), result["payload"]


def test_container_healthcheck_deadlines_exceed_default_sqlite_lock_wait() -> None:
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    docker_timeout_match = re.search(r"HEALTHCHECK .*--timeout=(\d+)s", dockerfile)
    http_timeout_match = re.search(r"urlopen\(.*timeout=(\d+)\)", dockerfile)
    assert docker_timeout_match is not None
    assert http_timeout_match is not None

    sqlite_wait_seconds = Settings.model_fields["sqlite_busy_timeout_ms"].default / 1000
    http_timeout_seconds = int(http_timeout_match.group(1))
    docker_timeout_seconds = int(docker_timeout_match.group(1))

    assert sqlite_wait_seconds < http_timeout_seconds < docker_timeout_seconds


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
