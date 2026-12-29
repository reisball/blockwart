"""Prepare a verified, separate working restore for the fixed 0034 graph importer."""

from contextlib import ExitStack
from itertools import combinations

from alembic import command
from sqlalchemy import URL, create_engine, make_url

from blockwart.db.graph_migration import (
    _TABLES,
    MigrationError,
    _compare,
    _connect,
    _layout,
)
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.graph_transfer import _sequence, unsafe_sequences
from blockwart.db.migrations import build_alembic_config
from blockwart.db.sqlite_import import sqlite_database_path

# 0031/32 and 0034 only widen constraints and add an index. 0033 adds
# the first Safe custody table. No existing application row is transformed.
_PRE_SAFE = {"20261023_0030", "20261026_0031", "20261028_0032"}
_SUPPORTED = _PRE_SAFE | {"20261111_0033"}


def _sqlite_working_copy(stack, urls, apply):
    paths = [sqlite_database_path(make_url(url)) for url in urls]
    if not all(p and p.is_file() for p in paths):
        raise MigrationError("missing_database")
    if any(a.samefile(b) for a, b in combinations(paths, 2)):
        raise MigrationError("distinct_databases_required")

    # Require an existing plain file target. Never reinterpret an input URI
    # (especially mode=ro) as a request to write. Use one private connection.
    if make_url(urls[-1]).query:
        raise MigrationError("invalid_working_copy")
    if not apply:
        return _connect(stack, urls[-1])
    engine = create_engine(
        URL.create(
            "sqlite",
            database=paths[-1].resolve(strict=True).as_uri(),
            query={"mode": "rw", "uri": "true"},
        )
    )
    stack.callback(engine.dispose)
    conn = stack.enter_context(engine.connect())
    stack.enter_context(conn.begin())
    # Alembic rebuilds referenced SQLite tables. As in migrations/env.py,
    # check all foreign keys before commit; explicit BEGIN also covers DDL.
    conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
    conn.exec_driver_sql("BEGIN IMMEDIATE")
    return conn


def _check_sequences(source, other, tables, code):
    # A default or reset sequence may still be collision-free. Compare the
    # stored pair without advancing anything, even for an unused sequence.
    for name, table in tables.items():
        column = table.autoincrement_column
        if column is None:
            continue
        states = []
        for conn in (source, other):
            sequence = _sequence(conn, column)
            if not sequence:
                raise MigrationError(code, name)
            states.append(
                conn.exec_driver_sql(f"SELECT last_value, is_called FROM {sequence}").one()
            )
        if states[0] != states[1]:
            raise MigrationError(code, name)


def _prepare(source, backup, work, apply):
    backend = source.dialect.name
    if backend == "postgresql":
        names = {
            c.exec_driver_sql("SELECT current_database()").scalar_one()
            for c in (source, backup, work)
        }
        if len(names) != 3:
            raise MigrationError("distinct_databases_required")
    revision = source.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    if revision not in _SUPPORTED:
        raise MigrationError("unsupported_revision")
    tables = {
        name: table
        for name, table in _TABLES.items()
        if name != "safe_operations" or revision not in _PRE_SAFE
    }
    if apply and backend == "postgresql":
        names = ", ".join(sorted(tables) + ["alembic_version"])
        work.exec_driver_sql(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE")
    for conn in (source, backup, work):
        _layout(conn, revision=revision, tables=tables)
    counts = _compare(source, backup, "backup_mismatch", check_json=True, tables=tables)
    _compare(source, work, "target_mismatch", tables=tables)
    if backend == "postgresql":
        _check_sequences(source, backup, tables, "backup_mismatch")
        _check_sequences(source, work, tables, "target_mismatch")
        if unsafe := unsafe_sequences(work):
            raise MigrationError("target_mismatch", *unsafe)
    if apply:
        config = build_alembic_config(work.engine.url.render_as_string(hide_password=False))
        config.attributes["connection"] = work
        command.upgrade(config, SOURCE_REVISION)
        _layout(work)
        if backend == "postgresql":
            _check_sequences(source, work, tables, "verification_failed")
        _compare(source, work, "verification_failed", tables=tables)
        if (
            revision in _PRE_SAFE
            and work.exec_driver_sql("SELECT 1 FROM safe_operations LIMIT 1").first()
        ):
            raise MigrationError("verification_failed", "safe_operations")
    return {
        "status": "prepared" if apply else "ready",
        "source": backend,
        "from_revision": revision,
        "to_revision": SOURCE_REVISION,
        "counts": counts,
    }


def prepare_legacy(
    source_url: str, backup_url: str, target_url: str, *, apply: bool = False
) -> dict:
    """Compare three frozen copies; upgrade only the working one, transactionally."""
    try:
        urls = source_url, backup_url, target_url
        backends = {make_url(url).get_backend_name() for url in urls}
        if backends not in ({"sqlite"}, {"postgresql"}):
            raise MigrationError("unsupported_backend")
        with ExitStack() as stack:
            source = _connect(stack, source_url)
            backup = _connect(stack, backup_url)
            if "sqlite" in backends:
                work = _sqlite_working_copy(stack, urls, apply)
            else:
                work = _connect(stack, target_url, writable=apply)
            return _prepare(source, backup, work, apply)
    except MigrationError:
        raise
    except Exception:
        raise MigrationError("preparation_failed") from None
