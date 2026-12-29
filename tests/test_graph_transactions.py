"""Atomic graph writes through the existing catalog commands on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.session import DatabaseTransactionError, transaction
from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.models import (
    AuditEvent,
    CatalogObject,
    IdempotencyRecord,
    ObjectGrant,
    ObjectRevisionClock,
    Relationship,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.access import create_object_grant
from blockwart.services.audit import load_audit_details
from blockwart.services.catalog import get_object, upsert_object
from blockwart.services.commands import (
    CommandAuthorizationDenied,
    CommandNotFound,
    CommandPreconditionFailed,
    WriteContext,
    create_child_object,
    create_object_relationship,
    delete_object_relationship,
    revision_etag,
)
from blockwart.services.identity import create_service_account
from blockwart.services.policy import policy_for_principal

pytestmark = PG_SKIP


@pytest.fixture
def graph_engine(migrated_pg_engine: Engine) -> Engine:  # noqa: F811
    from blockwart.db.graph_storage import install_graph_storage

    with migrated_pg_engine.begin() as conn:
        install_graph_storage(conn)
    return migrated_pg_engine


def _asset(key: str, kind: str = "service") -> CatalogObjectIn:
    return CatalogObjectIn(
        id=key,
        kind=kind,
        label=key,
        lifecycle="active",
        health="healthy",
        data={"schema_version": 1},
    )


def _seed(engine: Engine, *assets: CatalogObjectIn) -> WriteContext:
    with Session(engine) as session, transaction(session):
        actor = create_service_account(
            session,
            login="graph.writer",
            display_name="Graph writer",
            catalog_role=CatalogRole.CATALOG_OWNER,
        )
        for asset in assets:
            upsert_object(session, asset, write_audit=False)
        return WriteContext(
            principal=actor, policy=policy_for_principal(session, actor.id), channel="api"
        )


def _assert_revisions(session: Session, expected: dict[str, int]) -> None:
    assert dict(session.execute(select(CatalogObject.id, CatalogObject.revision)).all()) == expected
    clocks = select(ObjectRevisionClock.object_id, ObjectRevisionClock.revision)
    assert dict(session.execute(clocks).all()) == expected


def _assert_edge(session: Session, source: str, relation: str, target: str) -> None:
    edge = session.scalars(select(Relationship)).one()
    assert (edge.from_ref, edge.relation_type, edge.to_ref) == (source, relation, target)


def test_same_etag_allows_only_one_relationship_write(graph_engine: Engine):
    context = _seed(graph_engine, _asset("consumer"), _asset("left"), _asset("right"))
    ready = Barrier(2, timeout=10)

    def link(session: Session, peer: str, etag: str):
        return create_object_relationship(
            session,
            context,
            object_id="consumer",
            from_ref="service:consumer",
            relation_type="depends_on",
            to_ref=f"service:{peer}",
            expected_revision=etag,
        )

    def compete(peer: str):
        with Session(graph_engine, autoflush=False) as session:
            try:
                with transaction(session):
                    revision = session.get(CatalogObject, "consumer").revision
                    assert revision == 1
                    # Both transactions read the same revision before either command writes.
                    ready.wait()
                    result = link(session, peer, revision_etag(revision))
                    assert result.changed and result.etag == revision_etag(2)
            except CommandPreconditionFailed:
                return None
            return peer

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(compete, ("left", "right")))
    assert outcomes.count(None) == 1
    winner = next(peer for peer in outcomes if peer is not None)
    loser = "right" if winner == "left" else "left"

    with Session(graph_engine) as session, transaction(session):
        replay = link(session, winner, revision_etag(2))
        assert not replay.changed and replay.etag == revision_etag(2)

    with Session(graph_engine) as session:
        _assert_edge(session, "service:consumer", "depends_on", f"service:{winner}")
        _assert_revisions(session, {"consumer": 2, winner: 2, loser: 1})
        audit = session.scalars(select(AuditEvent)).one()
        assert (audit.object_id, audit.action) == ("consumer", "relationship_create")
        details = load_audit_details(audit)
        assert (details["old_revision"], details["new_revision"]) == (1, 2)
        assert details["to_ref"] == f"service:{winner}"
        assert details["affected_revisions"] == {winner: 2}


def test_child_audit_failure_rolls_back_and_same_key_can_retry(graph_engine: Engine):
    context = _seed(graph_engine, _asset("parent", "host"))

    def create(session: Session):
        return create_child_object(
            session,
            context,
            parent_id="parent",
            payload=_asset("child"),
            idempotency_key="graph-atomic-child-retry",
            idempotency_ttl_seconds=3600,
        )

    # Reject the late audit insert after the edge, grant and revisions have flushed.
    # PostgreSQL rolls back this test-only constraint along with the command.
    with pytest.raises(DatabaseTransactionError) as error, Session(graph_engine) as session:
        with transaction(session):
            session.execute(
                text(
                    "ALTER TABLE audit_events ADD CONSTRAINT reject_child_audit "
                    "CHECK (object_id <> 'child')"
                )
            )
            create(session)
    assert isinstance(error.value.__cause__, IntegrityError)
    assert error.value.__cause__.orig.diag.constraint_name == "reject_child_audit"

    with Session(graph_engine) as session:
        _assert_revisions(session, {"parent": 1})
        for model in (Relationship, ObjectGrant, AuditEvent, IdempotencyRecord):
            assert session.scalar(select(model)) is None

    with Session(graph_engine) as session, transaction(session):
        created = create(session)
        assert created.changed and not created.replayed
        assert created.etag == revision_etag(1)
    with Session(graph_engine) as session, transaction(session):
        replay = create(session)
        assert replay.replayed and replay.etag == created.etag
        assert replay.catalog_object.id == created.catalog_object.id == "child"

    with Session(graph_engine) as session:
        _assert_revisions(session, {"parent": 2, "child": 1})
        _assert_edge(session, "host:parent", "hosts", "service:child")
        grant = session.scalars(select(ObjectGrant)).one()
        assert (grant.object_id, grant.principal_id) == ("child", context.principal.id)
        assert (grant.role, grant.scope) == (Role.OWNER, GrantScope.SELF)
        assert session.scalars(select(IdempotencyRecord.resource_id)).one() == "child"
        audit = session.scalars(select(AuditEvent)).one()
        assert (audit.object_id, audit.action) == ("child", "create")
        details = load_audit_details(audit)
        assert (details["old_revision"], details["new_revision"]) == (0, 1)
        assert details["affected_revisions"] == {"parent": 2}


@pytest.mark.parametrize("anchor,unassigned", [("child", True), ("parent", True), ("child", False)])
def test_assignment_advances_each_endpoint_once(graph_engine: Engine, anchor, unassigned):
    child = _asset("child")
    if unassigned:
        child.data["placement"] = {"state": "unassigned", "reason": "Not yet placed"}
    context = _seed(graph_engine, _asset("parent", "host"), child)
    edge = dict(
        object_id=anchor, from_ref="host:parent", relation_type="hosts", to_ref="service:child"
    )
    with Session(graph_engine) as session, transaction(session):
        result = create_object_relationship(
            session, context, **edge, expected_revision=revision_etag(1)
        )
    with Session(graph_engine) as session:
        stored = get_object(session, anchor)
        assert result.revision == stored.revision == 2
        assert result.etag == revision_etag(stored.revision)
        _assert_revisions(session, {"parent": 2, "child": 2})
        assigned = get_object(session, "child")
        assert assigned.placement_state == "assigned" and "placement" not in assigned.data
        event = session.scalars(select(AuditEvent)).one()
        assert event.action == "relationship_create" and event.object_id == anchor
        details = load_audit_details(event)
        assert (details["old_revision"], details["new_revision"]) == (1, 2)
        assert details["affected_revisions"] == {"parent" if anchor == "child" else "child": 2}
        if unassigned:
            (change,) = details["changes"]
            assert (change["field"], change["before"], change["after"]) == (
                "placement.state",
                "unassigned",
                "assigned",
            )
        else:
            assert details["changes"] == []
    with Session(graph_engine) as session, pytest.raises(CommandPreconditionFailed):
        create_object_relationship(session, context, **edge, expected_revision=revision_etag(1))
    with Session(graph_engine) as session, pytest.raises(CommandPreconditionFailed):
        delete_object_relationship(session, context, **edge, expected_revision=revision_etag(1))
    with Session(graph_engine) as session, transaction(session):
        deleted = delete_object_relationship(
            session, context, **edge, expected_revision=result.etag
        )
        assert deleted.changed and deleted.etag == revision_etag(3)
    with Session(graph_engine) as session:
        _assert_revisions(session, {"parent": 3, "child": 3})
        assert len(session.scalars(select(AuditEvent)).all()) == 2


def test_new_child_with_explicit_unassigned_state_is_created_assigned(graph_engine: Engine):
    context = _seed(graph_engine, _asset("parent", "host"))
    child = _asset("child")
    child.data["placement"] = {"state": "unassigned"}
    kwargs = dict(
        parent_id="parent",
        payload=child,
        idempotency_key="assign-on-creation",
        idempotency_ttl_seconds=3600,
    )
    with Session(graph_engine) as session, transaction(session):
        created = create_child_object(session, context, **kwargs)
    with Session(graph_engine) as session, transaction(session):
        _assert_revisions(session, {"parent": 2, "child": 1})
        stored = get_object(session, "child")
        assert created.etag == revision_etag(stored.revision)
        assert created.catalog_object.placement_state == stored.placement_state == "assigned"
        assert "placement" not in stored.data and "placement" not in created.catalog_object.data
        replay = create_child_object(session, context, **kwargs)
        assert replay.replayed and replay.etag == created.etag
        details = load_audit_details(session.scalars(select(AuditEvent)).one())
        assert (details["old_revision"], details["new_revision"]) == (0, 1)
        assert details["affected_revisions"] == {"parent": 2}
        assert "placement" not in details["after"]["data"]


@pytest.mark.parametrize("raw", ['{"broken":"private-marker"', '{"unknown":"private-marker"}'])
def test_delete_by_triplet_ignores_invalid_metadata(legacy_database, raw):
    engine = legacy_database.engine
    owner = _seed(engine, _asset("parent", "host"), _asset("child"), _asset("other"))
    edge = dict(from_ref="host:parent", relation_type="hosts", to_ref="service:child")
    with Session(engine) as session, transaction(session):
        actor = create_service_account(session, login="editor", display_name="Editor")
        for key in ("parent", "child"):
            create_object_grant(
                session,
                principal_id=actor.id,
                object_id=key,
                role=Role.EDITOR,
                scope=GrantScope.SELF,
            )
        session.add(Relationship(**edge, metadata_json=raw))
        session.add(Relationship(**{**edge, "relation_type": "related_to"}))
        editor = WriteContext(
            principal=actor, policy=policy_for_principal(session, actor.id), channel="api"
        )
    with Session(engine) as session:
        before = dict(session.execute(select(CatalogObject.id, CatalogObject.revision)).all())
    args = dict(object_id="child", expected_revision=before["child"], **edge)
    for context, changes, error in (
        (
            owner,
            {
                "to_ref": "service:other",
                "object_id": "parent",
                "expected_revision": before["parent"],
            },
            CommandNotFound,
        ),
        (owner, {"expected_revision": before["child"] + 1}, CommandPreconditionFailed),
        (editor, {}, CommandAuthorizationDenied),
    ):
        with Session(engine) as session, pytest.raises(error):
            delete_object_relationship(session, context, **{**args, **changes})
    with Session(engine) as session, transaction(session):
        _assert_revisions(session, before)
        result = delete_object_relationship(session, owner, **args)
        assert result.changed and result.metadata == {}
        assert result.etag == revision_etag(before["child"] + 1)
    with Session(engine) as session:
        _assert_edge(session, "host:parent", "related_to", "service:child")
        _assert_revisions(
            session,
            {
                **before,
                "parent": before["parent"] + 1,
                "child": before["child"] + 1,
            },
        )
        event = session.scalars(
            select(AuditEvent).where(AuditEvent.action == "relationship_delete")
        ).one()
        assert "private-marker" not in event.details_json
        details = load_audit_details(event)
        assert details["before"]["metadata"] == details["metadata"] == {}
        assert details["metadata_invalid"] is True
        assert details["new_revision"] == before["child"] + 1
        assert details["affected_revisions"] == {"parent": before["parent"] + 1}
