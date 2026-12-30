from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, make_url

from blockwart.config import get_settings
from blockwart.db.graph_research import check_research_links, install_research_links
from blockwart.db.graph_storage import SOURCE_REVISION, install_graph_storage
from blockwart.db.graph_upgrade import RetiredDataError, upgrade_graph_registry
from blockwart.db.session import build_engine, build_read_only_engine

BASELINE_REVISION = "20260516_0001"
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"


class DatabaseMigrationError(RuntimeError):
    """Stable public error for migration or revision failures."""


def build_alembic_config(database_url: str | None = None) -> Config:
    effective_url = database_url or get_settings().database_url
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", effective_url.replace("%", "%%"))
    config.attributes["database_url"] = effective_url
    return config


class OfflineMigrationRequired(DatabaseMigrationError):
    """Existing catalogs must use the backup-verified offline coordinator."""


def _initialize_postgres(engine, config: Config, *, import_target: bool = False) -> str:
    """Bootstrap an empty database or extend a verified graph transactionally."""
    with engine.begin() as conn:
        tables = set(inspect(conn).get_table_names())
        if tables:
            if import_target or "graph_types" not in tables:
                raise OfflineMigrationRequired("Use migrate-graph with a verified backup")
            if MigrationContext.configure(conn).get_current_heads() != (SOURCE_REVISION,):
                raise DatabaseMigrationError("Unexpected database revision")
            upgrade_graph_registry(conn)
        else:
            config.attributes["connection"] = conn
            command.upgrade(config, SOURCE_REVISION)
            if not import_target:
                install_graph_storage(conn)
        if MigrationContext.configure(conn).get_current_heads() != (SOURCE_REVISION,):
            raise DatabaseMigrationError("Unexpected database revision")
        if tables:
            if "project_research_links" in tables:
                check_research_links(conn)
            else:
                install_research_links(conn)
    return SOURCE_REVISION


def prepare_import_target(database_url: str) -> str:
    """Only for an explicitly designated, empty SQLite-to-PostgreSQL target."""
    if not database_url or make_url(database_url).get_backend_name() != "postgresql":
        raise DatabaseMigrationError("An explicit PostgreSQL import target is required")
    engine = build_engine(database_url)
    try:
        return _initialize_postgres(engine, build_alembic_config(database_url), import_target=True)
    finally:
        engine.dispose()


def upgrade_database(database_url: str | None = None) -> str:
    engine = None

    try:
        config = build_alembic_config(database_url)
        effective_url = str(config.attributes["database_url"])
        engine = build_engine(effective_url)
        return _initialize_postgres(engine, config)
    except (DatabaseMigrationError, RetiredDataError):
        raise
    except Exception as exc:
        raise DatabaseMigrationError("Database migration failed") from exc
    finally:
        if engine is not None:
            engine.dispose()


def check_database_revision(
    database_url: str | None = None,
    *,
    read_only: bool = False,
) -> str:
    engine = None

    try:
        config = build_alembic_config(database_url)
        effective_url = str(config.attributes["database_url"])
        expected_heads = set(ScriptDirectory.from_config(config).get_heads())
        engine = (
            build_read_only_engine(effective_url)
            if read_only
            else build_engine(effective_url)
        )
        with engine.connect() as connection:
            current_heads = set(MigrationContext.configure(connection).get_current_heads())
    except DatabaseMigrationError:
        raise
    except Exception as exc:
        raise DatabaseMigrationError("Database revision check failed") from exc
    finally:
        if engine is not None:
            engine.dispose()

    if current_heads != expected_heads:
        raise DatabaseMigrationError("Database revision does not match the application")
    return next(iter(current_heads))
