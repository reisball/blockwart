"""One service-local publication per submission, bound to the service ETag."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from starlette.datastructures import FormData

from blockwart.domain.object_schema import is_safe_external_http_url
from blockwart.domain.publications import (
    MAX_PUBLICATION_PATH,
    MAX_PUBLICATIONS,
    PUBLICATION_AUTH,
    PUBLICATION_ENDPOINTS,
    PUBLICATION_KEYS,
    PUBLICATION_PATHS,
    PUBLICATION_TLS,
    publication_endpoints,
    read_publications,
    valid_publication_path,
)
from blockwart.services.queries import CatalogDetailReadModel
from blockwart.ui.form_errors import LocalizedFormError


def _endpoint_label(endpoint: Mapping[str, Any], slot: int, key: str) -> str:
    """Identify the endpoint row without copying credentials, query or fragment."""
    label = f"{slot + 1} · {key}"
    url = endpoint.get("url")
    if is_safe_external_http_url(url):
        parsed = urlsplit(url)
        path = parsed.path if valid_publication_path(parsed.path) else ""
        label += f" · {parsed.scheme}://{parsed.netloc}{path}"
    return label


def publication_context(
    model: CatalogDetailReadModel,
    selected: str,
    submitted: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    obj = model.catalog_object
    data = obj.data
    rules = read_publications(data)
    slots = publication_endpoints(data)
    # The detail projection already applies access decisions. A candidate is
    # never promoted to a stored or globally unique proxy, even if only one
    # incoming source is readable.
    incoming = [
        edge for edge in model.relationship_groups.get("inbound", ())
        if edge["relation_type"] == "exposes"
    ]
    peer = model.object_map.get(incoming[0]["other_ref"]) if len(incoming) == 1 else None
    proxy = None
    if peer and peer.visibility == "detail" and peer.kind == "service" and peer.id != obj.id:
        proxy = {"id": peer.id, "label": peer.label}
    rows = {str(index): row for index, row in enumerate(rules)}
    if submitted:
        draft = dict(submitted[0])
        selected = draft.get("publication_index", "")
        for field in PUBLICATION_PATHS:
            value = draft.get(field, "")
            # Keep correctable relative paths, but never reflect a rejected URL.
            if not valid_publication_path(value) and not valid_publication_path("/" + value):
                draft.pop(field, None)
    else:
        draft = rows.get(selected, {})
    can_add = len(rules) < MAX_PUBLICATIONS
    return {
        "choices": {
            key: _endpoint_label(data["endpoints"][i], i, key) for key, i in slots.items()
        },
        "proxy": proxy,
        "rules": rules,
        "draft": draft,
        "index": selected if selected in rows else "",
        "valid_selection": selected in rows or (selected == "new" and can_add),
        "can_add": can_add,
        "options": {"tls": sorted(PUBLICATION_TLS), "auth": sorted(PUBLICATION_AUTH)},
        "max_path": MAX_PUBLICATION_PATH,
    }


def publication_draft(form: FormData) -> dict[str, str]:
    return {
        field: str(form.get(field) or "")
        for field in (*PUBLICATION_KEYS, "publication_index", "operation")
    }


def apply_publication(
    data: dict[str, Any], draft: dict[str, str], translator: Any,
) -> None:
    """Mutate only a detached copy; CatalogObjectIn checks the final document."""
    rules = data.get("publications", [])
    index = draft["publication_index"]
    if index != "new" and index not in {str(i) for i in range(len(rules))}:
        raise LocalizedFormError(translator("publication.invalid"))
    if draft["operation"] == "remove" and index != "new":
        rules.pop(int(index))
        if not rules:
            data.pop("publications")
        return
    if draft["operation"] != "save":
        raise LocalizedFormError(translator("publication.invalid"))
    slots = publication_endpoints(data)
    for field in PUBLICATION_ENDPOINTS:
        key = draft[field]
        if key not in slots:
            raise LocalizedFormError(translator("publication.endpoints_required"))
        # Only the two chosen declarations may acquire IDs. Never expand sparse
        # URLs, promote access methods or rewrite other endpoint metadata.
        data["endpoints"][slots[key]]["id"] = key
    if any(
        draft[field] and not valid_publication_path(draft[field]) for field in PUBLICATION_PATHS
    ):
        raise LocalizedFormError(translator("publication.path_help"))
    row = {key: draft[key] for key in PUBLICATION_KEYS if draft[key]}
    if index == "new":
        rules.append(row)
    else:
        rules[int(index)] = row
    data["publications"] = rules
