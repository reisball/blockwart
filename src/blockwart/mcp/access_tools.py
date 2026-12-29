"""MCP access handlers. Validation and transport live in server.py."""

from urllib.parse import quote

from blockwart.mcp.tool_support import (
    JSON,
    Fetcher,
    Handler,
    Requester,
    _required_integer,
    _required_string,
)


def get_object_access(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/access",
        {},
    )


def search_principals(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/access/principals",
        {
            "q": _required_string(args, "query"),
            "limit": args.get("limit", 20),
        },
    )


def list_admin_principals(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/admin/principals",
        {
            "q": args.get("query"),
            "principal_type": args.get("principal_type"),
            "active": args.get("active"),
            "limit": args.get("limit", 100),
            "cursor": args.get("cursor"),
        },
    )


def get_admin_principal(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    principal_id = _required_string(args, "principal_id")
    return fetch(
        f"/api/v1/admin/principals/{quote(principal_id, safe='')}",
        {"projection": args["projection"]} if "projection" in args else {},
    )


def list_own_direct_grants(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return fetch(
        "/api/v1/auth/me/direct-grants",
        {
            "role": args.get("role"),
            "limit": args.get("limit", 100),
            "cursor": args.get("cursor"),
        },
    )


def list_admin_principal_assignments(
    name: str, args: JSON, fetch: Fetcher, request: Requester
) -> JSON:
    principal_id = _required_string(args, "principal_id")
    return fetch(
        f"/api/v1/admin/principals/{quote(principal_id, safe='')}/assignments",
        {
            "assignment_type": args.get("assignment_type", "effective"),
            "limit": args.get("limit", 20),
            "cursor": args.get("cursor"),
        },
    )


def preview_grant_scope(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return fetch(
        f"/api/v1/objects/{quote(object_id, safe='')}/access/preview",
        {
            "scope": _required_string(args, "scope"),
            **({"role": args["role"]} if "role" in args else {}),
        },
    )


def create_grant(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        f"/api/v1/objects/{quote(object_id, safe='')}/access/grants",
        {
            "principal_id": _required_string(args, "principal_id"),
            "role": _required_string(args, "role"),
            "scope": _required_string(args, "scope"),
        },
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def update_grant(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "PUT",
        (
            f"/api/v1/objects/{quote(object_id, safe='')}/access/grants/"
            f"{_required_integer(args, 'grant_id')}"
        ),
        {
            "role": _required_string(args, "role"),
            "scope": _required_string(args, "scope"),
        },
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def revoke_grant(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "DELETE",
        (
            f"/api/v1/objects/{quote(object_id, safe='')}/access/grants/"
            f"{_required_integer(args, 'grant_id')}"
        ),
        {},
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def adopt_ownerless_object(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        f"/api/v1/objects/{quote(object_id, safe='')}/access/adoption",
        {"principal_id": _required_string(args, "principal_id")},
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


HANDLERS: dict[str, Handler] = {
    "blockwart.get_object_access": get_object_access,
    "blockwart.search_principals": search_principals,
    "blockwart.list_admin_principals": list_admin_principals,
    "blockwart.get_admin_principal": get_admin_principal,
    "blockwart.list_own_direct_grants": list_own_direct_grants,
    "blockwart.list_admin_principal_assignments": list_admin_principal_assignments,
    "blockwart.preview_grant_scope": preview_grant_scope,
    "blockwart.create_grant": create_grant,
    "blockwart.update_grant": update_grant,
    "blockwart.revoke_grant": revoke_grant,
    "blockwart.adopt_ownerless_object": adopt_ownerless_object,
}
