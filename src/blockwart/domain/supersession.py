"""Directed supersession links shared by Decision and Runbook writes."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal

from blockwart.domain.references import TypedReference

type Kind = Literal["decision", "runbook"]
type Edges = frozenset[tuple[str, str]]
type Documents = Mapping[str, Mapping[str, Any]]


def _edges(kind: Kind, owner: str, data: Mapping[str, Any]) -> Edges:
    """Read only well-formed same-kind links, including on legacy peers."""
    def target(value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = TypedReference.parse(value)
        except ValueError:
            return None
        return parsed.object_id if parsed.kind == kind else None

    edges: set[tuple[str, str]] = set()
    successor = target(data.get("superseded_by"))
    if successor is not None:
        edges.add((owner, successor))
    supersedes = data.get("supersedes")
    if isinstance(supersedes, list):
        for reference in supersedes:
            predecessor = target(reference)
            if predecessor is not None:
                edges.add((predecessor, owner))
    return frozenset(edges)


def _cyclic_nodes(
    forward: dict[str, set[str]], reverse: dict[str, set[str]],
) -> set[str]:
    """Iterative Kosaraju: a reachable historical cycle need not include its caller."""
    seen: set[str] = set()
    finished: list[str] = []
    for root in forward:
        stack = [(root, False)]
        while stack:
            node, exiting = stack.pop()
            if exiting:
                finished.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((child, False) for child in forward.get(node, ()))

    cyclic: set[str] = set()
    seen.clear()
    for root in reversed(finished):
        if root in seen:
            continue
        component: set[str] = set()
        pending = [root]
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                component.add(node)
                pending.extend(reverse.get(node, ()))
        if len(component) > 1 or root in forward.get(root, ()):
            cyclic.update(component)
    return cyclic


class SupersessionGraph:
    """Index edge ownership as well as direction: either end can declare a link."""

    def __init__(self, kind: Kind, documents: Documents) -> None:
        self.kind = kind
        self._owned = {key: _edges(kind, key, doc) for key, doc in documents.items()}
        self._forward: dict[str, set[str]] = {}
        self._reverse: dict[str, set[str]] = {}
        for edges in self._owned.values():
            for source, target in edges:
                self._forward.setdefault(source, set()).add(target)
                self._reverse.setdefault(target, set()).add(source)
        self.cyclic_ids = _cyclic_nodes(self._forward, self._reverse)

    def validate(
        self,
        object_id: str,
        error: Callable[[str, str], ValueError],
        *,
        replacement: Mapping[str, Any] | None = None,
    ) -> None:
        """Check the indexed node or just one candidate against unchanged peers."""
        current = self._owned[object_id]
        edges = current if replacement is None else _edges(self.kind, object_id, replacement)
        if (object_id, object_id) in edges:
            raise error(
                f"{self.kind}_self_reference", f"a {self.kind} cannot supersede itself"
            )
        cyclic = (
            object_id in self.cyclic_ids
            if edges == current
            else self._replacement_cycle(object_id, edges)
        )
        if cyclic:
            raise error(
                f"{self.kind}_supersession_cycle",
                f"{self.kind} supersession links would create a cycle",
            )

    def _replacement_cycle(self, key: str, edges: Edges) -> bool:
        # Only edges incident to key can change. Keep peer declarations even
        # when this candidate drops its own duplicate of the same edge.
        starts = {
            peer for peer in self._forward.get(key, ())
            if peer != key and (key, peer) in self._owned.get(peer, ())
        }
        stops = {
            peer for peer in self._reverse.get(key, ())
            if peer != key and (peer, key) in self._owned.get(peer, ())
        }
        for source, target in edges:
            if source == key:
                starts.add(target)
            else:
                stops.add(source)
        if not stops:
            return False
        # A cycle through key requires a path from a new successor to a new
        # predecessor without going through the old version of key.
        visited = {key}
        pending = list(starts)
        while pending:
            node = pending.pop()
            if node in stops:
                return True
            if node not in visited:
                visited.add(node)
                pending.extend(self._forward.get(node, ()))
        return False


def _record_value(record: Any, field: str) -> Any:
    return record[field] if isinstance(record, Mapping) else getattr(record, field)


def validate_projected_supersession(
    rows: Iterable[Any],
    *,
    kind: Kind,
    projected: Documents,
    error: Callable[[str, str], ValueError],
) -> None:
    """Overlay all proposed writes before checking just the affected nodes."""
    documents = dict(projected)
    for row in rows:
        key = str(_record_value(row, "id"))
        if str(_record_value(row, "kind")) != kind or key in projected:
            continue
        try:
            data = json.loads(str(_record_value(row, "data_json")))
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(data, Mapping):
            documents[key] = data
    graph = SupersessionGraph(kind, documents)
    for key in sorted(projected):
        graph.validate(key, error)
