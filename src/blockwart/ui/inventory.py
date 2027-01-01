"""Translate the shared inventory query for the existing catalog shell."""

from collections import Counter
from typing import Any
from urllib.parse import urlencode

from fastapi import HTTPException, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session

from blockwart.schemas.inventory import InventoryQuery
from blockwart.services.home_inventory import home_inventory
from blockwart.services.queries import ExplorerReadModel
from blockwart.services.read_access import ReadAccess


def inventory_query(request: Request) -> InventoryQuery | None:
    params = request.query_params
    if params.get("view", "catalog") != "catalog" or not params.get("inventory"):
        return None
    try:
        return InventoryQuery.model_validate({
            k: v for k, v in params.items() if k in InventoryQuery.model_fields and v
        })
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Invalid inventory selector") from exc


def inventory_params(request: Request) -> list[tuple[str, str]]:
    query = inventory_query(request)
    if not query:
        return []
    return [
        (k, str(v)) for k, v in query.model_dump(exclude={"q", "kind"}).items()
        if (k == "active_only" and not v) or (k != "active_only" and v)
    ]


def inventory_context(
    session: Session, access: ReadAccess, query: InventoryQuery,
    explorer: ExplorerReadModel,
) -> dict[str, Any]:
    choices: dict[str, set[str]] = {}
    result = home_inventory(session, access, **query.criteria(), choices=choices)
    rows = result[query.inventory]
    fields = ["kind", "role", "room", "site", "network"]
    fields.extend(["exposure", "protocol", "port", "endpoint_type"])
    options: dict[str, list[str]] = {}
    for field in fields:
        values = choices.get(field, set())
        selected = getattr(query, field)
        if selected:
            values.add(str(selected))
        if values:
            options[field] = sorted(values, key=int if field == "port" else str.casefold)
    filters = [(k, v) for k, v in query.model_dump().items() if v and k != "active_only"]
    if not query.active_only:
        filters.append(("active_only", "false"))
    # Type links narrow this view, not the unfiltered catalog. One endpoint
    # row counts once even when several rows share the same service.
    kinds = options.pop("kind", [])
    other_filters = [(k, v) for k, v in filters if k != "kind"]
    assets = explorer["assets"]
    return {
        "inventory_kinds": kinds,
        "kind_links": {
            kind: "/?" + urlencode(other_filters + ([("kind", kind)] if kind else []))
            for kind in ["", *kinds]
        },
        "health_counts": Counter(assets[row["ref"]].get("health") for row in rows),
        "inventory_query": query,
        "inventory_options": options,
        "inventory_rows": rows,
        "list_search": True,
        "detail_query_string": urlencode([("view", "catalog"), *filters]),
        "selected_asset_ref": "",
    }
