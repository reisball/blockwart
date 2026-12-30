"""Audit lifetimes, peer authorization and pagination on disposable PostgreSQL."""

import json
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import event as sql_event
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_activity_feed import _access
from test_graph_transactions import (
    _asset,
    _seed,
    graph_engine,  # noqa: F401
)
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.graph_storage import install_graph_storage
from blockwart.models import AuditEvent, CatalogObject, ProjectRecord, SafeOperation
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.activity import query_activity_page
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import delete_object, list_audit_events_for_object, upsert_object
from blockwart.services.command_support import refresh_write_context
from blockwart.services.commands import (
    create_object_relationship,
    delete_catalog_object,
    delete_object_relationship,
)
from blockwart.services.pagination import InvalidCursor
from blockwart.services.queries import query_catalog_detail
from blockwart.services.read_access import read_access_for_principal

pytestmark = PG_SKIP


def _event(session, key, action, **details):
    add_audit_event(session, object_id=key, action=action, actor="fixture", details=details)


def _events(session, key, access):
    return query_catalog_detail(session, key, access).audit_events


@pytest.mark.parametrize("anchor", ["source", "target"])
def test_peer_visibility_precedes_history_page_and_count(graph_engine, anchor):  # noqa: F811
    context = _seed(graph_engine, _asset("source"), _asset("target"))
    peer = "target" if anchor == "source" else "source"
    both = _access(readable={anchor, peer})
    stub = _access(readable={anchor}, discoverable={peer})
    edge = dict(
        object_id=anchor,
        from_ref="service:source",
        relation_type="depends_on",
        to_ref="service:target",
    )
    with Session(graph_engine, autoflush=False) as session, session.begin():
        _event(session, anchor, "update")
        create_object_relationship(session, context, **edge, expected_revision=1)
        _event(session, anchor, "comment_create")
        delete_object_relationship(session, context, **edge, expected_revision=2)
        assert [e["action"] for e in _events(session, anchor, both)] == [
            "relationship_delete",
            "comment_create",
            "relationship_create",
            "update",
        ]
        first = query_activity_page(session, both, include_total=True, limit=1)
        assert first.total == 4 and first.next_cursor
        with pytest.raises(InvalidCursor):
            query_activity_page(session, stub, cursor=first.next_cursor, limit=1)
        for access in (stub, _access(readable={anchor})):
            events = _events(session, anchor, access)
            assert [e["action"] for e in events] == ["comment_create", "update"]
            assert peer not in json.dumps(events)
            page = query_activity_page(session, access, include_total=True, limit=1)
            assert page.total == 2 and page.next_cursor
            assert page.items[0].event_type == "comment_create"
            last = query_activity_page(session, access, limit=1, cursor=page.next_cursor)
            assert last.items[0].event_type == "object_revision" and last.next_cursor is None
            empty = query_activity_page(
                session, access, event_type="relationship_mutation", include_total=True
            )
            assert empty.items == [] and empty.total == 0 and not empty.next_cursor

        assert delete_object(session, peer)
        upsert_object(session, _asset(peer), write_audit=False)
        global_read = read_access_for_principal(
            session, context.principal, materialize_global_permissions=False
        )
        for access in (both, global_read):
            page = query_activity_page(session, access, include_total=True)
            assert page.total == 2 and not page.next_cursor
            assert peer not in str(page.items)
        assert len(_events(session, anchor, both)) == 2


def test_delete_and_recreate_never_rebind_old_events(graph_engine):  # noqa: F811
    context = _seed(graph_engine)
    access = _access(readable={"item"})
    with Session(graph_engine, autoflush=False) as session, session.begin():
        upsert_object(session, _asset("item"))
        old_instance = session.get(CatalogObject, "item").instance_id
        _event(session, "item", "update", object_ref="service:item")
        context = refresh_write_context(session, context, object_id="item")
        delete_catalog_object(session, context, object_id="item", expected_revision=1)
        assert not list_audit_events_for_object(session, "item")
        upsert_object(session, _asset("item"))
        new_instance = session.get(CatalogObject, "item").instance_id
        assert old_instance != new_instance
        assert session.scalars(
            text("SELECT object_instance_id FROM audit_events ORDER BY id")
        ).all() == [old_instance] * 3 + [new_instance]
        assert [e["action"] for e in _events(session, "item", access)] == ["create"]
        page = query_activity_page(session, access, include_total=True, limit=1)
        assert page.total == 1 and not page.next_cursor


