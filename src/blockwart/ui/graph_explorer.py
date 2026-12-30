"""One authorized neighborhood per navigation; only its shortest proofs feed the map."""

from collections import Counter
from hashlib import sha256
from typing import Annotated, Literal
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import column, select, tuple_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.db.graph_history import graph_installed
from blockwart.domain.auth import Permission
from blockwart.domain.network_profiles import association, network_role
from blockwart.domain.projects import RELATED_OBJECT_MAX_LENGTH, RELATED_OBJECT_PATTERN
from blockwart.domain.security import redact_secret_values
from blockwart.models import CatalogObject, ProjectRecord
from blockwart.services.graph import Node
from blockwart.services.graph_query import GraphStartNotFound, graph_relations, query_graph
from blockwart.services.graph_walk import Path, Step
from blockwart.services.read_access import ReadAccess
from blockwart.ui.i18n import translation_context
from blockwart.ui.impact import Analysis, paths_by_destination
from blockwart.ui.object_icons import icon_key
from blockwart.ui.rendering import templates
from blockwart.ui.security import require_browser_read_access

router = APIRouter(include_in_schema=False)
_ROUTE = "/objects/graph/explore"
_MAX_DEPTH = 3
_MAX_NODES = 13
_MAX_PATHS = 20


def _key(node: Node) -> str:
    """A stable selection across reordering, not a grant or an exposed instance ID."""
    return sha256(f"{node.instance}:{node.record_id}".encode()).hexdigest()


def _detail_url(node: Node) -> str:
    key = quote(node.ref.partition(":")[2], safe="")
    if node.record_id:
        return f"/projects/{key}/workspace/record/{quote(node.record_id, safe='')}"
    return f"/objects/{key}"


def _captions(session: Session, nodes: tuple[Node, ...]) -> dict[Node, str]:
    """One bounded lookup of public labels for *exact* authorized object revisions.

    Never open record data. A changed or ambiguously named object keeps its ID.
    """
    objects = {(n.instance, n.revision): n for n in nodes if not n.record_id}
    if not objects:
        return {}
    rows = session.execute(
        select(CatalogObject.instance_id, CatalogObject.revision, CatalogObject.label).where(
            tuple_(CatalogObject.instance_id, CatalogObject.revision).in_(list(objects))
        )
    )
    labels = {
        objects[instance, revision]: redact_secret_values(label)
        for instance, revision, label in rows
    }
    counts = Counter(labels.values())
    return {node: label for node, label in labels.items() if counts[label] == 1}


def _network_labels(
    session: Session,
    nodes: tuple[Node, ...],
    paths: tuple[Path, ...],
    *,
    icon_keys: dict[Node, str] | None = None,
) -> tuple[dict[Node, str], dict[Step, str]]:
    """Collect network labels and optional icon keys in one revision-bound lookup."""
    kinds = ("network", "host", "system", "device") if icon_keys is not None else ("network",)
    objects = {
        (n.instance, n.revision): n
        for n in nodes
        if not n.record_id and n.ref.partition(":")[0] in kinds
    }
    if not objects:
        return {}, {}
    # The installed graph exposes this generated JSONB column. Do not fetch
    # whole documents (including addresses or unrelated extension data).
    document = column("graph_properties", JSONB)
    rows = session.execute(
        select(
            CatalogObject.instance_id,
            CatalogObject.revision,
            document[("network", "category")].astext.label("category"),
            document[("network", "topology_v1")].label("profile"),
            document["platform"].label("platform"),
            document["type"].label("type"),
            document["labels"].label("labels"),
            document["tags"].label("tags"),
            document[("hardware", "manufacturer")].label("manufacturer"),
            document[("hardware", "model")].label("model"),
            document[("hardware", "category")].label("hardware_category"),
            document[("device", "manufacturer")].label("device_manufacturer"),
            document[("device", "model")].label("device_model"),
            document[("device", "category")].label("device_category"),
        ).where(
            CatalogObject.kind.in_(kinds),
            tuple_(CatalogObject.instance_id, CatalogObject.revision).in_(list(objects)),
        )
    )
    networks = {}
    for row in rows:
        node = objects[row.instance_id, row.revision]
        kind = node.ref.partition(":")[0]
        if kind == "network":
            data = {"network": {"category": row.category, "topology_v1": row.profile}}
            networks[node] = data
        else:
            data = {
                "platform": row.platform,
                "type": row.type,
                "labels": row.labels,
                "tags": row.tags,
                "hardware": {
                    "manufacturer": row.manufacturer,
                    "model": row.model,
                    "category": row.hardware_category,
                },
                "device": {
                    "manufacturer": row.device_manufacturer,
                    "model": row.device_model,
                    "category": row.device_category,
                },
            }
        if icon_keys is not None:
            icon_keys[node] = icon_key(kind, data)
    roles = {node: network_role(data) for node, data in networks.items()}
    # Use canonical endpoints even for steps traversed in reverse. A stale
    # endpoint is not an unprofiled segment; leave its edges generic.
    links = {
        step: association(
            networks[step.source], step.relation.removeprefix("catalog."), networks[step.target]
        )
        for path in paths
        for step in path
        if step.source in networks and step.target in networks
    }
    return roles, links


