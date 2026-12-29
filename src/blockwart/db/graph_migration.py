"""Offline one-time 0034 -> graph cutover. No changes to the source or backup."""

import json
from contextlib import ExitStack
from datetime import UTC, datetime
from itertools import zip_longest

from sqlalchemy import Connection, String, inspect, select
from sqlalchemy.engine import make_url

import blockwart.models  # noqa: F401 - register every mapped table
from blockwart.db.base import Base
from blockwart.db.graph_history import audit_bindings_match
from blockwart.db.graph_history import count_unbound_audit as _unbound_audit
from blockwart.db.graph_preflight import PreflightError, validate_input
from blockwart.db.graph_research import check_research_links
from blockwart.db.graph_storage import (
    SOURCE_REVISION,
    _unique_keys,
    check_graph_types,
    install_graph_storage,
)
from blockwart.db.graph_transfer import (
    assert_empty_target,
    copy_rows,
    sqlite_value,
    unsafe_sequences,
)
from blockwart.db.legacy_endpoints import project_legacy_endpoints
from blockwart.db.session import build_engine, build_read_only_engine
from blockwart.db.sqlite_import import open_snapshot, sqlite_database_path

_TABLES = Base.metadata.tables
_GRAPH_COLUMNS = {"graph_domain", "graph_type", "graph_version", "graph_properties"}
_EXTRA = {
    "audit_events": {"object_instance_id", "peer_instance_ids"},
    "catalog_objects": _GRAPH_COLUMNS | {"graph_ref"},
    "project_records": _GRAPH_COLUMNS,
    "relationships": _GRAPH_COLUMNS | {"source_instance_id", "target_instance_id"},
}


class MigrationError(ValueError):
    """Preserve stable codes, known tables and sanitized preflight context only."""

    def __init__(self, code: str, *tables: str, preflight: PreflightError | None = None):
        super().__init__(code)
        self.code = code
        self.tables = tuple(sorted(tables))
        self.stage = preflight.stage if preflight else None
        self.object_id = preflight.object_id if preflight else None
        self.field = preflight.field if preflight else None


def _connect(stack: ExitStack, url: str, *, writable: bool = False) -> Connection:
    if not writable and make_url(url).get_backend_name() == "sqlite":
        engine = open_snapshot(url)
    else:
        engine = build_engine(url) if writable else build_read_only_engine(url)
    stack.callback(engine.dispose)
    conn = stack.enter_context(engine.connect())
    stack.enter_context(conn.begin())
    if conn.dialect.name == "postgresql":
        if not writable:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    return conn


def _layout(
    conn: Connection, *, target: bool = False, revision: str = SOURCE_REVISION, tables=_TABLES,
) -> bool:
    inspector = inspect(conn)
    names = set(inspector.get_table_names())
    graph = target and "graph_types" in names
    expected = set(tables) | {"alembic_version"}
    if graph:
        expected.add("graph_types")
        if "project_research_links" in names:
            expected.add("project_research_links")
    if "alembic_version" not in names or conn.exec_driver_sql(
        "SELECT version_num FROM alembic_version"
    ).scalars().all() != [revision]:
        raise MigrationError("unsupported_revision")
    if names != expected:
        raise MigrationError("unexpected_schema", *(tables.keys() - names))
    if "project_research_links" in names:
        # Earlier graphs have no extension. Never install it on a retry
        # or silently accept writes absent from the frozen source.
        try:
            check_research_links(conn)
        except ValueError:
            raise MigrationError("unexpected_schema", "project_research_links") from None
        if conn.exec_driver_sql("SELECT 1 FROM project_research_links LIMIT 1").first():
            raise MigrationError("target_mismatch", "project_research_links")
    columns = inspector.get_multi_columns()
    bad = []
    for name, table in tables.items():
        required = set(table.c.keys())
        if graph:
            required.update(_EXTRA.get(name, ()))
        if {c["name"] for c in columns[None, name]} != required:
            bad.append(name)
    if bad:
        raise MigrationError("unexpected_columns", *bad)
    if conn.dialect.name == "sqlite":
        if conn.exec_driver_sql("PRAGMA integrity_check").scalars().all() != ["ok"]:
            raise MigrationError("invalid_sqlite")
        if conn.exec_driver_sql("PRAGMA foreign_key_check").first():
            raise MigrationError("invalid_foreign_key")
    return graph


def _utc(value):
    if isinstance(value, datetime) and value.tzinfo:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def _rows(conn, table):
    # Explicit binary order avoids mismatches between system and SQLite collations.
    collation = "C" if conn.dialect.name == "postgresql" else "BINARY"
    order = [c.collate(collation) if isinstance(c.type, String) else c for c in table.primary_key]
    query = select(table).order_by(*order)
    if conn.dialect.name == "sqlite":
        # Read both SQLite inputs without SQLAlchemy result coercion. In
        # particular, 2 and 1 would otherwise compare equal as booleans.
        with conn.exec_driver_sql(str(query.compile(dialect=conn.dialect))) as result:
            for row in result:
                try:
                    yield tuple(sqlite_value(c, v) for c, v in zip(table.c, row, strict=True))
                except ValueError:
                    raise MigrationError("invalid_sqlite_value", table.name) from None
        return
    with conn.execute(query.execution_options(yield_per=256)) as result:
        for row in result:
            yield tuple(map(_utc, row))


