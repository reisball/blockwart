"""Cross-database service budgets for #359 and #360. No elapsed time assertions."""

import json
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

import pytest
from benchmarks.catalog import _seed
from read_cost import measure_reads
from sqlalchemy import insert, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from synthetic_projection_catalog import SyntheticCatalog, synthetic_read_access
from test_project_records import (  # noqa: F401
    alembic_session_factory,
    migrated_pg_engine,
    pg_database_name,
)

from blockwart.db.graph_history import GRAPH_AUDIT
from blockwart.domain.auth import GrantScope, Role
from blockwart.domain.search import SearchQuery
from blockwart.models import (
    CatalogObject,
    ObjectGrant,
    Principal,
    ProjectRecord,
    Relationship,
    ServiceObservation,
    ServiceReleaseObservation,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.schemas.project_workspace import ProjectItemIn
from blockwart.services import agent
from blockwart.services.agent import (
    query_agent_context_page,
    query_agent_object_contexts,
    query_agent_objects_page,
)
from blockwart.services.audit import load_audit_details
from blockwart.services.commands import WriteContext, create_catalog_root, update_catalog_object
from blockwart.services.identity import create_service_account
from blockwart.services.policy import policy_for_principal
from blockwart.services.project_snapshot import ProjectSnapshot
from blockwart.services.project_workspace import list_records, read_project
from blockwart.services.queries import get_catalog_object, query_catalog_detail
from blockwart.services.read_access import read_access_for_principal
from blockwart.services.v1 import query_audit_page, query_relationship_page
from blockwart.ui.project_workspace import _hierarchy


def test_workspace_budget_across_page_boundaries(alembic_session_factory):  # noqa: F811
    factory = alembic_session_factory
    access = synthetic_read_access(SyntheticCatalog((), (), (), (), (), ("work",)))
    now = datetime(2026, 1, 1)
    with factory.begin() as session:
        session.add(CatalogObject(id="work", instance_id="a" * 32, kind="project", label="Work"))
    previous = 0
    counts = []
    for size in (10, 300):
        with factory.begin() as session:
            session.execute(
                insert(ProjectRecord),
                [
                    dict(
                        id=f"task-{i:04}",
                        project_instance_id="a" * 32,
                        kind="item",
                        data_json=ProjectItemIn(
                            kind="item", title=f"Task {i}", parent_id="task-0000" if i else None
                        ).model_dump_json(exclude_none=True),
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                    for i in range(previous, size)
                ],
            )
        previous = size
        with factory() as session, measure_reads(session) as page_cost:
            page = list_records(session, access, object_id="work", kind="item", limit=1)
        assert page.total == size and page.next_cursor
        assert [row.id for row in page.items] == ["task-0000"]
        page_cost.check(selects=3, CatalogObject=1, ProjectRecord=size)
        counts.append(page_cost.selects)
        with factory() as session, measure_reads(session) as tree_cost:
            project = read_project(session, access, "work")
            snapshot = ProjectSnapshot(session, project.instance_id)
            tree = _hierarchy(snapshot.selection("item"), {"task-0000"})
            assert len(tree) == 1 and len(tree[0]["children"]) == size - 1
            assert tree[0]["children"][-1]["filtered"]
            assert snapshot.selection("repository") == snapshot.selection("page") == []
        tree_cost.check(selects=3, CatalogObject=1, ProjectRecord=size)
    assert counts[0] == counts[1]


def _hosts(session, ids):
    session.execute(
        insert(CatalogObject),
        [
            dict(
                id=key,
                label=key,
                kind="host",
                status="active",
                lifecycle="active",
                health="healthy",
                data_json='{"schema_version":1}',
            )
            for key in ids
        ],
    )


def test_fixed_catalog_neighborhood_and_permissions(alembic_session_factory):  # noqa: F811
    factory = alembic_session_factory
    ids = ("a-hidden", "b-root", "c-stub", "d-peer")
    with factory.begin() as session:
        _hosts(session, ids)
        session.add(
            Relationship(from_ref="host:b-root", relation_type="related_to", to_ref="host:d-peer")
        )
    for size in (0, 5000):
        more = tuple(f"z-{i:05}" for i in range(size))
        if more:
            with factory.begin() as session:
                _hosts(session, more)
                session.execute(
                    insert(Relationship),
                    [
                        dict(
                            from_ref=f"host:{first}",
                            relation_type="related_to",
                            to_ref=f"host:{second}",
                        )
                        for first, second in zip(more[::2], more[1::2], strict=True)
                    ],
                )
        access = synthetic_read_access(
            SyntheticCatalog(ids + more, (), (), (), (), ()),
            stub_ids=frozenset({"c-stub"}),
            concealed_ids=frozenset({"a-hidden"}),
        )
        with factory() as session, measure_reads(session) as batch:
            result = query_agent_object_contexts(
                session, access, ["b-root", "a-hidden", "missing", "b-root", "c-stub"]
            )
        assert [item.visibility for item in result.items] == [
            "detail",
            "concealed",
            "concealed",
            "stub",
        ]
        assert [edge.to_ref for edge in result.items[0].relationships] == ["host:d-peer"]
        batch.check(selects=3, CatalogObject=3, Relationship=1)
        for direction in ("asc", "desc"):
            expected = sorted(ids[1:] + more, reverse=direction == "desc")
            cursor = None
            for key in expected[:2]:
                with factory() as session, measure_reads(session) as cost:
                    page = query_agent_objects_page(
                        session,
                        access,
                        direction=direction,
                        limit=1,
                        cursor=cursor,
                        include_total=True,
                    )
                assert page.total == len(expected)
                assert [item.id for item in page.items] == [key]
                assert page.items[0].visibility == ("stub" if key == "c-stub" else "detail")
                cost.check(selects=4, CatalogObject=1, Relationship=0)
                cursor = page.next_cursor
                assert cursor


def _observed_services(session, ids):
    session.execute(
        insert(CatalogObject),
        [
            dict(
                id=key, instance_id=key, label=key, kind="service", status="active",
                lifecycle="active", health="healthy", data_json='{"schema_version":1}',
            )
            for key in ids
        ],
    )
    session.execute(
        insert(ServiceObservation),
        [dict(object_id=key, object_instance_id=key, provider="builtin_http") for key in ids],
    )
    session.execute(
        insert(ServiceReleaseObservation),
        [
            dict(
                object_id=key, object_instance_id=key,
                provider="github_releases", target_key="a" * 64,
            )
            for key in ids
        ],
    )


@pytest.mark.parametrize("query_page", [query_agent_objects_page, query_agent_context_page])
def test_exact_ref_loads_only_the_target_neighborhood(
    alembic_session_factory, query_page,  # noqa: F811
):
    factory = alembic_session_factory
    context = query_page is query_agent_context_page
    with factory.begin() as session:
        _hosts(session, ["root"])
        _observed_services(session, ["target", "peer"])
        session.add_all([
            Relationship(from_ref="host:root", relation_type="hosts", to_ref="service:target"),
            Relationship(
                from_ref="service:target", relation_type="depends_on", to_ref="service:peer",
            ),
        ])
    for size in (0, 250):
        more = tuple(f"unrelated-{i:04}" for i in range(size))
        if more:
            with factory.begin() as session:
                _observed_services(session, more)
                session.execute(insert(Relationship), [
                    dict(from_ref=f"service:{a}", relation_type="depends_on", to_ref=f"service:{b}")
                    for a, b in zip(more[::2], more[1::2], strict=True)
                ])
        access = synthetic_read_access(
            SyntheticCatalog(("root",), (), ("target", "peer", *more), (), (), ())
        )
        for term, hit in (
            ("  SERVICE:Ｔarget  ", True), ("TARGET", True), ("host:target", False),
            ("missing", False), ("targ", False), ("  ", False),
        ):
            with (
                factory() as session,
                measure_reads(session) as cost,
                patch.object(
                    agent, "read_catalog_record_data", wraps=agent.read_catalog_record_data,
                ) as documents,
                patch.object(
                    agent, "load_observation_index", wraps=agent.load_observation_index,
                ) as health,
                patch.object(
                    agent, "load_release_observation_index",
                    wraps=agent.load_release_observation_index,
                ) as release,
            ):
                page = query_page(
                    session, access, include_total=True,
                    search=SearchQuery(query=term, match="exact_ref", parent="host:root"),
                )
            assert page.total == int(hit)
            assert [item.id for item in page.items] == (["target"] if hit else [])
            if context and hit:
                assert page.items[0].dependencies["upstream"] == ["service:peer"]
            budget = int(hit)
            cost.check(
                selects=6,
                CatalogObject=(2 + int(context)) * budget,
                Relationship=(1 + int(context)) * budget,
                ServiceObservation=budget,
                ServiceReleaseObservation=budget,
            )
            assert documents.call_count <= 20 * budget
            assert {call.args[0].id for call in documents.call_args_list} <= (
                {"target", "root"} if hit else set()
            )
            for loader in (health, release):
                ids = [key for call in loader.call_args_list for key in call.kwargs["object_ids"]]
                assert ids == (["target"] if hit else [])


def test_audit_page_does_not_probe_history_for_ordinary_updates(alembic_database):
    engine = alembic_database.engine
    actors = _seed(engine, 300)
    key = "s0000-0"
    with Session(engine) as session:
        access = read_access_for_principal(session, actors["restricted"])
        row = session.get(CatalogObject, key)
        update_catalog_object(
            session,
            WriteContext.from_read_access(access, channel="api"),
            object_id=key,
            expected_revision=row.revision,
            payload=CatalogObjectIn(
                id=key, kind=row.kind, label="Renamed", status=row.status,
                lifecycle=row.lifecycle, health=row.health, data=json.loads(row.data_json),
            ),
        )
        expected = query_catalog_detail(session, key, access).audit_events[0]
        assert expected["details"]["before"]["label"] == key
        assert expected["details"]["after"]["label"] == "Renamed"
        with measure_reads(session) as cost:
            page = query_audit_page(
                session, key, access, limit=1, cursor=None, direction="desc", include_total=False,
            )
        assert page.items == [expected] and page.next_cursor
        # The graph storage check is cached for this transaction: kind and page only.
        cost.check(selects=2, AuditEvent=2)


@pytest.mark.parametrize("size", [10, 300])
def test_reference_creation_skips_unrelated_responsibility_documents(alembic_database, size):
    engine = alembic_database.engine
    owner = _seed(engine, size)["broad"]
    with Session(engine) as session:
        session.execute(insert(ObjectGrant), [
            dict(principal_id=owner.id, object_id=f"h{i:04}", scope=GrantScope.RESPONSIBILITY,
                 role=Role.OWNER)
            for i in range(size // 10)
        ])
        access = read_access_for_principal(session, replace(owner, service_token_audience="api"))
        with measure_reads(session) as cost:
            result = create_catalog_root(
                session,
                WriteContext.from_read_access(access, channel="api"),
                payload=CatalogObjectIn(
                    id="standalone", kind="credential_reference", label="Standalone",
                    data={"schema_version": 1, "provider": "safe", "reference": {},
                          "secret_value_stored": False},
                ),
                idempotency_key="fixed-reference-creation",
                idempotency_ttl_seconds=300,
            )
        assert result.changed and result.catalog_object.id == "standalone"
        assert cost.rows <= 25, cost


@pytest.mark.parametrize("link", [
    {"credential_references": ["credential_reference:ref"]},
    {"auth": {"credential_references": ["credential_reference:ref"]}},
    {"access_methods": [{}, {"credential_references": ["credential_reference:ref"]}]},
])
def test_scoped_policy_keeps_linked_responsibility_metadata(alembic_database, link):
    engine = alembic_database.engine
    actor = _seed(engine, 10)["restricted"]
    with Session(engine) as session:
        session.add(CatalogObject(id="ref", kind="credential_reference", label="Linked"))
        session.add(ObjectGrant(principal_id=actor.id, object_id="h0000",
                                scope=GrantScope.RESPONSIBILITY, role=Role.OWNER))
        session.get(CatalogObject, "s0000-2").data_json = json.dumps(link)
        session.flush()
        broad = policy_for_principal(session, actor.id)
        scoped = policy_for_principal(session, actor.id, object_ids={"ref"})
        assert scoped.grants_for("ref") == broad.grants_for("ref")
        assert [grant.role for grant in scoped.grants_for("ref")] == [Role.VIEWER]


def test_counters_detach_even_when_read_raises(alembic_session_factory):  # noqa: F811
    with alembic_session_factory() as session:
        _hosts(session, ["sample"])
        with pytest.raises(RuntimeError, match="abort"), measure_reads(session) as cost:
            raise RuntimeError("abort")
        assert session.scalar(select(CatalogObject)) is not None
        cost.check(selects=0, CatalogObject=0)


@pytest.mark.parametrize("size", [10, 300])
@pytest.mark.parametrize("operation", ["detail", "relationships", "audit", "create"])
def test_object_reads_stay_local(alembic_database, size, operation):
    """Grow disconnected components and tied event history, not the neighborhood."""
    engine = alembic_database.engine
    actors = _seed(engine, size)
    key = "s0000-0"
    if operation == "create":
        with Session(engine) as conn, conn.begin():
            for i in range(size // 10):
                owner = create_service_account(conn, login=f"owner.{i}", display_name="Owner")
                conn.add(
                    ObjectGrant(
                        principal_id=owner.id,
                        object_id=f"h{i:04}",
                        scope=GrantScope.SELF,
                        role=Role.OWNER,
                    )
                )
            conn.execute(
                insert(ObjectGrant),
                [
                    dict(
                        principal_id=actors["broad"].id,
                        object_id=f"h{i:04}",
                        scope=GrantScope.SUBTREE,
                        role=Role.OWNER,
                    )
                    for i in range(size // 10)
                ],
            )
    for scope, actor in actors.items():
        if operation == "create" and scope != "broad":
            continue
        with Session(engine) as session:
            access = read_access_for_principal(
                session, replace(actor, service_token_audience="api")
            )
            if operation == "create":
                with measure_reads(session) as cost:
                    result = create_catalog_root(
                        session,
                        WriteContext.from_read_access(access, channel="api"),
                        payload=CatalogObjectIn(
                            id="new-host", label="New host", kind="host", data={"schema_version": 1}
                        ),
                        idempotency_key="fixed-root-creation",
                        idempotency_ttl_seconds=300,
                    )
                assert result.catalog_object.id == "new-host" and result.changed
                assert cost.rows <= 25, cost
                cost.check(selects=32, CatalogObject=5, Relationship=0, AuditEvent=0)
                # The smaller wire result must not remove any serialization locks.
                for column, condition in (
                    (Principal.id, Principal.id == owner.id),
                    (ObjectGrant.id, ObjectGrant.principal_id == owner.id),
                    (Relationship.id, Relationship.relation_type == "hosts"),
                ):
                    with Session(engine) as observer, pytest.raises(OperationalError) as error:
                        observer.scalar(
                            select(column).where(condition).with_for_update(nowait=True)
                        )
                    assert error.value.orig.pgcode == "55P03"
                continue
            if operation == "detail":
                with measure_reads(session) as cost:
                    obj = get_catalog_object(session, key, access)
                assert [parent.id for parent in obj.parent_path] == (
                    ["h0000", "y0000"] if scope == "broad" else []
                )
                assert obj == query_catalog_detail(session, key, access).catalog_object
                assert cost.rows <= 5, cost
                cost.check(selects=2, CatalogObject=3, Relationship=2, AuditEvent=0)
                continue
            relationships = operation == "relationships"
            query = query_relationship_page if relationships else query_audit_page
            limit = 1 if relationships else 3
            for direction in ("asc", "desc"):
                cursor = None
                seen = []
                for _ in range(2):
                    with (
                        measure_reads(session) as cost,
                        patch(
                            "blockwart.services.catalog.load_audit_details",
                            wraps=load_audit_details,
                        ) as decode,
                    ):
                        page = query(
                            session,
                            key,
                            access,
                            limit=limit,
                            cursor=cursor,
                            direction=direction,
                            include_total=True,
                        )
                    assert decode.call_count == (0 if relationships else len(page.items))
                    assert cost.rows <= limit + 5, cost
                    cost.check(
                        selects=6,
                        CatalogObject=1,
                        Relationship=limit + 1 if relationships else 0,
                        AuditEvent=0 if relationships else limit + 1,
                    )
                    seen.extend(page.items)
                    cursor = page.next_cursor
                    if not cursor:
                        break
                if relationships:
                    expected = [
                        (f"service:s0000-{i}", "depends_on", "service:s0000-0") for i in range(1, 6)
                    ] + [("system:y0000", "hosts", "service:s0000-0")]
                    if scope == "restricted":
                        expected = expected[:1]
                    if direction == "desc":
                        expected.reverse()
                    assert [
                        (item["from_ref"], item["relation_type"], item["to_ref"]) for item in seen
                    ] == expected[:2]
                else:
                    expected = [i for i in range(1, size + 1) if scope == "broad" or i % 5]
                    if direction == "desc":
                        expected.reverse()
                    assert [item["details"]["old_revision"] for item in seen] == expected[:6]
                assert page.total == len(expected)
                assert bool(cursor) == (len(seen) < len(expected))


@pytest.mark.parametrize(
    "marker",
    [
        {"changes": [{"field": "/data/reference/location"}]},
        {"before": {"kind": "credential_reference"}},
        {"after": {"data": {"reference": "opaque"}}},
        {"object_ref": "credential_reference:former"},
    ],
)
def test_audit_page_uses_only_visible_history_for_projection_and_totals(alembic_database, marker):
    engine = alembic_database.engine
    actors = _seed(engine, 10)
    key, peer = "s0000-0", "s0000-1"
    with Session(engine) as session:
        access = read_access_for_principal(session, actors["restricted"])
        anchor = session.get(CatalogObject, key).instance_id
        neighbor = session.get(CatalogObject, peer).instance_id

        def append(**fields):
            session.execute(
                insert(GRAPH_AUDIT).values(
                    object_id=key,
                    object_instance_id=anchor,
                    peer_instance_ids=[],
                    created_at=datetime(2026, 1, 1),
                    action="update",
                    actor="fixture",
                    summary="update",
                    details_json=json.dumps({"version": 1, "event": "update", **fields}),
                )
            )

        append(**marker)
        append(before={"data": "opaque"})
        path = {
            "from_ref": f"service:{key}",
            "to_ref": f"service:{peer}",
            "relation_type": "routes_via",
        }
        append(**path, path_instances={path["from_ref"]: anchor, path["to_ref"]: neighbor})
        append(**path, path_instances={path["from_ref"]: anchor, path["to_ref"]: "retired"})
        # JSON numbers compare by value in the canonical envelope decoder.
        append(**path, version=1.0, path_instances={})
        expected = query_catalog_detail(session, key, access).audit_events
        assert len(expected) == 11 and "opaque" not in str(expected)
        cursor = None
        for item in expected[:2]:
            with measure_reads(session) as cost:
                page = query_audit_page(
                    session,
                    key,
                    access,
                    limit=1,
                    cursor=cursor,
                    direction="desc",
                    include_total=True,
                )
            assert page.items == [item] and page.total == len(expected)
            assert cost.loads["AuditEvent"] <= 2 and cost.rows <= 6
            cursor = page.next_cursor
            assert cursor
