"""On-demand project navigation, not a second store of work status."""

import json
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.db.graph_history import graph_installed
from blockwart.services.commands import CommandNotFound
from blockwart.services.graph import Node
from blockwart.services.graph_query import GraphStartNotFound, query_graph
from blockwart.services.graph_walk import Step, Walk
from blockwart.services.project_management import RELATION_TYPES, record_context
from blockwart.services.project_snapshot import ProjectSnapshot
from blockwart.services.project_workspace import _record, read_project
from blockwart.services.read_access import read_access_for_principal
from blockwart.ui.i18n import translation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import read_access_from_request

# Mounted under the authenticated, read-only workspace GET routes.
router = APIRouter(include_in_schema=False)
RELATIONS = (
    "catalog.references",
    "catalog.depends_on",
    "catalog.uses",
    "catalog.documents",
    "catalog.operations_runbook_for",
    "project.references",
    "project.parent",
    "project.evidence_binding",
    *(f"project.{name}" for name in sorted(RELATION_TYPES)),
)
MAX_NODES = 64
MAX_PATHS = 96


@dataclass(frozen=True)
class Summary:
    label: str
    kind: str
    group: str
    status: str | None = None
    archived: bool = False
    blocked: bool = False
    assessment: str | None = None
    stale: bool = False
    outcome: str | None = None
    requirement_revision: int | None = None


def _summary(session, node, snapshot):
    if not node.record_id:
        kind = node.ref.partition(":")[0]
        group = {
            "decision": "decisions",
            "runbook": "runbooks",
            "project": "projects",
            "credential_reference": "other",
        }.get(kind, "assets")
        return Summary(node.ref, kind, group)
    if not snapshot or node.instance != snapshot.instance_id:
        # Never load another project's workspace to label a graph neighbor.
        return Summary(f"{node.ref} · {node.record_id}", node.record_kind, "other")
    row = snapshot.by_id.get(node.record_id)
    if row is None or row.version != node.revision:
        raise CommandNotFound("Changed project record")
    data = snapshot.graph[row.id]
    kind = data.get("item_type", node.record_kind)
    label = f"{row.short_code or row.id} · {data['title']}"
    if node.record_kind != "item":
        return Summary(label, kind, "pages" if kind == "page" else "other", data.get("lifecycle"))
    derived = record_context(session, row, snapshot)
    status = derived["external"]["effective_status"]
    assessment = derived["assessment"] or {}
    proof = data.get("evidence") or {}
    group = {"blocker": "blockers", "decision": "decisions", "evidence": "evidence"}.get(kind)
    if not group:
        group = "closed" if status == "done" or data.get("archived") else "work"
    return Summary(
        label,
        kind,
        group,
        status,
        archived=data.get("archived", False),
        blocked=bool(derived["blockers"]),
        assessment=assessment.get("result"),
        stale=bool(assessment.get("stale")),
        outcome=proof.get("outcome"),
        requirement_revision=proof.get("requirement_revision"),
    )


def _project_results(session, principal, object_id, instance, result: Walk):
    snapshot = None
    if any(n.instance == instance and n.record_id for n in result.nodes):
        # The graph owns its transaction. Only enrich its exact, current local
        # records; never mix a replaced workspace or newer text into old paths.
        session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        project = read_project(session, read_access_for_principal(session, principal), object_id)
        if project.instance_id != instance:
            raise CommandNotFound("Changed project")
        snapshot = ProjectSnapshot(session, instance)
    summaries = {node: _summary(session, node, snapshot) for node in result.nodes}
    groups: dict[str, dict[Node, list[tuple[Step, ...]]]] = {}
    for path in result.paths:
        last = path[-1]
        node = last.source if last.incoming else last.target
        groups.setdefault(summaries[node].group, {}).setdefault(node, []).append(path)
    return summaries, groups


@router.get("/projects/{object_id}/context")
def project_context_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    record_id: Annotated[str | None, Query(min_length=1, max_length=36)] = None,
    direction: Literal["outgoing", "incoming"] = "outgoing",
):
    access = read_access_from_request(request)
    try:
        project = read_project(session, access, object_id)
        focus = _record(session, project, record_id) if record_id else None
    except CommandNotFound as exc:
        raise HTTPException(404, "Resource not found") from exc
    instance, revision, label = project.instance_id, project.revision, project.label
    focus_label = label
    if focus:
        record_id, revision = focus.id, focus.version
        title = json.loads(focus.data_json)["title"]
        focus_label = f"{focus.short_code or focus.id} · {title} · v{revision}"
    depth = 1 if direction == "incoming" else 2
    relations = RELATIONS if record_id else ("project.contains", *RELATIONS)
    ctx = dict(
        object_id=object_id,
        label=label,
        focus_label=focus_label,
        record_id=record_id,
        direction=direction,
        depth=depth,
        max_nodes=MAX_NODES,
        max_paths=MAX_PATHS,
        unavailable=True,
        **translation_context(request),
    )
    if graph_installed(session):
        engine = session.get_bind().engine
        session.rollback()  # Release the request connection before the graph read.
        try:
            result = query_graph(
                engine,
                access.principal,
                f"project:{object_id}",
                record_id=record_id or "",
                expected_instance=instance,
                expected_revision=revision,
                direction=direction,
                relations=relations,
                depth=depth,
                max_nodes=MAX_NODES,
                max_paths=MAX_PATHS,
            )
            summaries, groups = _project_results(
                session, access.principal, object_id, instance, result
            )
        except GraphStartNotFound as exc:
            raise HTTPException(404, "Resource not found") from exc
        except (CommandNotFound, ValueError):
            # A changed project or record cannot safely explain the old graph.
            pass
        else:
            ctx.update(
                unavailable=False, groups=groups, summaries=summaries, truncated=result.truncated
            )
    return templates.TemplateResponse(request, "project_context.html", ctx)
