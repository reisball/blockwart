from dataclasses import fields, replace
from time import monotonic

import pytest

from blockwart.services.graph import Edge, Node
from blockwart.services.graph_walk import Step, Walk, walk

DEPENDS = "catalog.depends_on"
ROOT = Node("root", "service:root", 1)


def _node(key):
    return Node(key, f"service:{key}", 1)


def _edge(source, target, relation=DEPENDS):
    return Edge(source, relation, target, "inverse", source, "relationship")


def _walk(edges, *, calls=None, **options):
    def expand(frontier):
        if calls is not None:
            calls.append(frontier)
        return (e for e in edges if e.source in frontier or e.target in frontier)

    args = dict(direction="outgoing", relations=(), depth=4, max_paths=256, max_nodes=512)
    return walk(ROOT, expand, deadline=monotonic() + 10, **(args | options))


@pytest.mark.parametrize(("size", "count", "truncated"), [(3, 2, ()), (100, 4, ("depth",))])
def test_ring_lookahead_only_counts_unvisited_successors(size, count, truncated):
    ring = [ROOT, *(_node(str(i)) for i in range(1, size))]
    edges = [_edge(node, ring[(i + 1) % size]) for i, node in enumerate(ring)]
    calls = []
    result = _walk(edges, calls=calls)
    assert result.nodes == tuple(ring[1 : count + 1])
    assert [len(p) for p in result.paths] == list(range(1, count + 1))
    assert result.truncated == truncated
    assert calls == [(node,) for node in ring[: count + 1]]


def test_equal_shortest_paths_propagate_once_per_level():
    a, b, c, d = map(_node, "abcd")
    edges = [
        _edge(ROOT, b),
        _edge(ROOT, a),
        _edge(b, c),
        _edge(a, c),
        _edge(c, d),
        _edge(a, b),
        _edge(d, ROOT),
        _edge(ROOT, ROOT),
    ]
    calls = []
    result = _walk(edges, calls=calls, depth=3)
    assert calls == [(ROOT,), (a, b), (c,), (d,)]
    assert result.nodes == (a, b, c, d)
    assert [[step.target for step in path] for path in result.paths] == [
        [a],
        [b],
        [a, c],
        [b, c],
        [a, c, d],
        [b, c, d],
    ]
    assert not result.truncated
    assert result == _walk(edges[::-1], max_paths=6, max_nodes=5)
    partial = _walk(edges, max_paths=5)
    assert partial == Walk(result.nodes, result.paths[:5], ("paths",))


def test_impact_reference_and_equal_operational_proofs_share_budgets():
    a, b, c, d = map(_node, "abcd")
    edges = [
        _edge(ROOT, a, "catalog.hosts"),
        _edge(ROOT, b, "catalog.hosts"),
        _edge(c, ROOT, "catalog.references"),
        _edge(c, a),
        _edge(c, b),
        _edge(d, c),
        _edge(ROOT, d),
    ]
    result = _walk(edges, direction="impact", max_nodes=5, max_paths=8)
    assert result.nodes == (a, b, c, d)
    assert [
        [step.source if step.incoming else step.target for step in path] for path in result.paths
    ] == [[a], [b], [c], [a, c], [b, c], [c, d], [a, c, d], [b, c, d]]
    assert not result.truncated and result == _walk(edges[::-1], direction="impact")
    assert _walk(edges, direction="impact", depth=2).truncated == ("depth",)
    partial = _walk(edges, direction="impact", max_paths=7)
    assert partial == Walk(result.nodes, result.paths[:7], ("paths",))
    partial = _walk(edges, direction="impact", max_nodes=4)
    assert partial == Walk((a, b, c), result.paths[:5], ("nodes",))


def test_impact_keeps_shortest_context_without_counting_a_return_as_a_proof():
    a, b = map(_node, "ab")
    edges = [
        _edge(a, ROOT),
        _edge(b, ROOT),
        _edge(b, a, "catalog.references"),
        _edge(a, b),
        _edge(b, b, "catalog.references"),
    ]
    result = _walk(edges, direction="impact", max_nodes=3)
    assert result.nodes == (a, b)
    assert [len(path) for path in result.paths] == [1, 1, 2]
    assert result.paths[-1][-1].relation == "catalog.references" and not result.truncated
    assert _walk(edges, direction="impact", depth=1).truncated == ("depth",)


def test_incoming_star_stable_and_bounded():
    # Instance order is deliberately the opposite of public reference order.
    consumers = tuple(Node(str(1000 - i), f"service:{i:04}", 1) for i in range(1000))
    edges = [_edge(node, ROOT) for node in consumers]
    result = _walk(edges, direction="incoming")
    assert result.nodes == consumers[:256]
    assert len(result.paths) == 256
    assert result.truncated == ("paths",)
    assert result == _walk(edges[::-1], direction="incoming")
    assert _walk(edges, direction="incoming", max_nodes=3) == Walk(
        consumers[:2], result.paths[:2], ("nodes",)
    )


