"""MCP read handlers. Validation and transport live in server.py."""

from urllib.parse import quote

from blockwart.domain.audit_projection import valid_audit_selectors
from blockwart.mcp.tool_support import (
    JSON,
    Fetcher,
    Handler,
    Requester,
    ToolInputError,
    _clean_params,
    _legacy_page_payload,
    _required_object_ids,
    _required_string,
)


def search(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return _legacy_page_payload(
        fetch("/api/v1/objects", _clean_params(args, default_limit=10)),
        args=args,
        items_field="results",
    )


def get_object_context(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    context = fetch(f"/api/v1/objects/{quote(object_id, safe='')}", {})
    return {
        "query": object_id,
        "count": 1,
        "objects": [context],
    }


def get_object_contexts(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_ids = _required_object_ids(args, "object_ids")
    return request(
        "POST",
        "/api/v1/object-contexts",
        {
            "object_ids": object_ids,
            **{
                argument: args[argument]
                for argument in ("projection", "fields", "include_recent_comments")
                if argument in args
            },
        },
        {},
    )


def list_comments(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/comments",
        {
            "limit": args.get("limit", 20),
            "cursor": args.get("cursor"),
            "include_total": args.get("include_total", False),
        },
    )


def list_audit_events(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    params = {key: value for key, value in args.items() if key != "object_id"}
    if not valid_audit_selectors(params):
        raise ToolInputError("Invalid audit projection parameters")
    if args.get("projection") != "part":
        params.setdefault("limit", 50)
        params.setdefault("cursor", None)
        params.setdefault("include_total", False)
    return fetch(f"/api/v1/objects/{quote(object_id, safe='')}/audit-events", params)


def add_comment(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        f"/api/v1/objects/{quote(object_id, safe='')}/comments",
        {"body": _required_string(args, "body")},
        {
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def get_context(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return _legacy_page_payload(
        fetch("/api/v1/context", _clean_params(args, default_limit=5)),
        args=args,
        items_field="objects",
    )


def get_attention(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/attention",
        {
            "category": args.get("category"),
            "severity": args.get("severity"),
            "reason_code": args.get("reason_code"),
            "signal_state": args.get("signal_state"),
            "kind": args.get("kind"),
            "limit": args.get("limit", 50),
            "cursor": args.get("cursor"),
            "direction": args.get("direction", "asc"),
            "include_total": args.get("include_total", False),
        },
    )


def get_activity(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/activity",
        {
            "since": args.get("since"),
            "event_type": args.get("event_type"),
            "kind": args.get("kind"),
            "parent": args.get("parent"),
            "object_id": args.get("object_id"),
            "limit": args.get("limit", 50),
            "cursor": args.get("cursor"),
            "direction": args.get("direction", "desc"),
            "include_total": args.get("include_total", False),
        },
    )


def get_source_coverage(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/source-coverage",
        {
            "source": args.get("source"),
            "classification": args.get("classification"),
            "state": args.get("state"),
            "target_kind": args.get("target_kind"),
            "scope": args.get("scope", "mapped"),
            "limit": args.get("limit", 50),
            "cursor": args.get("cursor"),
            "direction": args.get("direction", "asc"),
            "include_total": args.get("include_total", False),
        },
    )


def query_graph(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    # The closed MCP schema uses the API's query keys; leave omitted defaults to the API.
    return fetch("/api/v1/graph", args)

def get_device_graph(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/device-graph",
        {},
    )


def get_network_topology(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/network-topology",
        {},
    )


def get_inventory(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch("/api/v1/inventory", args)


def get_network_path(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/network-path",
        {"destination": args["destination"]} if "destination" in args else {},
    )


HANDLERS: dict[str, Handler] = {
    "blockwart.search": search,
    "blockwart.get_object_context": get_object_context,
    "blockwart.get_object_contexts": get_object_contexts,
    "blockwart.list_comments": list_comments,
    "blockwart.list_audit_events": list_audit_events,
    "blockwart.add_comment": add_comment,
    "blockwart.get_context": get_context,
    "blockwart.get_attention": get_attention,
    "blockwart.get_activity": get_activity,
    "blockwart.get_source_coverage": get_source_coverage,
    "blockwart.query_graph": query_graph,
    "blockwart.get_device_graph": get_device_graph,
    "blockwart.get_network_topology": get_network_topology,
    "blockwart.get_inventory": get_inventory,
    "blockwart.get_network_path": get_network_path,
}
