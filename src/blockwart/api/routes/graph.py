"""One authenticated, bounded graph read for both public API prefixes."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.api.security import require_api_read_access
from blockwart.db.graph_history import graph_installed
from blockwart.domain.projects import RELATED_OBJECT_MAX_LENGTH, RELATED_OBJECT_PATTERN
from blockwart.services.graph import Node
from blockwart.services.graph_query import GraphStartNotFound, query_graph
from blockwart.services.graph_walk import Step
from blockwart.services.read_access import ReadAccess

router = APIRouter()
Direction = Literal["outgoing", "incoming", "both", "impact"]


class GraphRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_ref: str = Field(
        min_length=3, max_length=RELATED_OBJECT_MAX_LENGTH, pattern=RELATED_OBJECT_PATTERN
    )
    record_id: str | None = Field(default=None, min_length=1, max_length=36)
    direction: Direction = "outgoing"
    relations: list[Annotated[str, Field(min_length=1, max_length=96)]] = Field(
        default_factory=list,
        max_length=32,
        description="Canonical relation keys. Repeat this parameter to select several.",
    )
    depth: int = Field(default=2, ge=1, le=4)
    max_paths: int = Field(default=256, ge=1, le=256)
    max_nodes: int = Field(default=512, ge=2, le=512)
    timeout_ms: int = Field(default=2000, ge=1, le=5000)


class GraphNode(BaseModel):
    ref: str
    revision: int
    record_id: str | None = None
    record_kind: str | None = None

    @classmethod
    def project(cls, node: Node) -> "GraphNode":
        return cls(
            ref=node.ref,
            revision=node.revision,
            record_id=node.record_id or None,
            record_kind=node.record_kind or None,
        )


class GraphStep(BaseModel):
    source: GraphNode
    target: GraphNode
    origin: GraphNode
    relation: str
    incoming: bool
    target_version: int | None = None

    @classmethod
    def project(cls, step: Step) -> "GraphStep":
        return cls(
            source=GraphNode.project(step.source),
            target=GraphNode.project(step.target),
            origin=GraphNode.project(step.origin),
            relation=step.relation,
            incoming=step.incoming,
            target_version=step.target_version,
        )


class GraphResult(BaseModel):
    start_ref: str
    direction: Direction
    nodes: list[GraphNode]
    paths: list[list[GraphStep]]
    truncated: list[str]
    observed: Literal[False] = False


@router.get("/graph", response_model=GraphResult, response_model_exclude_none=True)
def get_graph(
    params: Annotated[GraphRequest, Query()],
    session: Annotated[Session, Depends(get_session)],
    access: Annotated[ReadAccess, Depends(require_api_read_access)],
) -> GraphResult:
    """Explain visible relationships and possible impact, never observed failure.

    Depth one returns neighbors. Incoming steps preserve the original endpoints.
    A nonempty truncated list means the result is incomplete.
    """
    engine = session.get_bind().engine
    # Return the request connection before acquiring a repeatable-read snapshot.
    with session.begin():
        if not graph_installed(session):
            raise HTTPException(503, "Graph storage is not installed")
    try:
        result = query_graph(
            engine,
            access.principal,
            params.start_ref,
            record_id=params.record_id or "",
            direction=params.direction,
            relations=tuple(params.relations),
            depth=params.depth,
            max_paths=params.max_paths,
            max_nodes=params.max_nodes,
            timeout_ms=params.timeout_ms,
        )
    except GraphStartNotFound as exc:
        raise HTTPException(404, "Catalog object not found") from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid graph query") from exc
    return GraphResult(
        start_ref=params.start_ref,
        direction=params.direction,
        nodes=[GraphNode.project(n) for n in result.nodes],
        paths=[[GraphStep.project(step) for step in path] for path in result.paths],
        truncated=list(result.truncated),
    )
