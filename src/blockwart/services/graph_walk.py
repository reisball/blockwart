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

    @property
    def previous(self) -> Node:
        return self.target if self.incoming else self.source

    @property
    def destination(self) -> Node:
        return self.source if self.incoming else self.target


Path = tuple[Step, ...]


def contextual(path: Path) -> bool:
    """An impact proof stays contextual even after a later dependency hop."""
    return any(step.relation not in ("catalog.hosts", "catalog.depends_on") for step in path)


@dataclass(frozen=True, slots=True)
class Walk:
    nodes: tuple[Node, ...]
    paths: tuple[Path, ...]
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
    return (
        _node_key(step.destination),
        _node_key(step.previous),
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
    frontier: dict[Node, list[Path]],
    visited: dict[Node, set[bool]],
    direction: str,
    relations: tuple[str, ...],
    limit: int,
    deadline: float,
) -> list[tuple[Step, list[Path]]]:
    # Each distinct step yields at least one path. Keep only the first K
    # steps plus an overflow witness, independent of input order or fan-out.
    _check_time(deadline)
    impact = direction == "impact"
    best: list[tuple[Step, list[Path]]] = []
    for edge in edges:
        _check_time(deadline)
        if relations and edge.relation not in relations:
            continue
        if edge.source in frontier and _follows(direction, edge.relation, incoming=False):
            incoming = False
        elif edge.target in frontier and _follows(direction, edge.relation, incoming=True):
            incoming = True
        else:
            continue
        step = Step(
            edge.source, edge.relation, edge.target, incoming, edge.origin, edge.target_version
        )
        seen = visited.get(step.destination, ())
        if step.destination == step.previous or (seen and not impact) or len(seen) == 2:
            continue
        index = bisect_left(best, _step_key(step), key=lambda item: _step_key(item[0]))
        if index == limit or (index < len(best) and best[index][0] == step):
            continue
        # Both endpoints may be in the same frontier. Only admit new proof
        # classes, never a repeated node within a proof, even for lookahead.
        prefixes = frontier[step.previous]
        if impact:
            prefixes = [
                p
                for p in prefixes
                if contextual((*p, step)) not in seen
                and all(hop.previous != step.destination for hop in p)
            ]
            if not prefixes:
                continue
        if limit == 1:  # Lookahead needs only existence, not an ordered result.
            return [(step, prefixes)]
        best.insert(index, (step, prefixes))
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

    # One node slot per identity, one shortest distance per proof class.
    impact = direction == "impact"
    visited = {start: {False, True} if impact else {False}}
    nodes: list[Node] = []
    paths: list[Path] = []
    frontier: dict[Node, list[Path]] = {start: [()]}
    try:
        for level in range(depth + 1):
            _check_time(deadline)
            # A second impact class can fit even when every node slot is used.
            lookahead = level == depth or (not impact and len(visited) == max_nodes)
            steps = _candidates(
                expand(tuple(frontier)),
                frontier,
                visited,
                direction,
                relations,
                1 if lookahead else max_paths - len(paths) + 1,
                deadline,
            )
            if not steps:
                break
            if level == depth:
                return Walk(tuple(nodes), tuple(paths), ("depth",))

            # Do not suppress a second predecessor discovered at this same
            # distance. Carry all equal shortest proofs into the next level.
            following: dict[Node, list[Path]] = {}
            for step, prefixes in steps:
                destination = step.destination
                for prefix in prefixes:
                    _check_time(deadline)
                    if len(paths) == max_paths:
                        return Walk(tuple(nodes), tuple(paths), ("paths",))
                    if destination not in visited:
                        if len(visited) == max_nodes:
                            return Walk(tuple(nodes), tuple(paths), ("nodes",))
                        visited[destination] = set()
                        nodes.append(destination)
                    path = (*prefix, step)
                    visited[destination].add(impact and contextual(path))
                    paths.append(path)
                    following.setdefault(destination, []).append(path)
            frontier = following
    except _Exhausted as exc:
        return Walk(tuple(nodes), tuple(paths), (str(exc),))
    except TimeoutError:
        return Walk(tuple(nodes), tuple(paths), ("time",))
    return Walk(tuple(nodes), tuple(paths), ())
