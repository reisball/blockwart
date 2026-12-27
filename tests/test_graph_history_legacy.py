"""Only genuine, current 0034 comment and operation receipts justify graph history."""

import json
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session
from test_graph_transactions import _asset, _seed
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db import graph_history
from blockwart.db.graph_storage import install_graph_storage
from blockwart.models import AuditEvent, CatalogObject, ObjectComment, SafeOperation
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import list_audit_events_for_object
from blockwart.services.comments import add_object_comment

pytestmark = PG_SKIP


def _check(engine, key, expected):
    with engine.begin() as conn:
        original = conn.execute(select(AuditEvent.id, AuditEvent.details_json)).all()
        assert graph_history.count_unbound_audit(conn) == len(original) - expected
        install_graph_storage(conn)
        audit = graph_history.GRAPH_AUDIT.c
        rows = conn.execute(
            select(
                audit.id, audit.details_json, audit.object_instance_id, audit.peer_instance_ids
            ).order_by(audit.id)
        ).all()
        assert [(row.id, row.details_json) for row in rows] == sorted(original)
        instance = conn.scalar(select(CatalogObject.instance_id).where(CatalogObject.id == key))
        assert [(r.object_instance_id, r.peer_instance_ids) for r in rows] == (
            [(instance, [])] * expected + [(None, None)] * (len(original) - expected)
        )
        assert graph_history.count_unbound_audit(conn) == len(original) - expected
    with Session(engine) as session:
        events = list_audit_events_for_object(session, key)
        assert len(events) == expected
        assert "private-fixture" not in str(events)


def test_comment_receipt_requires_genuine_current_object_triple(migrated_pg_engine):  # noqa: F811
    context = _seed(migrated_pg_engine, _asset("a"), _asset("b"))
    context = replace(context, principal=replace(context.principal, service_token_audience="api"))
    with Session(migrated_pg_engine) as session, session.begin():
        add_object_comment(
            session,
            context,
            object_id="a",
            body="private-fixture",
            idempotency_key="receipt-fixture-429",
            idempotency_ttl_seconds=900,
        )
        event = session.scalars(select(AuditEvent)).one()
        details = json.loads(event.details_json)
        current = session.get(ObjectComment, details["comment_id"])

        def other(**changes):
            fields = {
                c.name: getattr(current, c.name)
                for c in ObjectComment.__table__.columns
                if c.name != "id"
            }
            row = ObjectComment(id=str(uuid4()), **(fields | changes))
            session.add(row)
            return row.id

        for changes in (
            {"comment_id": other(object_instance_id=uuid4().hex)},
            {
                "comment_id": other(
                    object_created_at=current.object_created_at + timedelta(seconds=1)
                )
            },
            {"comment_id": other(object_id="b")},
            {
                "comment_id": other(
                    origin="legacy",
                    format="plain_text",
                    author_principal_id=None,
                    author_login=None,
                    author_display_name=None,
                    author_principal_type=None,
                )
            },
            {"comment_id": str(uuid4())},
            {"comment_id": []},
            {"channel": "ui"},
            {"principal_id": "other"},
            {"event": "update"},
            {"version": True},
            {"body": "private-fixture"},
        ):
            add_audit_event(
                session,
                object_id="a",
                actor=event.actor,
                action="comment_create",
                details=details | changes,
            )
    _check(migrated_pg_engine, "a", 1)


def test_safe_receipts_require_matching_mutation_custody(migrated_pg_engine):  # noqa: F811
    with Session(migrated_pg_engine) as session, session.begin():
        ref = CatalogObject(
            id="ref", kind="credential_reference", label="Metadata", status="active", data_json="{}"
        )
        session.add(ref)
        session.flush()

        def operation(**changes):
            values = dict(
                actor="writer",
                channel="api",
                object_id="ref",
                instance_id=ref.instance_id,
                action="write",
                cas=0,
                state="succeeded",
            )
            row = SafeOperation(id=uuid4().hex + uuid4().hex, **(values | changes))
            session.add(row)
            return row.id

        op = operation()

        def receipt(action="write", key="ref", **changes):
            details = dict(operation_id=op, state="succeeded", channel="api")
            add_audit_event(
                session,
                object_id=key,
                actor="writer",
                action="credential_safe_" + action,
                details=details | changes,
            )

        receipt(state="intent")
        receipt()
        receipt("reconcile", state="reconciled")
        receipt(operation_id=operation(instance_id=uuid4().hex))
        receipt(operation_id=operation(object_id="another"))
        receipt(operation_id=operation(actor="another"))
        receipt(channel="mcp")
        receipt("delete")
        receipt("read")
        receipt("history")
        receipt(operation_id="missing")
        receipt(operation_id={})
        receipt(key=None, state="denied")
        receipt(version=2)
        receipt(fields={"value": "private-fixture"})
    _check(migrated_pg_engine, "ref", 3)
