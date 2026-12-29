"""Lossless row transfer between the two 0034 schemas, before graph installation.

The coordinator owns the frozen source, exclusive target locks, verification
and transaction. Any failure must roll back the whole target transaction.
"""

import re
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy import Connection

from blockwart.db.base import Base
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.models import CatalogObject, ObjectRevisionClock
from blockwart.models.auth import PrincipalInvariantCount

_COUNTS = PrincipalInvariantCount.__table__
_CLOCKS = ObjectRevisionClock.__table__
_OBJECTS = CatalogObject.__table__
_BOOTSTRAP = [("catalog_owner", 0), ("platform_admin", 0)]
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)


def _check_layout(conn: Connection) -> None:
    # Never silently omit a table or let a missing column acquire a new default.
    inspector = sa.inspect(conn)
    if set(inspector.get_table_names()) != {*Base.metadata.tables, "alembic_version"}:
        raise ValueError("unexpected transfer tables")
    if conn.exec_driver_sql("SELECT version_num FROM alembic_version").all() != [
        (SOURCE_REVISION,)
    ]:
        raise ValueError("unexpected transfer revision")
    columns = inspector.get_multi_columns()
    for table in Base.metadata.sorted_tables:
        if {c["name"] for c in columns[None, table.name]} != set(table.c.keys()):
            raise ValueError(f"unexpected columns in {table.name}")


def _counts(conn: Connection) -> list:
    return conn.execute(
        sa.select(_COUNTS.c.invariant, _COUNTS.c.active_count).order_by(_COUNTS.c.invariant)
    ).all()


def _sequence(target: Connection, column: sa.Column) -> str | None:
    # PostgreSQL returns a schema-qualified, quoted identifier for both
    # SERIAL and IDENTITY, even after a table rename (relationships).
    return target.scalar(
        sa.select(sa.func.pg_get_serial_sequence(column.table.name, column.name))
    )


def unsafe_sequences(target: Connection) -> list[str]:
    """Inspect restored ascending IDs without calling nextval or changing the target."""
    unsafe = []
    for table in Base.metadata.sorted_tables:
        column = table.autoincrement_column
        if column is None:
            continue
        sequence = _sequence(target, column)
        if not sequence:
            unsafe.append(table.name)
            continue
        last, called, increment, upper = target.execute(
            sa.text(
                f"SELECT last_value, is_called, seqincrement, seqmax FROM {sequence} "
                "CROSS JOIN pg_sequence WHERE seqrelid = CAST(:sequence AS regclass)"
            ),
            {"sequence": sequence},
        ).one()
        next_id = last + increment if called else last
        maximum = target.scalar(sa.select(sa.func.max(column)))
        if increment < 1 or next_id > upper or (maximum is not None and next_id <= maximum):
            unsafe.append(table.name)
    return unsafe


def _preflight(target: Connection) -> dict[sa.Table, str]:
    if target.dialect.name != "postgresql":
        raise ValueError("transfer requires a PostgreSQL target")
    _check_layout(target)
    if _counts(target) != _BOOTSTRAP:
        raise ValueError("unexpected target invariant counts")
    sequences = {}
    for table in Base.metadata.sorted_tables:
        if table is not _COUNTS and target.scalar(sa.select(sa.exists().select_from(table))):
            raise ValueError(f"target table {table.name} is not empty")
        column = table.autoincrement_column
        if column is not None:
            sequence = _sequence(target, column)
            if not sequence or target.exec_driver_sql(
                f"SELECT last_value, is_called FROM {sequence}"
            ).one() != (1, False):
                raise ValueError(f"unexpected target sequence for {table.name}")
            sequences[table] = sequence
    return sequences


def assert_empty_target(target: Connection) -> None:
    """Accept only a fresh PostgreSQL 0034 target, including its two seed rows."""
    _preflight(target)


def sqlite_value(column: sa.Column, value: object) -> object:
    # SQLite's normal Boolean result processor treats any nonzero value as
    # True, and fromisoformat silently truncates sub-microsecond precision.
    kind = column.type
    if value is None and column.nullable:
        return None
    if isinstance(kind, sa.Boolean) and type(value) is int and value in (0, 1):
        return bool(value)
    if isinstance(kind, sa.Integer) and type(value) is int and -(2**31) <= value < 2**31:
        return value
    if isinstance(kind, sa.String) and isinstance(value, str) and "\x00" not in value:
        if kind.length is None or len(value) <= kind.length:
            return value
    if isinstance(kind, sa.DateTime) and isinstance(value, str) and _TIMESTAMP.fullmatch(value):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                stamp = stamp.astimezone(UTC).replace(tzinfo=None)
            return stamp
        except (ValueError, OverflowError):
            pass
    raise ValueError(f"unrepresentable SQLite value in {column.table.name}.{column.name}")


def _copy_table(source: Connection, target: Connection, table: sa.Table) -> None:
    # Identifiers come only from application metadata. Read raw SQLite values
    # before SQLAlchemy's result processors can coerce them.
    query = f"SELECT * FROM {table.name}"
    if table is _CLOCKS:
        # INSERT on catalog_objects has already recreated all live clocks.
        # Only the retained high-water marks of deleted objects are missing.
        query += " WHERE NOT EXISTS (SELECT 1 FROM catalog_objects WHERE id = object_id)"
    with source.exec_driver_sql(query) as rows:
        for batch in rows.mappings().partitions(256):
            target.execute(
                table.insert(),
                [{c.name: sqlite_value(c, row[c.name]) for c in table.c} for row in batch],
            )


def copy_rows(source: Connection, target: Connection) -> None:
    """Copy all 0034 application rows, without committing or disabling triggers."""
    if source.dialect.name != "sqlite" or not target.in_transaction():
        raise ValueError("transfer requires SQLite and a PostgreSQL transaction")
    sequences = _preflight(target)
    _check_layout(source)
    mismatched = (
        sa.select(_OBJECTS.c.id)
        .outerjoin(_CLOCKS, _OBJECTS.c.id == _CLOCKS.c.object_id)
        .where(_OBJECTS.c.revision.is_distinct_from(_CLOCKS.c.revision))
        .limit(1)
    )
    if source.execute(mismatched).first() is not None:
        raise ValueError("inconsistent source revision clocks")
    for table in Base.metadata.sorted_tables:
        if table is not _COUNTS:
            _copy_table(source, target, table)
    # The principal triggers maintain both bootstrap rows during insertion.
    if _counts(target) != _counts(source):
        raise ValueError("inconsistent source invariant counts")

    # RESTART (unlike setval) is rolled back along with the inserted rows.
    for table, sequence in sequences.items():
        maximum = target.scalar(sa.select(sa.func.max(table.autoincrement_column)))
        if maximum is not None and maximum >= 1:
            target.exec_driver_sql(f"ALTER SEQUENCE {sequence} RESTART WITH {maximum + 1}")
