"""MCP project handlers. Validation and transport live in server.py."""

from urllib.parse import quote

from blockwart.mcp.tool_support import (
    JSON,
    Fetcher,
    Handler,
    Requester,
    ToolInputError,
    _required_string,
)


def list_projects(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/projects",
        {
            "project_category": args.get("project_category"),
            "project_status": args.get("project_status"),
            "limit": args.get("limit", 50),
            "cursor": args.get("cursor"),
            "sort": args.get("sort", "last_activity"),
            "direction": args.get("direction", "desc"),
            "include_total": args.get("include_total", False),
            **{key: args[key] for key in ("projection", "max_result_bytes") if key in args},
        },
    )


def search_workspaces(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch("/api/v1/workspace/search", args)


def project_collection(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    root = f"/api/v1/projects/{quote(args['object_id'], safe='')}/workspace"
    if name == "blockwart.list_project_records":
        suffix = args["kind"]
    elif name == "blockwart.list_project_record_history":
        suffix = f"history/{quote(args['record_id'], safe='')}"
    else:
        suffix = "search"
    return fetch(
        f"{root}/{suffix}",
        {
            key: value
            for key, value in args.items()
            if key not in {"object_id", "record_id", "kind"}
        },
    )


def project_record(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    root = f"/api/v1/projects/{quote(args['object_id'], safe='')}/workspace"
    record_id = quote(args.get("record_id", ""), safe="")
    if name == "blockwart.get_project_record":
        if "link_direction" in args:
            return fetch(
                f"{root}/research-links/{record_id}",
                {
                    "direction": args["link_direction"],
                    "limit": args.get("limit", 20),
                    **{key: args[key] for key in ("cursor", "version") if key in args},
                },
            )
        if {"limit", "cursor", "version"} & args.keys():
            raise ToolInputError("limit, cursor and version require link_direction")
        payload = fetch(f"{root}/record/{record_id}", {})
    elif name == "blockwart.get_project_overview":
        payload = fetch(f"{root}/overview", {})
    elif name == "blockwart.list_project_record_events":
        payload = fetch(
            f"{root}/events/{record_id}",
            {k: v for k, v in args.items() if k in {"kind", "limit", "cursor"}},
        )
    else:
        body = (
            args["action"]
            if name == "blockwart.act_on_project_record"
            else {k: args[k] for k in ("field", "index", "text")}
        )
        path = (
            f"actions/{record_id}" if name == "blockwart.act_on_project_record" else "import-legacy"
        )
        payload = request(
            "POST",
            f"{root}/{path}",
            body,
            {
                "If-Match": args["if_match"],
                "Idempotency-Key": args["idempotency_key"],
                "X-Blockwart-Channel": "mcp",
            },
        )
    return payload


def save_project_record(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    root = f"/api/v1/projects/{quote(args['object_id'], safe='')}/workspace"
    record = args["record"]
    collection = record["kind"]
    if collection == "research_link":
        if "record_id" in args:
            raise ToolInputError("research_link does not accept record_id")
        collection = "research-links"
    suffix = f"/{quote(args['record_id'], safe='')}" if args.get("record_id") else ""
    return request(
        "PUT" if suffix else "POST",
        f"{root}/{collection}{suffix}",
        record,
        {
            "If-Match": args["if_match"],
            "Idempotency-Key": args["idempotency_key"],
            "X-Blockwart-Channel": "mcp",
        },
    )


def list_project_chronology(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/projects/{quote(object_id, safe='')}/chronology",
        {
            "limit": args.get("limit", 20),
            "cursor": args.get("cursor"),
            "include_total": args.get("include_total", False),
        },
    )


def append_project_chronology(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        f"/api/v1/projects/{quote(object_id, safe='')}/chronology",
        {
            "kind": _required_string(args, "kind"),
            "body": _required_string(args, "body"),
        },
        {
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )


HANDLERS: dict[str, Handler] = {
    "blockwart.list_projects": list_projects,
    "blockwart.search_workspaces": search_workspaces,
    "blockwart.list_project_records": project_collection,
    "blockwart.list_project_record_history": project_collection,
    "blockwart.search_project_workspace": project_collection,
    "blockwart.get_project_record": project_record,
    "blockwart.get_project_overview": project_record,
    "blockwart.list_project_record_events": project_record,
    "blockwart.act_on_project_record": project_record,
    "blockwart.import_project_legacy": project_record,
    "blockwart.save_project_record": save_project_record,
    "blockwart.list_project_chronology": list_project_chronology,
    "blockwart.append_project_chronology": append_project_chronology,
}
