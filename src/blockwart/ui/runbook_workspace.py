"""Runbook navigation built only from the browser actor's catalog projection."""

from collections import defaultdict
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from blockwart.domain.auth import Permission
from blockwart.domain.runbooks import iter_runbook_references
from blockwart.domain.search import SearchQuery, rank_match
from blockwart.schemas.catalog import CatalogObjectReadOut
from blockwart.services.graph import visible_relationships
from blockwart.services.queries import list_catalog_objects
from blockwart.services.read_access import ReadAccess
from blockwart.ui.object_detail import _runbook_detail_data
from blockwart.ui.runbook_forms import RUNBOOK_KIND, RUNBOOK_STATUS_OPTIONS

# Put the procedures most useful to an operator first.
_STATUS_ORDER = (
    "active",
    "approved",
    *(s for s in RUNBOOK_STATUS_OPTIONS if s not in {"active", "approved"}),
)


def runbook_query(request: Request) -> str:
    """Only carry rail filters across detail, editor and post/redirect/get links."""
    filters = {
        key: value
        for key in ("q", "runbook_status", "related_object")
        if (value := request.query_params.get(key, "").strip())
    }
    query = urlencode(filters)
    return f"?{query}" if query else ""


def _related_objects(
    session: Session, access: ReadAccess, objects: dict[str, CatalogObjectReadOut]
) -> dict[str, set[str]]:
    """Include canonical references, project backlinks and visible catalog edges."""
    links: dict[str, set[str]] = defaultdict(set)
    for ref, obj in objects.items():
        if obj.visibility != "detail":
            continue
        if obj.kind == RUNBOOK_KIND:
            links[ref].update(
                link.value for link in iter_runbook_references(obj.data) if link.value in objects
            )
        elif obj.kind == "project" and isinstance(
            targets := obj.data.get("related_runbooks"), list
        ):
            for target in targets:
                if isinstance(target, str) and target in objects:
                    links[target].add(ref)
    for edge in visible_relationships(session, access):
        for source, target in ((edge.from_ref, edge.to_ref), (edge.to_ref, edge.from_ref)):
            if source.startswith("runbook:") and target in objects:
                links[source].add(target)
    return links


def runbook_context(
    request: Request,
    session: Session,
    access: ReadAccess,
    object_id: str | None,
) -> dict:
    objects = {
        f"{obj.kind}:{obj.id}": obj
        for obj in sorted(list_catalog_objects(session, access), key=lambda o: o.label.casefold())
    }
    selected = objects.get(f"runbook:{object_id}") if object_id else None
    if object_id and selected is None:
        raise HTTPException(404, "Catalog object not found")

    links = _related_objects(session, access, objects)
    q = request.query_params.get("q", "").strip()
    status = request.query_params.get("runbook_status", "").strip()
    related = request.query_params.get("related_object", "").strip()
    query = SearchQuery(query=q)
    groups: dict[str, list[CatalogObjectReadOut]] = defaultdict(list)
    targets: set[str] = set()
    for ref, obj in objects.items():
        if obj.kind != RUNBOOK_KIND:
            continue
        readable = obj.visibility == "detail"
        state = obj.data.get("runbook_status") if readable else None
        if readable:
            targets.update(links[ref])
        if status and status != state:
            continue
        if related and (not readable or related not in links[ref]):
            continue
        if (
            rank_match(
                query,
                ref=ref,
                object_id=obj.id,
                label=obj.label,
                kind=obj.kind,
                summary=obj.summary if readable else None,
                data=obj.data if readable else None,
            )
            is not None
        ):
            groups[state if state in _STATUS_ORDER else ""].append(obj)

    ordered = [(s, groups[s]) for s in (*_STATUS_ORDER, "") if s in groups]
    if selected is None and ordered:
        selected = ordered[0][1][0]

    context = {
        "q": q,
        "runbook_status": status,
        "related_object": related,
        "statuses": _STATUS_ORDER,
        "targets": [(ref, obj) for ref, obj in objects.items() if ref in targets],
        "groups": ordered,
        "count": sum(len(items) for _, items in ordered),
        "selected": selected,
        "is_detail": object_id is not None,
        "can_create_runbook": access.principal.may_create_root_kind(RUNBOOK_KIND),
        "can_write": False,
        "filters": runbook_query(request),
    }
    if selected is not None and selected.visibility == "detail":
        book = _runbook_detail_data(selected.data, objects)
        refs = links[f"runbook:{selected.id}"]
        applies_to = {item["ref"] for item in book["applies_to_links"]}
        context.update(
            book=book,
            can_write=Permission.WRITE in selected.capabilities
            and selected.record_state == "valid",
            applies_to=[obj for ref, obj in objects.items() if ref in applies_to],
            projects=[obj for ref, obj in objects.items() if ref in refs and obj.kind == "project"],
            other_links=[
                obj
                for ref, obj in objects.items()
                if ref in refs and ref not in applies_to and obj.kind != "project"
            ],
        )
    return context
