"""Private audit instance keys for the installed PostgreSQL graph only.

Never put bindings in publicly returned audit payloads. Deleted objects leave
their audit intact; a replacement cannot satisfy the instance join.
"""

import json
from collections import defaultdict
from collections.abc import Mapping

from sqlalchemy import Column, Connection, MetaData, String, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from blockwart.domain.activity import RELATIONSHIP_MUTATION_AUDIT_ACTIONS
from blockwart.domain.network_routes import PATH_RELATION_TYPES
from blockwart.models import AuditEvent, CatalogObject, ObjectComment, ProjectRecord, SafeOperation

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


_SAFE_MUTATIONS = {"write", "restore", "delete", "undelete"}
_SAFE_ACTIONS = {"credential_safe_" + name for name in _SAFE_MUTATIONS | {"reconcile"}}
_SAFE_STATES = {
    "intent",
    "dispatched",
    "succeeded",
    "conflict",
    "failed",
    "reconciled",
    "claim_lost",
    "payload_mismatch",
    "pending",
    "uncertain",
    "unavailable",
    "rejected",
}


def _receipt_bindings(conn, comments, operations):
    """Check only the immutable metadata needed for this batch, never comment bodies."""
    if comments:
        c = ObjectComment
        query = (
            select(
                c.id,
                c.object_id,
                c.object_instance_id,
                c.object_created_at,
                CatalogObject.created_at,
                c.author_principal_id,
                c.origin,
                c.project_chronology_kind,
            )
            .join(CatalogObject, CatalogObject.id == c.object_id)
            .where(
                c.id.in_(comments),
                c.object_instance_id == CatalogObject.instance_id,
                c.format == "markdown",
                c.origin != "legacy",
            )
        )
        for row in conn.execute(query):
            # Compare decoded timestamps: SQLite may omit zero fractional seconds.
            if row.object_created_at != row.created_at:
                continue
            for event, details in comments[row.id]:
                if (
                    event.object_id == row.object_id
                    and event.actor == row.author_principal_id == details.get("principal_id")
                    and row.origin == details.get("channel")
                    and row.project_chronology_kind == details.get("project_chronology_kind")
                    and details.keys()
                    <= {
                        "event",
                        "version",
                        "comment_id",
                        "channel",
                        "principal_id",
                        "request_id",
                        "new_revision",
                        "project_chronology_kind",
                    }
                    and isinstance(details.get("request_id"), str | None)
                    and type(details.get("new_revision")) is int
                    and details["new_revision"] > 0
                ):
                    yield {"id": event.id, "anchor": row.object_instance_id, "peers": []}
    if operations:
        op = SafeOperation
        query = (
            select(op.id, op.object_id, op.instance_id, op.actor, op.channel, op.action)
            .join(CatalogObject, CatalogObject.id == op.object_id)
            .where(
                op.id.in_(operations),
                op.instance_id == CatalogObject.instance_id,
                CatalogObject.kind == "credential_reference",
                op.action.in_(_SAFE_MUTATIONS),
            )
        )
        for row in conn.execute(query):
            for event, details in operations[row.id]:
                # Reconciliation references the original mutation. Its current state
                # does not replace earlier intent, dispatch or completion receipts.
                if (
                    event.object_id == row.object_id
                    and event.actor == row.actor
                    and row.channel == details.get("channel")
                    and event.action
                    in {"credential_safe_" + row.action, "credential_safe_reconcile"}
                    and details.keys() == {"event", "version", "operation_id", "channel", "state"}
                    and isinstance(details["state"], str)
                    and details["state"] in _SAFE_STATES
                ):
                    yield {"id": event.id, "anchor": row.instance_id, "peers": []}


def _legacy_binding_batches(conn: Connection):
    instances = {
        f"{kind}:{key}": instance
        for kind, key, instance in conn.execute(
            select(CatalogObject.kind, CatalogObject.id, CatalogObject.instance_id)
        )
    }
    owners = dict(conn.execute(select(ProjectRecord.id, ProjectRecord.project_instance_id)).all())
    actions = EDGE_ACTIONS | _SAFE_ACTIONS | {"project_record_save", "comment_create"}
    events = select(
        AuditEvent.id,
        AuditEvent.object_id,
        AuditEvent.action,
        AuditEvent.actor,
        AuditEvent.details_json,
    ).where(AuditEvent.action.in_(actions))
    with conn.execute(events.execution_options(yield_per=256)) as rows:
        for batch in rows.partitions():
            bindings = []
            comments, operations = defaultdict(list), defaultdict(list)
            for event in batch:
                try:
                    details = json.loads(event.details_json)
                except (TypeError, ValueError):
                    continue
                if event.action == "comment_create" or event.action in _SAFE_ACTIONS:
                    if (
                        not event.object_id
                        or not isinstance(details, dict)
                        or details.get("event") != event.action
                        or type(details.get("version")) is not int
                        or details["version"] != 1
                    ):
                        continue
                    if event.action == "comment_create":
                        group, key = comments, details.get("comment_id")
                    else:
                        group, key = operations, details.get("operation_id")
                    if isinstance(key, str) and key and key.isprintable():
                        group[key].append((event, details))
                    continue
                binding = legacy_binding(event.object_id, event.action, details, instances, owners)
                if binding is not None:
                    anchor, peers = binding
                    bindings.append({"id": event.id, "anchor": anchor, "peers": peers})
            bindings.extend(_receipt_bindings(conn, comments, operations))
            if bindings:
                yield bindings


def count_unbound_audit(conn: Connection) -> int:
    """Use exactly the installer’s evidence rules on a 0034 source, backup or target."""
    total = conn.scalar(select(func.count()).select_from(AuditEvent))
    return total - sum(len(batch) for batch in _legacy_binding_batches(conn))


def audit_bindings_match(source: Connection, target: Connection) -> bool:
    """Check installed private keys against the frozen evidence, in installer-sized batches."""
    audit = GRAPH_AUDIT.c
    matched = 0
    for batch in _legacy_binding_batches(source):
        expected = {b["id"]: (b["anchor"], b["peers"]) for b in batch}
        query = select(audit.id, audit.object_instance_id, audit.peer_instance_ids).where(
            audit.id.in_(expected)
        )
        if {key: (anchor, peers) for key, anchor, peers in target.execute(query)} != expected:
            return False
        matched += len(expected)
    # Every expected event matched by ID. All other events must be NULL in both
    # columns; even an empty array would imply a known peer list.
    assigned = audit.object_instance_id.is_not(None) | audit.peer_instance_ids.is_not(None)
    return target.scalar(select(func.count()).select_from(GRAPH_AUDIT).where(assigned)) == matched


def install_graph_history(conn: Connection) -> None:
    conn.exec_driver_sql(
        "ALTER TABLE audit_events ADD COLUMN object_instance_id varchar(32), "
        "ADD COLUMN peer_instance_ids varchar(32)[]"
    )
    update = text(
        "UPDATE audit_events SET object_instance_id=:anchor, peer_instance_ids=:peers WHERE id=:id"
    )
    for bindings in _legacy_binding_batches(conn):
        conn.execute(update, bindings)
    conn.exec_driver_sql(
        "CREATE INDEX graph_audit_instance ON audit_events "
        "(object_instance_id, created_at, id) WHERE object_instance_id IS NOT NULL"
    )
