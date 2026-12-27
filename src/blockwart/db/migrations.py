from __future__ import annotations

from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, inspect, make_url

from blockwart.config import get_settings
from blockwart.db.graph_storage import SOURCE_REVISION, check_graph_types, install_graph_storage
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
    """Never install into a populated schema or commit a partial bootstrap."""
    with engine.begin() as conn:
        tables = set(inspect(conn).get_table_names())
        if tables:
            if import_target or "graph_types" not in tables:
                raise OfflineMigrationRequired("Use migrate-graph with a verified backup")
            check_graph_types(conn)
        else:
            config.attributes["connection"] = conn
            command.upgrade(config, SOURCE_REVISION)
            if not import_target:
                install_graph_storage(conn)
        if MigrationContext.configure(conn).get_current_heads() != (SOURCE_REVISION,):
            raise DatabaseMigrationError("Unexpected database revision")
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
        if engine.dialect.name == "postgresql":
            return _initialize_postgres(engine, config)
        with engine.connect() as connection:
            tables = set(inspect(connection).get_table_names())
            current_heads = set(MigrationContext.configure(connection).get_current_heads())

        user_tables = tables - {"alembic_version"}
        if user_tables and not current_heads:
            _adopt_unversioned_baseline(engine, config)

        command.upgrade(config, "head")
        return check_database_revision(effective_url)
    except DatabaseMigrationError:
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


def _adopt_unversioned_baseline(engine, config: Config) -> None:
    baseline_metadata = _historical_baseline_metadata(
        config.get_main_option("script_location")
    )
    with engine.connect() as connection:
        migration_context = MigrationContext.configure(
            connection,
            opts={"compare_type": True},
        )
        schema_differences = compare_metadata(migration_context, baseline_metadata)

    if schema_differences:
        raise DatabaseMigrationError(
            "Unversioned database schema does not match the Blockwart baseline"
        )

    command.stamp(config, BASELINE_REVISION)


@cache
def _historical_baseline_metadata(script_location: str) -> MetaData:
    with TemporaryDirectory(prefix="blockwart-baseline-") as directory:
        reference_url = f"sqlite:///{Path(directory) / 'baseline.sqlite3'}"
        reference_config = build_alembic_config(reference_url)
        reference_config.set_main_option("script_location", script_location)
        command.upgrade(reference_config, BASELINE_REVISION)

        reference_engine = build_engine(reference_url)
        try:
            table_names = set(inspect(reference_engine).get_table_names()) - {
                "alembic_version"
            }
            baseline_metadata = MetaData()
            baseline_metadata.reflect(
                bind=reference_engine,
                only=sorted(table_names),
            )
        finally:
            reference_engine.dispose()

    return baseline_metadata
