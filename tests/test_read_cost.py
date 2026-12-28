"""Cross-database service budgets for #359 and #360. No elapsed time assertions."""

from datetime import datetime
from unittest.mock import patch

import pytest
from read_cost import measure_reads
from sqlalchemy import insert, select
from synthetic_projection_catalog import SyntheticCatalog, synthetic_read_access
from test_project_records import (  # noqa: F401
    alembic_session_factory,
    migrated_pg_engine,
    pg_database_name,
)

from blockwart.domain.search import SearchQuery
from blockwart.models import (
    CatalogObject,
    ProjectRecord,
    Relationship,
    ServiceObservation,
    ServiceReleaseObservation,
)
from blockwart.schemas.project_workspace import ProjectItemIn
from blockwart.services import agent
from blockwart.services.agent import (
    query_agent_context_page,
    query_agent_object_contexts,
    query_agent_objects_page,
)
from blockwart.services.project_snapshot import ProjectSnapshot
from blockwart.services.project_workspace import list_records, read_project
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


def test_counters_detach_even_when_read_raises(alembic_session_factory):  # noqa: F811
    with alembic_session_factory() as session:
        _hosts(session, ["sample"])
        with pytest.raises(RuntimeError, match="abort"), measure_reads(session) as cost:
            raise RuntimeError("abort")
        assert session.scalar(select(CatalogObject)) is not None
        cost.check(selects=0, CatalogObject=0)