def test_only_verified_legacy_evidence_survives_install(migrated_pg_engine):  # noqa: F811
    project = CatalogObjectIn(
        id="p",
        kind="project",
        label="Project",
        data={
            "schema_version": 1,
            "category": "implementation",
            "project_status": "planned",
        },
    )
    _seed(migrated_pg_engine, _asset("a", "host"), _asset("b"), project)
    record = str(uuid4())
    with Session(migrated_pg_engine) as session, session.begin():
        session.add(
            ProjectRecord(
                id=record,
                project_instance_id=session.get(CatalogObject, "p").instance_id,
                kind="item",
                version=3,
                created_at=datetime.now(),
                updated_at=datetime.now(),
                data_json='{"title":"Test"}',
            )
        )
        _event(session, "p", "project_record_save", record_id=record, version=3)
        _event(session, "p", "project_record_save", record_id=str(uuid4()), version=1)
        _event(session, "a", "create", object_ref="host:a")
        edge = dict(from_ref="host:a", to_ref="service:b", relation_type="routes_via")
        _event(session, "a", "relationship_delete", **edge)
        session.add(
            AuditEvent(
                action="relationship_create",
                actor="fixture",
                object_id="a",
                summary="old",
                details_json=json.dumps(
                    dict(
                        edge,
                        event="relationship_create",
                        version=1,
                        path_instances={"host:a": "outdated"},
                    )
                ),
            )
        )
        session.flush()
        assert len(list_audit_events_for_object(session, "a")) == 3
        original = session.scalars(select(AuditEvent.details_json).order_by(AuditEvent.id)).all()
    with migrated_pg_engine.begin() as conn:
        install_graph_storage(conn)
    with Session(migrated_pg_engine) as session, session.begin():
        assert (
            session.scalars(select(AuditEvent.details_json).order_by(AuditEvent.id)).all()
            == original
        )
        access = _access(readable={"a", "b", "p"})
        (saved,) = _events(session, "p", access)
        assert saved["details"]["record_id"] == record and saved["details"]["version"] == 3
        (link,) = _events(session, "a", access)
        assert link["action"] == "relationship_delete" and "path_instances" not in link["details"]
        assert query_activity_page(session, access, include_total=True).total == 2
        assert query_activity_page(session, _access(readable={"a"}), include_total=True).total == 0
        assert delete_object(session, "b")
        upsert_object(session, _asset("b"), write_audit=False)
        assert not _events(session, "a", access)


def test_embedded_and_parent_links_require_every_participant(graph_engine):  # noqa: F811
    _seed(graph_engine, _asset("service"), _asset("parent", "host"), _asset("extra"))
    with Session(graph_engine) as session, session.begin():
        _event(
            session,
            "service",
            "create",
            parent_ref="host:parent",
            after={"data": {"dependencies": ["service:extra"]}},
        )
        for readable, expected in [
            ({"service"}, 0),
            ({"service", "parent"}, 0),
            ({"service", "extra"}, 0),
            ({"service", "parent", "extra"}, 1),
        ]:
            access = _access(readable=readable)
            assert len(_events(session, "service", access)) == expected
            assert query_activity_page(session, access, include_total=True).total == expected


def test_metadata_reader_never_receives_sensitive_history(graph_engine):  # noqa: F811
    with Session(graph_engine) as session, session.begin():
        session.add(
            CatalogObject(
                id="ref",
                kind="credential_reference",
                label="Metadata",
                status="active",
                data_json="{}",
            )
        )
        session.flush()
        _event(
            session,
            "ref",
            "update",
            object_ref="credential_reference:ref",
            changes=[
                {
                    "field": "reference.name",
                    "value_change": True,
                    "old": "private-old",
                    "new": "private-new",
                }
            ],
            after={"data": {"reference": {"name": "private-new"}}},
        )
        assert list_audit_events_for_object(session, "ref", policy=_access().policy) == []
        assert not query_activity_page(session, _access(), include_total=True).total
        access = _access(readable={"ref"})
        (event,) = _events(session, "ref", access)
        assert "private-" not in str(event)
        assert event["summary"] == "Changed reference"
        page = query_activity_page(session, access, include_total=True)
        assert page.total == 1 and page.items[0].summary == "Changed reference"
        assert "private-" not in str(page)


def test_late_operation_receipt_stays_with_its_source_instance(graph_engine):  # noqa: F811
    with Session(graph_engine, autoflush=False) as session, session.begin():
        session.add(
            CatalogObject(
                id="ref", kind="credential_reference", label="New", status="active", data_json="{}"
            )
        )
        session.flush()
        session.add(
            SafeOperation(
                id="operation",
                actor="fixture",
                channel="api",
                object_id="ref",
                instance_id="former",
                action="write",
                cas=0,
                state="intent",
            )
        )
        for state in ("intent", "succeeded"):
            _event(session, "ref", "credential_safe_write", operation_id="operation", state=state)
            session.flush()
        assert session.scalars(text("SELECT object_instance_id FROM audit_events")).all() == [
            "former",
            "former",
        ]
        assert not list_audit_events_for_object(session, "ref")


def test_feed_uses_bounded_page_not_per_event_lookups(graph_engine):  # noqa: F811
    _seed(graph_engine, _asset("a"), _asset("b"))
    with Session(graph_engine) as session, session.begin():
        for _ in range(52):
            _event(
                session,
                "a",
                "relationship_delete",
                from_ref="service:a",
                to_ref="service:b",
                relation_type="depends_on",
            )
    with Session(graph_engine) as session:
        queries = []
        sql_event.listen(
            session.connection(),
            "before_cursor_execute",
            lambda _c, _cursor, statement, *_: queries.append(statement),
        )
        page = query_activity_page(
            session, _access(readable={"a", "b"}), limit=50, include_total=True
        )
        assert page.total == 52 and len(page.items) == 50 and page.next_cursor
        # Schema marker + keyset page + object labels + metadata guard + bounded total.
        assert len(queries) <= 5
        assert sum(" LIMIT " in statement for statement in queries) == 2


def test_long_reference_keeps_full_private_peer_binding(graph_engine):  # noqa: F811
    from blockwart.schemas.catalog import CatalogObjectIn

    def guide(key, status="draft", **data):
        return CatalogObjectIn(
            id=key, kind="runbook", label=key,
            data={"runbook_status": status, "approval_required": False, **data},
        )

    peer = "replacement-" + "a" * 75
    with Session(graph_engine) as session, session.begin():
        upsert_object(session, guide("first"), write_audit=False)
        upsert_object(session, guide(peer), write_audit=False)
        upsert_object(session, guide("first", "superseded", superseded_by=f"runbook:{peer}"))
        assert not _events(session, "first", _access(readable={"first"}))
        events = _events(session, "first", _access(readable={"first", peer}))
        assert len(events) == 1
        assert peer not in repr(events)
