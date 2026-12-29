from __future__ import annotations

from dataclasses import dataclass

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from blockwart.config import Settings
from blockwart.db.graph_storage import check_graph_types
from blockwart.db.migrations import build_alembic_config
from blockwart.db.session import build_engine
from blockwart.services.access import OwnerCoverageError, ensure_complete_owner_coverage

CHECK_NAMES = ("database", "schema", "authorization", "writable", "graph")
READINESS_LOCK_TIMEOUT_SECONDS = 2


@dataclass(frozen=True)
class DatabaseReadiness:
    revision: str
    checks: dict[str, str]


class DatabaseReadinessError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        checks: dict[str, str],
        revision: str | None = None,
    ) -> None:
        super().__init__("Database readiness check failed")
        self.code = code
        self.checks = checks
        self.revision = revision


def check_database_readiness(settings: Settings) -> DatabaseReadiness:
    checks = {name: "unknown" for name in CHECK_NAMES}
    engine = None
    revision: str | None = None
    try:
        config = build_alembic_config(settings.database_url)
        expected_heads = set(ScriptDirectory.from_config(config).get_heads())
        engine = build_engine(settings.database_url)
        with engine.connect() as connection:
            if connection.scalar(text("SELECT 1")) != 1:
                raise RuntimeError("Database SELECT probe failed")
            checks["database"] = "ok"

            current_heads = set(MigrationContext.configure(connection).get_current_heads())
            revision = ",".join(sorted(current_heads)) or None
            if current_heads != expected_heads:
                checks["schema"] = "error"
                raise DatabaseReadinessError(
                    "schema_revision_mismatch",
                    checks=checks,
                    revision=revision,
                )
            checks["graph"] = "error"
            try:
                check_graph_types(connection)
                checks["graph"] = "ok"
            except (SQLAlchemyError, ValueError) as exc:
                checks["schema"] = "error"
                raise DatabaseReadinessError(
                    "graph_migration_required", checks=checks, revision=revision
                ) from exc
            checks["schema"] = "ok"

            connection.rollback()
            try:
                connection.exec_driver_sql(
                    f"SET LOCAL lock_timeout = '{READINESS_LOCK_TIMEOUT_SECONDS}s'"
                )
                write_probe = connection.execute(
                    text(
                        "UPDATE alembic_version "
                        "SET version_num = :probe_revision "
                        "WHERE version_num = :current_revision"
                    ),
                    {
                        "probe_revision": "__blockwart_readiness_probe__",
                        "current_revision": revision,
                    },
                )
                if write_probe.rowcount != 1:
                    raise RuntimeError("Database write probe did not update the schema revision")
                connection.rollback()
            except Exception as exc:
                connection.rollback()
                checks["writable"] = "error"
                raise DatabaseReadinessError(
                    "database_not_writable",
                    checks=checks,
                    revision=revision,
                ) from exc
            checks["writable"] = "ok"

            try:
                with Session(bind=connection) as session:
                    ensure_complete_owner_coverage(session)
            except OwnerCoverageError as exc:
                checks["authorization"] = "error"
                raise DatabaseReadinessError(
                    exc.code,
                    checks=checks,
                    revision=revision,
                ) from exc
            checks["authorization"] = "ok"
    except DatabaseReadinessError:
        raise
    except Exception as exc:
        if checks["database"] == "unknown":
            checks["database"] = "error"
        raise DatabaseReadinessError(
            "database_unavailable",
            checks=checks,
            revision=revision,
        ) from exc
    finally:
        if engine is not None:
            engine.dispose()

    return DatabaseReadiness(revision=revision or "", checks=checks)
