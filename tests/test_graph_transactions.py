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
from blockwart.services.audit import load_audit_details
from blockwart.services.catalog import upsert_object
from blockwart.services.commands import (
    CommandPreconditionFailed,
    WriteContext,
    create_child_object,
    create_object_relationship,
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