def _start(session: Session, access: ReadAccess, ref: str, record: str) -> Node:
    kind, _, key = ref.partition(":")
    if not access.policy.can(Permission.READ, key) and not any(
        Permission.READ in a.permissions for a in access.policy.global_authorities
    ):
        raise GraphStartNotFound
    row = session.execute(
        select(CatalogObject.instance_id, CatalogObject.revision).where(
            CatalogObject.id == key, CatalogObject.kind == kind
        )
    ).one_or_none()
    if row is None:
        raise GraphStartNotFound
    if not record:
        return Node(row.instance_id, ref, row.revision)
    target = session.execute(
        select(ProjectRecord.kind, ProjectRecord.version).where(
            ProjectRecord.project_instance_id == row.instance_id, ProjectRecord.id == record
        )
    ).one_or_none()
    if target is None:
        raise GraphStartNotFound
    return Node(row.instance_id, ref, target.version, record, target.kind)


@router.get(_ROUTE)
def graph_explorer(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    access: Annotated[ReadAccess, Depends(require_browser_read_access)],
    start_ref: Annotated[
        str, Query(max_length=RELATED_OBJECT_MAX_LENGTH, pattern=RELATED_OBJECT_PATTERN)
    ],
    record_id: Annotated[str, Query(max_length=36)] = "",
    direction: Literal["both", "outgoing", "incoming"] = "both",
    relation: Annotated[str, Query(max_length=96)] = "",
    depth: Annotated[int, Query(ge=1, le=_MAX_DEPTH)] = 1,
    layout: Literal["map", "list"] = "map",
    anchor: Annotated[str, Query(max_length=64)] = "",
    selected: Annotated[str, Query(max_length=64)] = "",
):
    language = translation_context(request)
    relations = graph_relations()
    if relation and relation not in relations:
        raise HTTPException(422, "Invalid graph relation")
    if not graph_installed(session):
        raise HTTPException(503, language["t"]("impact.unavailable"))
    try:
        start = _start(session, access, start_ref, record_id)
        if anchor and _key(start) != anchor:
            raise GraphStartNotFound
        engine = session.get_bind().engine
        session.rollback()  # Release the request connection before the graph snapshot.
        result = query_graph(
            engine,
            access.principal,
            start_ref,
            record_id=record_id,
            direction=direction,
            relations=(relation,) if relation else (),
            depth=depth,
            max_nodes=_MAX_NODES,
            max_paths=_MAX_PATHS,
            timeout_ms=Analysis.timeout_ms,
            expected_instance=start.instance,
            expected_revision=start.revision,
        )
    except (GraphStartNotFound, ValueError) as exc:
        raise HTTPException(404, "Catalog object not found") from exc

    paths = paths_by_destination(result.paths)
    choice = next((node for node in paths if _key(node) == selected), None)
    nodes = (start, *paths)
    captions = _captions(session, nodes) if layout == "map" and paths else {}
    icon_keys: dict[Node, str] = {}
    roles, associations = _network_labels(session, nodes, result.paths, icon_keys=icon_keys)

    def link(node=start, **changes):
        options = {
            "start_ref": node.ref,
            "anchor": _key(node),
            "record_id": node.record_id,
            "direction": direction,
            "relation": relation,
            "depth": depth if node == start else 1,
            "layout": layout,
            "selected": _key(choice) if choice and node == start else "",
            **changes,
        }
        return _ROUTE + "?" + urlencode({k: v for k, v in options.items() if v})

    return templates.TemplateResponse(
        request,
        "graph_explorer.html",
        {
            **language,
            "start": start,
            "detail_url": _detail_url,
            "captions": captions,
            "roles": roles,
            "icon_keys": icon_keys,
            "associations": associations,
            "indices": {node: index for index, node in enumerate(nodes)},
            "key": _key,
            "link": link,
            "language_url": lambda lang: link(lang=lang),
            "paths": paths,
            "choice": choice,
            "direction": direction,
            "relation": relation,
            "relations": sorted(relations),
            "layout": layout,
            "depth": depth,
            "max_depth": _MAX_DEPTH,
            "max_nodes": _MAX_NODES,
            "max_paths": _MAX_PATHS,
            "timeout_ms": Analysis.timeout_ms,
            "truncated": result.truncated,
        },
    )