def _invalid_constant(_):
    raise ValueError("invalid JSON number")


def _compare(source, other, code, *, check_json=False, tables=_TABLES):
    counts = {}
    mismatched = []
    invalid = set()
    for name, table in tables.items():
        total = 0
        fields = [i for i, c in enumerate(table.c) if c.name.endswith("_json")]
        differs = False
        for left, right in zip_longest(_rows(source, table), _rows(other, table)):
            if left != right:
                differs = True
            if left is None:
                continue
            total += 1
            if check_json:
                for i in fields:
                    if left[i] is not None:
                        try:
                            json.loads(
                                left[i],
                                object_pairs_hook=_unique_keys,
                                parse_constant=_invalid_constant,
                            )
                        except (TypeError, ValueError):
                            invalid.add(name)
        counts[name] = total
        if differs:
            mismatched.append(name)
    if mismatched:
        raise MigrationError(code, *mismatched)
    if invalid:
        raise MigrationError("invalid_json", *invalid)
    return counts


def _run(source, backup, target, *, apply):
    backend = source.dialect.name
    pg_names = [
        c.exec_driver_sql("SELECT current_database()").scalar_one()
        for c in (source, backup, target)
        if c.dialect.name == "postgresql"
    ]
    if len(set(pg_names)) != len(pg_names):
        raise MigrationError("distinct_databases_required")
    _layout(source)
    _layout(backup)
    counts = _compare(source, backup, "backup_mismatch", check_json=True)
    if backend == "sqlite":
        restored = project_legacy_endpoints(source)
        if restored:
            counts["restored_access_endpoints"] = restored
    try:
        validate_input(source)
    except PreflightError as exc:
        raise MigrationError("invalid_source", preflight=exc) from None
    except ValueError:
        raise MigrationError("invalid_source") from None
    counts["unbound_legacy_audit"] = _unbound_audit(source)
    if _unbound_audit(backup) != counts["unbound_legacy_audit"]:
        raise MigrationError("backup_mismatch", "audit_events")
    if apply:
        # Acquire all target write locks before inspecting its contents. No
        # concurrent insert can race the emptiness or restored-copy check.
        tables = ", ".join(sorted(_TABLES) + ["alembic_version"])
        target.exec_driver_sql(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE")
    installed = _layout(target, target=True)
    if installed or backend == "postgresql":
        _compare(source, target, "target_mismatch")
        if unsafe := unsafe_sequences(target):
            raise MigrationError("target_mismatch", *unsafe)
    else:
        try:
            assert_empty_target(target)
        except ValueError:
            raise MigrationError("target_not_empty") from None
    status = "ready"
    if installed:
        check_graph_types(target)
        status = "already_migrated"
    elif apply:
        if backend == "sqlite":
            copy_rows(source, target)
        install_graph_storage(target)
        check_graph_types(target)
        target.exec_driver_sql("SET CONSTRAINTS ALL IMMEDIATE")
        _compare(source, target, "verification_failed")
        status = "migrated"
    if installed or apply:
        if not audit_bindings_match(source, target):
            code = "target_mismatch" if installed else "verification_failed"
            raise MigrationError(code, "audit_events")
    elif backend == "postgresql" and _unbound_audit(target) != counts["unbound_legacy_audit"]:
        raise MigrationError("verification_failed", "audit_events")
    return {"status": status, "source": backend, "counts": counts}


def migrate_graph(
    source_url: str, backup_url: str, target_url: str, *, apply: bool = False
) -> dict:
    """Compare the frozen source, independent backup and dedicated PG target."""
    try:
        if not all((source_url, backup_url, target_url)):
            raise MigrationError("missing_database")
        origin, saved, destination = map(make_url, (source_url, backup_url, target_url))
        backend = origin.get_backend_name()
        if (
            backend not in {"sqlite", "postgresql"}
            or saved.get_backend_name() != backend
            or destination.get_backend_name() != "postgresql"
        ):
            raise MigrationError("unsupported_backend")
        if backend == "sqlite":
            a, b = sqlite_database_path(origin), sqlite_database_path(saved)
            if not a or not b or a.samefile(b):
                raise MigrationError("distinct_databases_required")
        with ExitStack() as stack:
            source = _connect(stack, source_url)
            backup = _connect(stack, backup_url)
            target = _connect(stack, target_url, writable=apply)
            return _run(source, backup, target, apply=apply)
    except MigrationError:
        raise
    except Exception:
        # Connection errors, rejected DDL and JSON errors may contain source values.
        raise MigrationError("migration_failed") from None
