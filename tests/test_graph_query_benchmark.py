"""PostgreSQL graph-contract workload 1, using only the disposable migrated test DB.

Run with BW_GRAPH_BENCH=1 and pytest -s to include the 1,000-component comparison.
"""

import math
import os
import tracemalloc
from functools import partial
from time import perf_counter_ns

import pytest
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_graph_transactions import graph_engine  # noqa: F401
from test_postgresql_compat_regressions import migrated_pg_engine, pg_database_name  # noqa: F401

from blockwart.domain.auth import CatalogRole, GrantScope, Role
from blockwart.services.access import create_object_grant
from blockwart.services.identity import create_service_account

_COMPONENTS = """
WITH components AS (
    SELECT 'g' || i || '-' AS prefix FROM generate_series(:first, :last) AS i
)
"""
_START = "service:g1-s0"
_TRIALS = 30


def _seed_components(engine, first, last):
    """Add disjoint components in two statements, including real embedded backlinks."""
    with engine.begin() as conn:
        bounds = {"first": first, "last": last}
        objects = conn.execute(
            text(
                _COMPONENTS
                + """
                , nodes AS (
                    SELECT prefix || 'host' AS id, 'host' AS kind, NULL::text AS target
                    FROM components
                    UNION ALL
                    SELECT prefix || 'sys', 'system', NULL FROM components
                    UNION ALL
                    SELECT prefix || 's' || n, 'service', NULL
                    FROM components CROSS JOIN generate_series(0, 9) AS n
                    UNION ALL
                    SELECT prefix || 'p' || n, 'project', 'service:' || prefix || 's' || n
                    FROM components CROSS JOIN generate_series(1, 9) AS n
                )
                INSERT INTO catalog_objects
                    (id, instance_id, kind, label, status, lifecycle, health, data_json)
                SELECT id, md5(id), kind, id, 'active',
                    CASE WHEN kind <> 'project' THEN 'active' END,
                    CASE WHEN kind <> 'project' THEN 'healthy' END,
                    CASE WHEN kind = 'project' THEN json_build_object(
                        'schema_version', 1, 'category', 'implementation',
                        'project_status', 'active', 'related_assets', json_build_array(target)
                    )::text ELSE '{"schema_version": 1}' END
                FROM nodes
                """
            ),
            bounds,
        )
        edges = conn.execute(
            text(
                _COMPONENTS
                + """
                INSERT INTO relationships (from_ref, relation_type, to_ref)
                SELECT 'host:' || prefix || 'host', 'hosts', 'system:' || prefix || 'sys'
                FROM components
                UNION ALL
                SELECT 'system:' || prefix || 'sys', 'hosts', 'service:' || prefix || 's' || n
                FROM components CROSS JOIN generate_series(0, 9) AS n
                UNION ALL
                SELECT 'service:' || prefix || 's' || n, 'depends_on', 'service:' || prefix || 's0'
                FROM components CROSS JOIN generate_series(1, 9) AS n
                """
            ),
            bounds,
        )
        assert objects.rowcount == 21 * (last - first + 1)
        assert edges.rowcount == 20 * (last - first + 1)
        conn.execute(text("ANALYZE catalog_objects"))
        conn.execute(text("ANALYZE relationships"))


@pytest.fixture
def workload(graph_engine):  # noqa: F811
    _seed_components(graph_engine, 1, 1)
    with Session(graph_engine) as session, session.begin():
        full = create_service_account(
            session,
            login="bench.full",
            display_name="Full reader",
            catalog_role=CatalogRole.CATALOG_VIEWER,
        )
        limited = create_service_account(session, login="bench.limited", display_name="Limited")
        # Even p9 remains readable: only its consumer s9 is hidden.
        for key in ["host", "sys", *(f"s{i}" for i in range(9)), *(f"p{i}" for i in range(1, 10))]:
            create_object_grant(
                session,
                principal_id=limited.id,
                object_id="g1-" + key,
                role=Role.VIEWER,
                scope=GrantScope.SELF,
            )
    return graph_engine, (full, limited)


def _check(result, consumers, depth):
    expected = {f"service:g1-s{i}" for i in range(1, consumers + 1)}
    if depth == 2:
        expected.update(f"project:g1-p{i}" for i in range(1, consumers + 1))
    assert {node.ref for node in result.nodes} == expected
    assert len(result.nodes) == len(result.paths) == consumers * depth
    assert bool(result.truncated) == (depth == 1)


def _observe(engine, read):
    """One call for SQL accounting, outside timing and allocation trials."""
    total = 0
    graph = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        nonlocal total
        total += 1
        if "/* graph-query */" in statement:
            graph.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = read()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert graph, "expected marked graph data queries"
    return result, total, graph


def _scans(plan):
    """Summarize physical scans without SQL, parameters, filter text or raw plans."""
    if "Relation Name" in plan or "Index Name" in plan:
        name = plan.get("Index Name") or plan["Relation Name"]
        yield f"{plan['Node Type']}:{name} rows={plan['Actual Rows']} loops={plan['Actual Loops']}"
    for child in plan.get("Plans", ()):
        yield from _scans(child)


def _explain(engine, graph):
    with engine.connect() as conn:
        seen = set()
        for statement, params in graph:
            if statement in seen:
                continue
            seen.add(statement)
            plan = conn.exec_driver_sql(
                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params
            ).scalar_one()[0]["Plan"]
            scans = list(dict.fromkeys(_scans(plan)))
            print(
                f"  graph plan {len(seen)}: {plan['Node Type']} "
                f"blocks={plan['Shared Hit Blocks'] + plan['Shared Read Blocks']} "
                + "; ".join(scans[:6])
            )


def _measure(read, consumers, depth):
    samples = []
    for _ in range(_TRIALS):
        started = perf_counter_ns()
        result = read()
        samples.append(perf_counter_ns() - started)
        _check(result, consumers, depth)
        del result
    p95_ms = sorted(samples)[math.ceil(0.95 * _TRIALS) - 1] / 1_000_000

    tracemalloc.start()
    try:
        result = read()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    _check(result, consumers, depth)
    return p95_ms, peak


def test_reference_neighborhood(workload):
    from blockwart.services.graph_query import query_graph

    engine, readers = workload
    benchmark = os.getenv("BW_GRAPH_BENCH") == "1"
    sizes = (1, 1000) if benchmark else (1,)
    baseline = {}
    for copies in sizes:
        if copies > 1:
            _seed_components(engine, 2, copies)
        for principal, consumers in zip(readers, (9, 8), strict=True):
            for depth in (1, 2):
                read = partial(
                    query_graph,
                    engine,
                    principal,
                    _START,
                    direction="incoming",
                    relations=("catalog.depends_on", "catalog.references"),
                    depth=depth,
                    timeout_ms=5000,
                )
                if benchmark:
                    for _ in range(3):
                        _check(read(), consumers, depth)
                result, total, graph = _observe(engine, read)
                _check(result, consumers, depth)
                if depth == 2:
                    assert len(graph) <= 12
                if not benchmark:
                    continue

                p95, peak = _measure(read, consumers, depth)
                ratio = p95 / baseline.setdefault((consumers, depth), p95)
                print(
                    f"copies={copies} consumers={consumers} depth={depth} trials={_TRIALS} "
                    f"p95_ms={p95:.3f} growth={ratio:.2f}x peak_bytes={peak} "
                    f"sql_total={total} graph={len(graph)} auth_and_setup={total - len(graph)}"
                )
                if depth == 2:
                    _explain(engine, graph)
