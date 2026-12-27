"""Offline one-time 0034 -> graph cutover. No changes to the source or backup."""

import json
from collections.abc import Mapping
from contextlib import ExitStack
from datetime import UTC, datetime
from itertools import zip_longest

from sqlalchemy import Connection, String, inspect, select
from sqlalchemy.engine import make_url

import blockwart.models  # noqa: F401 - register every mapped table
from blockwart.db.base import Base
from blockwart.db.graph_preflight import validate_input
from blockwart.db.graph_storage import (
    SOURCE_REVISION,
    _unique_keys,
    check_graph_types,
    install_graph_storage,
)
from blockwart.db.graph_transfer import assert_empty_target, copy_rows, sqlite_value
from blockwart.db.session import build_engine, build_read_only_engine, sqlite_database_path
from blockwart.domain.network_routes import PATH_RELATION_TYPES
from blockwart.services.audit import AUDIT_DETAILS_VERSION

_TABLES = Base.metadata.tables
_GRAPH_COLUMNS = {"graph_domain", "graph_type", "graph_version", "graph_properties"}
_EXTRA = {
    "catalog_objects": _GRAPH_COLUMNS | {"graph_ref"},
    "project_records": _GRAPH_COLUMNS,
    "relationships": _GRAPH_COLUMNS | {"source_instance_id", "target_instance_id"},
}


class MigrationError(ValueError):
    """Only stable codes and known table names can leave the offline coordinator."""

    def __init__(self, code: str, *tables: str):
        super().__init__(code)
        self.code = code
        self.tables = tuple(sorted(tables))


def _connect(stack: ExitStack, url: str, *, writable: bool = False) -> Connection:
    engine = build_engine(url) if writable else build_read_only_engine(url)
    stack.callback(engine.dispose)
    conn = stack.enter_context(engine.connect())
    stack.enter_context(conn.begin())
    if conn.dialect.name == "postgresql":
        if not writable:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
    return conn


def _layout(conn: Connection, *, target: bool = False) -> bool:
    inspector = inspect(conn)
    names = set(inspector.get_table_names())
    graph = target and "graph_types" in names
    expected = set(_TABLES) | {"alembic_version"}
    if graph:
        expected.add("graph_types")
    if "alembic_version" not in names or conn.exec_driver_sql(
        "SELECT version_num FROM alembic_version"
    ).scalars().all() != [SOURCE_REVISION]:
        raise MigrationError("unsupported_revision")
    if names != expected:
        raise MigrationError("unexpected_schema", *(_TABLES.keys() - names))
    columns = inspector.get_multi_columns()
    bad = []
    for name, table in _TABLES.items():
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


def _compare(source, other, code, *, check_json=False):
    counts = {}
    mismatched = []
    invalid = set()
    for name, table in _TABLES.items():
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


def _unbound_audit(conn: Connection) -> int:
    """Count unmatched evidence only. Never assign events based on a reused public ID."""
    objects = _TABLES["catalog_objects"].c
    instances = {
        f"{kind}:{key}": instance
        for kind, key, instance in conn.execute(
            select(objects.kind, objects.id, objects.instance_id)
        )
    }
    records = _TABLES["project_records"].c
    owners = dict(conn.execute(select(records.id, records.project_instance_id)).all())
    events = _TABLES["audit_events"].c
    query = select(events.object_id, events.action, events.details_json)
    unbound = 0
    with conn.execute(query.execution_options(yield_per=256)) as rows:
        for key, action, raw in rows:
            details = json.loads(raw)
            if not _has_instance_evidence(key, action, details, instances, owners):
                unbound += 1
    return unbound


def _has_instance_evidence(key, action, details, instances, owners):
    if not key or not isinstance(details, Mapping) or details.get("event") != action:
        return False
    if action == "project_record_save":
        # In 0.2 record saves, version is the record revision, not the audit format.
        record = details.get("record_id")
        return (
            isinstance(record, str)
            and record in owners
            and owners[record] == instances.get(f"project:{key}")
        )
    if details.get("version") != AUDIT_DETAILS_VERSION:
        return False
    relation = details.get("relation_type")
    if (
        action
        not in {
            "relationship_create",
            "relationship_metadata_replace",
            "relationship_delete",
            "seed_relationship_create",
        }
        or not isinstance(relation, str)
        or relation not in PATH_RELATION_TYPES
    ):
        return False
    recorded = details.get("path_instances")
    if not isinstance(recorded, Mapping):
        return False
    refs = (details.get("from_ref"), details.get("to_ref"))
    return all(
        isinstance(ref, str) and ref in instances and recorded.get(ref) == instances[ref]
        for ref in refs
    ) and any(ref.partition(":")[2] == key for ref in refs)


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
    try:
        validate_input(source)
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
    if (installed or backend == "postgresql" or apply) and (
        _unbound_audit(target) != counts["unbound_legacy_audit"]
    ):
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
