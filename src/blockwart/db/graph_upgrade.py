"""Offline transition for the first installed PostgreSQL registry at 0034.

Do not infer a replacement for a retired catalog object. Domain content and
authorization must already be reconciled with the old writer. This step only
repins surviving data, in the same transaction as the rest of the upgrade.
"""

import hashlib
import json

from sqlalchemy import Connection, text

from blockwart.db.graph_preflight import validate_input
from blockwart.db.graph_storage import CATALOG_LINKS_SQL, check_graph_types, insert_graph_types
from blockwart.db.graph_types import REGISTRY_VERSION

# Fingerprint of the *entire* previous registry (including read-only pins).
# Do not accept custom definitions, additional versions or an incomplete set.
_V1_DIGEST = "74a33700da7001691f2ef8d64583ea1c44e6009ab834bdf7bdcba5882960a989"
_PINS = (
    ("catalog_objects", "graph_node_pin"),
    ("relationships", "graph_bind_edge"),
    ("project_records", "graph_record_identity"),
)


class RetiredDataError(ValueError):
    """The operator must transfer the affected content on the previous build."""


def _check_v1(conn: Connection) -> None:
    rows = conn.execute(
        text("SELECT domain,name,type_key,version,definition FROM graph_types")
    ).mappings()
    payload = json.dumps(
        sorted(map(dict, rows), key=lambda row: row["type_key"]),
        sort_keys=True,
        separators=(",", ":"),
    )
    if hashlib.sha256(payload.encode()).hexdigest() != _V1_DIGEST:
        raise ValueError("unrecognized previous graph declarations")
    for table, trigger in (*_PINS, ("graph_types", "graph_types_immutable")):
        enabled = conn.scalar(
            text(
                "SELECT tgenabled FROM pg_trigger "
                "WHERE tgrelid=to_regclass(:table) AND tgname=:trigger"
            ),
            {"table": table, "trigger": trigger},
        )
        if enabled != "O":
            raise ValueError("missing or disabled graph guard")

    if conn.scalar(text("""
        SELECT EXISTS (
            SELECT FROM catalog_objects
              WHERE kind = 'decision' OR graph_properties ? 'related_decisions'
            UNION ALL
            SELECT FROM project_records AS r
              JOIN catalog_objects AS owner ON r.project_instance_id=owner.instance_id
              WHERE EXISTS (
                SELECT FROM jsonb_array_elements_text(r.graph_properties->'related_objects') link
                WHERE link LIKE 'decision:%'
              )
        )
    """)):
        raise RetiredDataError
    validate_input(conn)


def upgrade_graph_registry(conn: Connection) -> None:
    """Replace a known, clean v1 registry only. No catalog data is discarded."""
    if not conn.in_transaction() or conn.dialect.name != "postgresql":
        raise ValueError("expected a PostgreSQL upgrade transaction")
    if not conn.scalar(text("SELECT EXISTS (SELECT FROM graph_types WHERE version=1)")):
        check_graph_types(conn)
        return
    conn.exec_driver_sql(
        "LOCK TABLE alembic_version, catalog_objects, relationships, project_records, "
        "project_record_versions, graph_types IN ACCESS EXCLUSIVE MODE"
    )
    _check_v1(conn)
    insert_graph_types(conn)
    # Suspend only the named pin guards during the explicit conversion. The
    # foreign keys remain enforced; revision clocks ignore a pin-only change.
    for table, trigger in _PINS:
        conn.exec_driver_sql(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")
        conn.exec_driver_sql(
            f"ALTER TABLE {table} ALTER COLUMN graph_version SET DEFAULT {REGISTRY_VERSION}"
        )
        conn.exec_driver_sql(f"UPDATE {table} SET graph_version={REGISTRY_VERSION}")
        conn.exec_driver_sql(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")

    conn.exec_driver_sql("ALTER TABLE graph_types DISABLE TRIGGER graph_types_immutable")
    conn.exec_driver_sql("DELETE FROM graph_types WHERE version=1")
    conn.exec_driver_sql("ALTER TABLE graph_types ENABLE TRIGGER graph_types_immutable")
    conn.exec_driver_sql(CATALOG_LINKS_SQL.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"))
    conn.exec_driver_sql("REINDEX INDEX graph_catalog_backlinks")
    check_graph_types(conn)