def test_deduplicate_before_limits_without_losing_pins_or_origin():
    a, b = map(_node, "ab")
    edge = _edge(ROOT, a)
    duplicate = replace(edge, field="private", requirement_revision=42, criteria=("private",))
    other = _edge(ROOT, b)
    result = _walk([duplicate, edge, other], max_nodes=3, max_paths=2)
    assert result == _walk([other, edge])
    assert not result.truncated
    assert {field.name for field in fields(Step)} == {
        "source",
        "relation",
        "target",
        "incoming",
        "origin",
        "target_version",
    }

    pinned = replace(edge, relation="project.documents", target_version=2)
    proofs = [pinned, replace(pinned, target_version=1), replace(pinned, origin=a)]
    result = _walk(proofs, max_nodes=2)
    assert result.nodes == (a,)
    assert len(result.paths) == 3 and not result.truncated
    assert {(p[0].target_version, p[0].origin) for p in result.paths} == {
        (1, ROOT),
        (2, ROOT),
        (2, a),
    }
    assert result == _walk(proofs[::-1])


def test_impact_projection_keeps_canonical_endpoints_and_record_identity():
    host_child, consumer, parent, provider = map(_node, "hcpd")
    project = Node("instance", "project:one", 4)
    record = Node("instance", project.ref, 1, "entry", "item")
    sibling = replace(record, record_id="other")
    edges = [
        _edge(ROOT, host_child, "catalog.hosts"),
        _edge(parent, ROOT, "catalog.hosts"),
        _edge(consumer, ROOT),
        _edge(ROOT, provider),
        _edge(project, consumer, "catalog.references"),
        _edge(record, ROOT, "project.references"),
        replace(_edge(project, record, "project.contains"), origin=record),
        _edge(project, sibling, "project.contains"),
        _edge(sibling, record, "project.depends_on"),
    ]
    result = _walk(edges, direction="impact")
    assert result.nodes == (record, consumer, host_child, project)
    assert result.paths[0] == (Step(record, "project.references", ROOT, True, record, None),)
    assert not result.paths[2][0].incoming
    assert len(result.paths) == 5 and not result.truncated
    assert Step(project, "project.contains", record, True, record, None) in {
        p[-1] for p in result.paths
    }
    assert _walk(edges, direction="impact", relations=(DEPENDS,)).nodes == (consumer,)
    assert _walk(edges, direction="both", relations=(DEPENDS,)).nodes == (consumer, provider)
    assert _walk(edges, direction="incoming", relations=("catalog.required_by",)) == Walk(
        (), (), ()
    )


@pytest.mark.parametrize("visible", [8, 9])
def test_inverse_dependencies_then_visible_project_references(visible):
    consumers = tuple(_node(str(i)) for i in range(visible))
    projects = tuple(Node(str(i), f"project:{i}", 1) for i in range(9))
    edges = [_edge(node, ROOT) for node in consumers]
    edges.extend(_edge(projects[i], node, "catalog.references") for i, node in enumerate(consumers))
    calls = []
    result = _walk(
        edges, direction="incoming", relations=(DEPENDS, "catalog.references"), depth=2, calls=calls
    )
    assert result.nodes == consumers + projects[:visible]
    assert [len(p) for p in result.paths] == [1] * visible + [2] * visible
    assert not result.truncated and calls == [(ROOT,), consumers, projects[:visible]]


def test_lookahead_stops_at_first_witness():
    a, b = map(_node, "ab")

    def expand(frontier):
        if frontier == (ROOT,):
            yield _edge(ROOT, a)
            return
        yield _edge(a, b)
        pytest.fail("unnecessary expansion after overflow")

    result = walk(
        ROOT,
        expand,
        direction="outgoing",
        relations=(),
        depth=1,
        max_nodes=10,
        max_paths=10,
        deadline=monotonic() + 10,
    )
    assert result.truncated == ("depth",)


def test_lookahead_ignores_disallowed_relations_and_reverse_edges():
    a, b = map(_node, "ab")
    edges = [_edge(ROOT, a), _edge(a, b, "catalog.references"), _edge(b, a)]
    result = _walk(edges, depth=1, relations=(DEPENDS,), max_nodes=2, max_paths=1)
    assert result.nodes == (a,) and not result.truncated


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("direction", "reverse"),
        ("depth", 0),
        ("depth", 5),
        ("depth", True),
        ("max_paths", 0),
        ("max_paths", 257),
        ("max_nodes", 1),
        ("max_nodes", 513),
    ],
)
def test_invalid_options_rejected_before_expansion(name, value):
    calls = []
    with pytest.raises(ValueError, match=name):
        _walk([], calls=calls, **{name: value})
    assert not calls


def test_deadline_before_expansion_and_during_lookahead(monkeypatch):
    a = _node("a")
    calls = []
    now = 1
    monkeypatch.setattr("blockwart.services.graph_walk.monotonic", lambda: now)

    def expand(frontier):
        nonlocal now
        calls.append(frontier)
        if frontier == (ROOT,):
            return [_edge(ROOT, a)]
        now = 2
        return []

    args = dict(direction="outgoing", relations=(), depth=1, max_paths=1, max_nodes=2)
    assert walk(ROOT, expand, **args, deadline=1) == Walk((), (), ("time",))
    assert calls == []
    result = walk(ROOT, expand, **args, deadline=2)
    assert result.nodes == (a,) and result.truncated == ("time",)
    assert calls == [(ROOT,), (a,)]
