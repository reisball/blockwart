"""Private audit instance keys for the installed PostgreSQL graph only.

Never put bindings in publicly returned audit payloads. Deleted objects leave
their audit intact; a replacement cannot satisfy the instance join.
"""

import json
from collections.abc import Mapping

from sqlalchemy import Column, Connection, MetaData, String, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from blockwart.domain.activity import RELATIONSHIP_MUTATION_AUDIT_ACTIONS
from blockwart.domain.network_routes import PATH_RELATION_TYPES
from blockwart.models import AuditEvent, CatalogObject, ProjectRecord

# Do not change the 0.2 ORM mapping, Alembic source or copy/reconciliation columns.
GRAPH_AUDIT = AuditEvent.__table__.to_metadata(MetaData())
GRAPH_AUDIT.append_column(Column("object_instance_id", String(32)))
GRAPH_AUDIT.append_column(Column("peer_instance_ids", ARRAY(String(32))))
EDGE_ACTIONS = RELATIONSHIP_MUTATION_AUDIT_ACTIONS | {"seed_relationship_create"}


def graph_installed(session: Session) -> bool:
    if session.get_bind().dialect.name != "postgresql":
        return False
    # The offline install may use the same pool as a previous source read.
    # Cache only within this transaction, never on an engine or connection pool.
    connection = session.connection()
    transaction = session.get_nested_transaction() or session.get_transaction()
    previous, installed = session.info.get("graph_storage", (None, False))
    if previous is not transaction:
        installed = connection.scalar(text("SELECT to_regclass('graph_types') IS NOT NULL"))
        session.info["graph_storage"] = transaction, installed
    return installed


def legacy_binding(key, action, details, instances, owners):
    """Only original evidence counts. Never match an old event by public ID alone."""
    if not key or not isinstance(details, Mapping) or details.get("event") != action:
        return None
    version = details.get("version")
    if type(version) is not int:
        return None
    if action == "project_record_save":
        # The writer records the *record* version here, not an envelope version.
        record = details.get("record_id")
        owner = instances.get(f"project:{key}")
        if owner and version > 0 and isinstance(record, str) and owners.get(record) == owner:
            return owner, []
        return None
    recorded = details.get("path_instances")
    if (
        version != 1
        or action not in EDGE_ACTIONS
        or details.get("relation_type") not in PATH_RELATION_TYPES
        or not isinstance(recorded, Mapping)
    ):
        return None
    refs = (details.get("from_ref"), details.get("to_ref"))
    if not all(
        isinstance(ref, str) and ref in instances and recorded.get(ref) == instances[ref]
        for ref in refs
    ):
        return None
    for anchor, peer in (refs, refs[::-1]):
        if anchor.partition(":")[2] == key and anchor != peer:
            return instances[anchor], [instances[peer]]
    return None


def install_graph_history(conn: Connection) -> None:
    conn.exec_driver_sql(
        "ALTER TABLE audit_events ADD COLUMN object_instance_id varchar(32), "
        "ADD COLUMN peer_instance_ids varchar(32)[]"
    )
    instances = {
        f"{kind}:{key}": instance
        for kind, key, instance in conn.execute(
            select(CatalogObject.kind, CatalogObject.id, CatalogObject.instance_id)
        )
    }
    owners = dict(conn.execute(select(ProjectRecord.id, ProjectRecord.project_instance_id)).all())
    events = select(
        AuditEvent.id, AuditEvent.object_id, AuditEvent.action, AuditEvent.details_json
    ).where(AuditEvent.action.in_(EDGE_ACTIONS | {"project_record_save"}))
    update = text(
        "UPDATE audit_events SET object_instance_id=:anchor, peer_instance_ids=:peers WHERE id=:id"
    )
    with conn.execute(events.execution_options(yield_per=256)) as rows:
        for batch in rows.partitions():
            bindings = []
            for event_id, key, action, raw in batch:
                try:
                    details = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                binding = legacy_binding(key, action, details, instances, owners)
                if binding is not None:
                    anchor, peers = binding
                    bindings.append({"id": event_id, "anchor": anchor, "peers": peers})
            if bindings:
                conn.execute(update, bindings)
    conn.exec_driver_sql(
        "CREATE INDEX graph_audit_instance ON audit_events "
        "(object_instance_id, created_at, id) WHERE object_instance_id IS NOT NULL"
    )
