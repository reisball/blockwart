"""Frontier budgets apply to relevant reads and preserve completed shortest proofs."""

# ruff: noqa: F811
from dataclasses import replace

import pytest
from sqlalchemy import text
from test_graph_transactions import _asset, _seed, graph_engine  # noqa: F401
from test_postgresql_compat_regressions import migrated_pg_engine, pg_database_name  # noqa: F401

from blockwart.services import graph_query
from blockwart.services.graph_query import query_graph


@pytest.fixture
def large_project(graph_engine):
    owner = _seed(graph_engine, _asset("svc"), _asset("other")).principal
    with graph_engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json)
            VALUES ('pr','p1','project','Project','active','{"related_assets":["service:svc"]}')
        """)
        )
        conn.execute(
            text("""
            INSERT INTO project_records
                (id,project_instance_id,kind,data_json,version,created_at,updated_at)
            SELECT md5(i::text)::uuid::text, 'p1', 'item',
                CASE WHEN i = 1 THEN '{"related_objects":["service:other"]}' ELSE '{}' END,
                1, now(), now()
            FROM generate_series(1,4097) i
        """)
        )
    return owner


@pytest.mark.parametrize("direction", ["impact", "incoming"])
def test_reverse_lookahead_does_not_read_project_contents(graph_engine, large_project, direction):
    result = query_graph(graph_engine, large_project, "service:svc", direction=direction, depth=1)
    assert not result.truncated
    assert [n.ref for n in result.nodes] == ["project:pr"]
    (step,) = result.paths[0]
    assert step.incoming and step.relation == "catalog.references"


def test_reverse_containment_reads_only_the_referencing_record(graph_engine, large_project):
    result = query_graph(graph_engine, large_project, "service:other", direction="impact")
    assert not result.truncated
    assert [s.relation for s in result.paths[-1]] == ["project.references", "project.contains"]
    record, project = result.nodes
    assert record.record_id and not project.record_id and record.ref == project.ref == "project:pr"

    filtered = query_graph(
        graph_engine, large_project, "project:pr", relations=("project.references",)
    )
    assert not filtered.nodes and not filtered.truncated


def test_relevant_work_overflow_preserves_completed_frontier(graph_engine, large_project):
    def read(**options):
        return query_graph(graph_engine, large_project, "service:svc", direction="both", **options)

    expected = read(relations=("catalog.references",))
    assert len(expected.paths) == 1 and not expected.truncated
    for depth in (1, 2):
        assert read(depth=depth) == replace(expected, truncated=("work",))
    assert query_graph(graph_engine, large_project, "project:pr").truncated == ("work",)


def test_only_eligible_explicit_relationships_consume_work(graph_engine, monkeypatch):
    owner = _seed(graph_engine, *map(_asset, "abcd")).principal
    with graph_engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            VALUES ('service:a', 'depends_on', 'service:b'),
                   ('service:a', 'depends_on', 'service:c'),
                   ('service:d', 'depends_on', 'service:a')
        """)
        )
    monkeypatch.setattr(graph_query, "_BATCH", 1)
    for direction in ("incoming", "impact"):
        result = query_graph(graph_engine, owner, "service:a", direction=direction)
        assert [n.ref for n in result.nodes] == ["service:d"]
        assert not result.truncated
    assert query_graph(graph_engine, owner, "service:a").truncated == ("work",)


def test_embedded_dependencies_keep_opposite_owner(graph_engine, monkeypatch):
    owner = _seed(graph_engine, _asset("a")).principal
    with graph_engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO catalog_objects
                (id, instance_id, kind, label, status, lifecycle, health, data_json)
            VALUES ('b','ib','service','B','active','active','healthy',
                    '{"dependencies":{"upstream":["service:a"]}}'),
                   ('c','ic','service','C','active','active','healthy',
                    '{"dependencies":{"downstream":["service:a"]}}')
        """)
        )
    # One local owner and only the applicable backlink owner fit.
    monkeypatch.setattr(graph_query, "_BATCH", 2)
    for direction, key in [("incoming", "b"), ("outgoing", "c"), ("impact", "b")]:
        result = query_graph(graph_engine, owner, "service:a", direction=direction)
        assert [n.ref for n in result.nodes] == [f"service:{key}"]
        assert result.paths[0][0].origin == result.nodes[0]
        assert not result.truncated


@pytest.mark.parametrize("timeout", ["deadline", "postgres"])
def test_timeout_in_lookahead_keeps_completed_proofs(graph_engine, monkeypatch, timeout):
    owner = _seed(graph_engine, _asset("a"), _asset("b")).principal
    with graph_engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            VALUES ('service:a', 'depends_on', 'service:b')
        """)
        )

    def read():
        return query_graph(graph_engine, owner, "service:a", depth=1)

    expected = read()
    assert len(expected.paths) == 1 and not expected.truncated
    expand = graph_query._Reader.expand

    def exhaust_on_second_read(reader, frontier):
        if frontier == expected.nodes:
            if timeout == "deadline":
                monkeypatch.setattr(graph_query, "monotonic", lambda: reader.deadline)
            else:
                reader.session.execute(text("SET LOCAL statement_timeout = '1ms'"))
                reader.rows("SELECT pg_sleep(0.1)")
        return expand(reader, frontier)

    monkeypatch.setattr(graph_query._Reader, "expand", exhaust_on_second_read)
    assert read() == replace(expected, truncated=("time",))
