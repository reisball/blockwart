"""On-demand explanations for the read-only object detail GET."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.db.graph_history import graph_installed
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import CatalogObjectOut
from blockwart.services.graph import Node
from blockwart.services.graph_query import GraphStartNotFound, query_graph
from blockwart.services.graph_walk import Path, contextual
from blockwart.services.read_access import ReadAccess


@dataclass(frozen=True)
class Analysis:
    mode: str
    depth: int
    groups: dict[str, dict[Node, dict[str, list[Path]]]]
    truncated: tuple[str, ...] = ()
    unavailable: bool = False
    max_paths: int = 256
    max_nodes: int = 512
    timeout_ms: int = 2000


def load_analysis(
    session: Session, access: ReadAccess, obj: CatalogObjectOut, mode: str, depth: int
) -> Analysis:
    """Finish the detail GET's read transaction before opening a graph snapshot."""
    unavailable = Analysis(mode, depth, {}, unavailable=True)
    if not graph_installed(session):
        return unavailable
    instance = session.scalar(
        select(CatalogObject.instance_id).where(
            CatalogObject.id == obj.id, CatalogObject.revision == obj.revision
        )
    )
    if instance is None:
        return unavailable
    engine = session.get_bind().engine
    # Only called before rendering a GET, never on a form submission.
    session.rollback()
    impact = mode == "impact"
    try:
        result = query_graph(
            engine,
            access.principal,
            f"{obj.kind}:{obj.id}",
            expected_instance=instance,
            expected_revision=obj.revision,
            direction="impact" if impact else "outgoing",
            relations=() if impact else ("catalog.depends_on",),
            depth=depth,
            max_nodes=Analysis.max_nodes,
            max_paths=Analysis.max_paths,
            timeout_ms=Analysis.timeout_ms,
        )
    except (GraphStartNotFound, ValueError):
        return unavailable

    groups: dict[str, dict[Node, dict[str, list[Path]]]] = {}
    for node, paths in paths_by_destination(result.paths).items():
        group = "records" if node.record_id else node.ref.split(":", 1)[0]
        proofs: dict[str, list[Path]] = {}
        for path in paths:
            kind = "context" if contextual(path) else "operational"
            proofs.setdefault(kind, []).append(path)
        groups.setdefault(group, {})[node] = proofs
    return Analysis(mode, depth, groups, result.truncated)


def paths_by_destination(
    paths: tuple[Path, ...],
) -> dict[Node, list[Path]]:
    """Retain every shortest proof in traversal order, including incoming edges."""
    destinations: dict[Node, list[Path]] = {}
    for path in paths:
        destinations.setdefault(path[-1].destination, []).append(path)
    return destinations
