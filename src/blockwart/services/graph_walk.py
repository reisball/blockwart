"""Bounded shortest proofs over caller-authorized, request-local graph edges."""

from bisect import bisect_left
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from time import monotonic

from blockwart.services.graph import Edge, Node


@dataclass(frozen=True, slots=True)
class Step:
    """Canonical edge endpoints even when traversed in reverse."""

    source: Node
    relation: str
    target: Node
    incoming: bool
    origin: Node
    target_version: int | None


@dataclass(frozen=True, slots=True)
class Walk:
    nodes: tuple[Node, ...]
    paths: tuple[tuple[Step, ...], ...]
    truncated: tuple[str, ...]


_IMPACT_INCOMING = {
    "catalog.depends_on",
    "catalog.references",
    "project.references",
    "project.contains",
}


class _Exhausted(Exception):
    """The reader cannot supply a complete frontier within its budget."""


def _follows(direction: str, relation: str, *, incoming: bool) -> bool:
    if direction == "impact":
        return relation in _IMPACT_INCOMING if incoming else relation == "catalog.hosts"
    return direction == "both" or direction == ("incoming" if incoming else "outgoing")


def _node_key(node: Node):
    return node.ref, node.instance, node.record_id, node.record_kind, node.revision


def _step_key(step: Step):
    previous, destination = (
        (step.target, step.source) if step.incoming else (step.source, step.target)
    )
    return (
        _node_key(destination),
        _node_key(previous),
        step.relation,
        step.incoming,
        _node_key(step.origin),
        (step.target_version is not None, step.target_version),
    )


def _check_time(deadline: float) -> None:
    if monotonic() >= deadline:
        raise TimeoutError


def _candidates(
    edges: Iterable[Edge],
    frontier: dict[Node, list[tuple[Step, ...]]],
    visited: set[Node],
    direction: str,
    relations: tuple[str, ...],
    limit: int,
    deadline: float,
) -> list[Step]:
    # Each distinct step yields at least one path. Keep only the first K
    # steps plus an overflow witness, independent of input order or fan-out.
    _check_time(deadline)
    best: list[Step] = []
    for edge in edges:
        _check_time(deadline)
        if relations and edge.relation not in relations:
            continue
        if edge.source in frontier and edge.target not in visited:
            incoming = False
        elif edge.target in frontier and edge.source not in visited:
            incoming = True
        else:
            continue
        if not _follows(direction, edge.relation, incoming=incoming):
            continue
        step = Step(
            edge.source, edge.relation, edge.target, incoming, edge.origin, edge.target_version
        )
        if limit == 1:  # Lookahead needs only existence, not an ordered result.
            return [step]
        index = bisect_left(best, _step_key(step), key=_step_key)
        if index == limit or (index < len(best) and best[index] == step):
            continue
        best.insert(index, step)
        if len(best) > limit:
            best.pop()
    _check_time(deadline)
    return best


def walk(
    start: Node,
    expand: Callable[[tuple[Node, ...]], Iterable[Edge]],
    *,
    direction: str,
    relations: tuple[str, ...],
    depth: int,
    max_paths: int,
    max_nodes: int,
    deadline: float,
) -> Walk:
    """Expand each visible frontier once, including a final depth lookahead.

    The caller supplies only authorized edges and owns any blocking I/O timeout.
    The start consumes a node slot, not a result or a path slot.
    """
    if direction not in ("outgoing", "incoming", "both", "impact"):
        raise ValueError("invalid direction")
    for name, value, low, high in (
        ("depth", depth, 1, 4),
        ("max_paths", max_paths, 1, 256),
        ("max_nodes", max_nodes, 2, 512),
    ):
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be an integer in {low}..{high}")

    visited = {start}
    nodes: list[Node] = []
    paths: list[tuple[Step, ...]] = []
    frontier: dict[Node, list[tuple[Step, ...]]] = {start: [()]}
    try:
        for level in range(depth + 1):
            _check_time(deadline)
            steps = _candidates(
                expand(tuple(frontier)),
                frontier,
                visited,
                direction,
                relations,
                1 if level == depth or len(visited) == max_nodes else max_paths - len(paths) + 1,
                deadline,
            )
            if not steps:
                break
            if level == depth:
                return Walk(tuple(nodes), tuple(paths), ("depth",))

            # Do not suppress a second predecessor discovered at this same
            # distance. Carry all equal shortest proofs into the next level.
            following: dict[Node, list[tuple[Step, ...]]] = {}
            for step in steps:
                previous, destination = (
                    (step.target, step.source) if step.incoming else (step.source, step.target)
                )
                for prefix in frontier[previous]:
                    _check_time(deadline)
                    if len(paths) == max_paths:
                        return Walk(tuple(nodes), tuple(paths), ("paths",))
                    if destination not in following:
                        if len(visited) == max_nodes:
                            return Walk(tuple(nodes), tuple(paths), ("nodes",))
                        visited.add(destination)
                        nodes.append(destination)
                        following[destination] = []
                    path = (*prefix, step)
                    paths.append(path)
                    following[destination].append(path)
            frontier = following
    except _Exhausted as exc:
        return Walk(tuple(nodes), tuple(paths), (str(exc),))
    except TimeoutError:
        return Walk(tuple(nodes), tuple(paths), ("time",))
    return Walk(tuple(nodes), tuple(paths), ())
