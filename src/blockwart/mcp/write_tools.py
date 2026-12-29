"""MCP write handlers. Validation and transport live in server.py."""

from urllib.parse import quote

from blockwart.mcp.tool_support import (
    JSON,
    Fetcher,
    Handler,
    Requester,
    ToolInputError,
    _required_index,
    _required_object,
    _required_string,
    _self_contained_create_payload,
    _self_contained_root_payload,
    _self_contained_service_credential_reference_payload,
)


def credential_safe(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        "/api/v1/objects/" + quote(object_id, safe="") + "/safe",
        {k: v for k, v in args.items() if k != "object_id"},
        {},
    )


def create_child(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    parent_id = _required_string(args, "parent_id")
    requested_object = _required_object(args, "object")
    command_payload = request(
        "POST",
        f"/api/v1/objects/{quote(parent_id, safe='')}/children",
        requested_object,
        {
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )
    parent = fetch(f"/api/v1/objects/{quote(parent_id, safe='')}", {})
    return _self_contained_create_payload(
        command_payload,
        parent=parent,
        requested_parent_id=parent_id,
        requested_object=requested_object,
        relation_type="hosts",
        parent_is_source=True,
    )


def create_root(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    requested_object = _required_object(args, "object")
    command_payload = request(
        "POST",
        "/api/v1/roots",
        requested_object,
        {
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )
    return _self_contained_root_payload(
        command_payload,
        requested_object=requested_object,
    )


def _link_condition(args: JSON) -> dict[str, str]:
    if "if_links_match" not in args:
        return {}
    tag = _required_string(args, "if_links_match")
    if len(tag) != 64 or any(c not in "0123456789abcdef" for c in tag):
        raise ToolInputError("invalid if_links_match")
    return {"If-Links-Match": tag}


def update_object(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "PUT",
        f"/api/v1/objects/{quote(object_id, safe='')}",
        _required_object(args, "object"),
        {
            "If-Match": _required_string(args, "if_match"),
            **_link_condition(args),
            "X-Blockwart-Channel": "mcp",
        },
    )


def preview_object_update(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "POST",
        f"/api/v1/objects/{quote(object_id, safe='')}/update-preview",
        _required_object(args, "object"),
        {
            "If-Match": _required_string(args, "if_match"),
            **_link_condition(args),
            "X-Blockwart-Channel": "mcp",
        },
    )


def service_version(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    path = f"/api/v1/objects/{quote(object_id, safe='')}/service-version"
    action = args["action"]
    if action == "read":
        return fetch(path, {})
    return request(
        "POST",
        path + ("-preview" if action == "preview" else ""),
        {"running_version": args["running_version"]},
        {"If-Match": _required_string(args, "if_match"), "X-Blockwart-Channel": "mcp"},
    )


def object_rename(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    suffix = "rename-preview" if name == "blockwart.preview_object_rename" else "rename"
    return request(
        "POST",
        f"/api/v1/objects/{quote(object_id, safe='')}/{suffix}",
        {"new_label": _required_string(args, "new_label")},
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def delete_object(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    return request(
        "DELETE",
        f"/api/v1/objects/{quote(object_id, safe='')}",
        {},
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def relationship_batch(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    return request("POST", "/api/v1/relationship-batch", args, {"X-Blockwart-Channel": "mcp"})


def relationship(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    object_id = _required_string(args, "object_id")
    body: JSON = {
        "from_ref": _required_string(args, "from_ref"),
        "relation_type": _required_string(args, "relation_type"),
        "to_ref": _required_string(args, "to_ref"),
    }
    metadata = args.get("metadata")
    if metadata:
        body["metadata"] = metadata
    return request(
        "POST" if name == "blockwart.create_relationship" else "DELETE",
        f"/api/v1/objects/{quote(object_id, safe='')}/relationships",
        body,
        {
            "If-Match": _required_string(args, "if_match"),
            "X-Blockwart-Channel": "mcp",
        },
    )


def create_attached_device(name: str, args: JSON, fetch: Fetcher, request: Requester) -> JSON:
    parent_id = _required_string(args, "parent_id")
    requested_device = _required_object(args, "device")
    body = {
        "device": requested_device,
    }
    metadata = args.get("metadata")
    if metadata:
        body["metadata"] = metadata
    command_payload = request(
        "POST",
        f"/api/v1/objects/{quote(parent_id, safe='')}/attached-devices",
        body,
        {
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )
    parent = fetch(f"/api/v1/objects/{quote(parent_id, safe='')}", {})
    return _self_contained_create_payload(
        command_payload,
        parent=parent,
        requested_parent_id=parent_id,
        requested_object=requested_device,
        relation_type="attached_to",
        relationship_metadata=metadata,
        parent_is_source=False,
    )


def create_service_credential_reference(
    name: str, args: JSON, fetch: Fetcher, request: Requester
) -> JSON:
    service_id = _required_string(args, "service_id")
    access_method_index = _required_index(args, "access_method_index")
    requested_reference = _required_object(args, "credential_reference")
    command_payload = request(
        "POST",
        f"/api/v1/objects/{quote(service_id, safe='')}/credential-references",
        {
            "access_method_index": access_method_index,
            "credential_reference": requested_reference,
        },
        {
            "If-Match": _required_string(args, "if_match"),
            "Idempotency-Key": _required_string(args, "idempotency_key"),
            "X-Blockwart-Channel": "mcp",
        },
    )
    return _self_contained_service_credential_reference_payload(
        command_payload,
        requested_service_id=service_id,
        requested_access_method_index=access_method_index,
        requested_object=requested_reference,
    )


HANDLERS: dict[str, Handler] = {
    "blockwart.credential_safe": credential_safe,
    "blockwart.create_child": create_child,
    "blockwart.create_root": create_root,
    "blockwart.update_object": update_object,
    "blockwart.preview_object_update": preview_object_update,
    "blockwart.preview_object_rename": object_rename,
    "blockwart.rename_object": object_rename,
    "blockwart.service_version": service_version,
    "blockwart.delete_object": delete_object,
    "blockwart.relationship_batch": relationship_batch,
    "blockwart.create_relationship": relationship,
    "blockwart.delete_relationship": relationship,
    "blockwart.create_attached_device": create_attached_device,
    "blockwart.create_service_credential_reference": create_service_credential_reference,
}
