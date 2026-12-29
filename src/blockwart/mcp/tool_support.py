"""Shared tool contracts and payload adapters for MCP handlers."""

from collections.abc import Callable
from typing import Any

from blockwart.domain.relationships import (
    RelationshipIntegrityError,
    validate_relationship_metadata,
)

JSON = dict[str, Any]
Fetcher = Callable[[str, dict[str, Any]], JSON]
Requester = Callable[[str, str, JSON, dict[str, str]], JSON]
Handler = Callable[[str, JSON, Fetcher, Requester], JSON]


class ToolInputError(ValueError):
    def __init__(
        self,
        message: str,
        details: list[dict[str, str | int | None]] | None = None,
    ) -> None:
        super().__init__(message)
        self.details = details or []


class UnknownToolError(ToolInputError):
    pass


class UpstreamError(RuntimeError):
    def __init__(
        self,
        code: str,
        public_message: str,
        correlation_id: str | None = None,
        details: list[dict[str, str | int | None]] | None = None,
    ) -> None:
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.correlation_id = correlation_id
        self.details = details or []


def _clean_params(args: JSON, *, default_limit: int) -> JSON:
    params = {
        "q": args.get("q"),
        "kind": args.get("kind"),
        "limit": args.get("limit", default_limit),
    }
    for name in (
        "match",
        "operational_only",
        "parent",
        "ip",
        "port",
        "endpoint_type",
        "protocol",
        "exposure",
        "status",
        "decision_status",
        "applies_to",
        "runbook_status",
        "runbook_risk",
        "project_category",
        "project_status",
        "related_object",
        "lifecycle",
        "health",
        "source_type",
        "stale",
        "cursor",
        "sort",
        "direction",
        "include_total",
        "projection",
        "fields",
        "include_recent_comments",
    ):
        if name in args:
            params[name] = args[name]
    return params


def _legacy_page_payload(
    payload: JSON,
    *,
    args: JSON,
    items_field: str,
) -> JSON:
    items = payload.get("items")
    if not isinstance(items, list):
        raise UpstreamError(
            "upstream_invalid_response",
            "Blockwart v1 API returned an invalid response.",
        )
    filters = {
        key: args[key]
        for key in (
            "match",
            "operational_only",
            "parent",
            "ip",
            "port",
            "endpoint_type",
            "protocol",
            "exposure",
            "status",
            "decision_status",
            "applies_to",
            "runbook_status",
            "runbook_risk",
            "project_category",
            "project_status",
            "related_object",
            "lifecycle",
            "health",
            "source_type",
            "stale",
        )
        if key in args
    }
    legacy_payload = {
        "query": args.get("q"),
        "kind": args.get("kind"),
        "filters": filters,
        "count": len(items),
        items_field: items,
        "next_cursor": payload.get("next_cursor"),
        "total": payload.get("total"),
        "sort": payload.get("sort"),
        "direction": payload.get("direction"),
    }
    if "projection" in payload:
        # A projected page publishes the versioned descriptor and the one
        # capability-set table its items key into. Dropping either would leave
        # an agent unable to resolve the effective permissions it was given.
        legacy_payload["projection"] = payload["projection"]
        legacy_payload["capability_sets"] = payload.get("capability_sets", {})
    return legacy_payload


def _required_string(args: JSON, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value:
        raise ToolInputError(f"{key} is required")
    return value


def _required_object(args: JSON, key: str) -> JSON:
    value = args.get(key)
    if not isinstance(value, dict):
        raise ToolInputError(f"{key} is required")
    return value


def _required_integer(args: JSON, key: str) -> int:
    value = args.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ToolInputError(f"{key} is required")
    return value


def _required_index(args: JSON, key: str) -> int:
    value = args.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ToolInputError(f"{key} is required")
    return value


def _required_object_ids(args: JSON, key: str) -> list[str]:
    value = args.get(key)
    if not isinstance(value, list) or not value:
        raise ToolInputError(f"{key} is required")
    if len(value) > 20:
        raise ToolInputError(f"{key} must contain at most 20 ids")
    object_ids: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ToolInputError(f"{key} must contain non-empty strings")
        if len(item) > 128:
            raise ToolInputError(f"{key} must not exceed the canonical id length")
        object_ids.append(item)
    return object_ids


def _self_contained_create_payload(
    command_payload: JSON,
    *,
    parent: JSON,
    requested_parent_id: str,
    requested_object: JSON,
    relation_type: str,
    parent_is_source: bool,
    relationship_metadata: JSON | None = None,
) -> JSON:
    catalog_object = command_payload.get("catalog_object")
    if not isinstance(catalog_object, dict):
        raise _invalid_upstream_response()

    requested_id = requested_object.get("id")
    requested_kind = requested_object.get("kind")
    object_id = catalog_object.get("id")
    object_kind = catalog_object.get("kind")
    revision = catalog_object.get("revision")
    etag = command_payload.get("etag")
    if (
        not isinstance(requested_id, str)
        or not isinstance(requested_kind, str)
        or object_id != requested_id
        or object_kind != requested_kind
        or isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or etag != f'"rev-{revision}"'
        or not isinstance(command_payload.get("changed"), bool)
        or not isinstance(command_payload.get("replayed"), bool)
    ):
        raise _invalid_upstream_response()

    parent_id = parent.get("id")
    parent_kind = parent.get("kind")
    parent_ref = parent.get("ref")
    if (
        not isinstance(parent_id, str)
        or parent_id != requested_parent_id
        or not isinstance(parent_kind, str)
        or parent_ref != f"{parent_kind}:{parent_id}"
    ):
        raise _invalid_upstream_response()

    # The command returns the current object, not the original edge. Reuse
    # the write validator on the same input rather than reading a later edit.
    try:
        metadata = validate_relationship_metadata(relation_type, relationship_metadata)
    except RelationshipIntegrityError:
        raise _invalid_upstream_response() from None
    object_ref = f"{object_kind}:{object_id}"
    from_ref, to_ref = (parent_ref, object_ref) if parent_is_source else (object_ref, parent_ref)
    return {
        **command_payload,
        "parent_ref": parent_ref,
        "relationship": {
            "from_ref": from_ref,
            "relation_type": relation_type,
            "to_ref": to_ref,
            "metadata": metadata,
        },
        "owner_assignment": {
            "principal": "authenticated_caller",
            "role": "owner",
            "scope": "self",
        },
        "revision": revision,
    }


def _self_contained_root_payload(
    command_payload: JSON,
    *,
    requested_object: JSON,
) -> JSON:
    catalog_object = command_payload.get("catalog_object")
    if not isinstance(catalog_object, dict):
        raise _invalid_upstream_response()

    requested_id = requested_object.get("id")
    requested_kind = requested_object.get("kind")
    object_id = catalog_object.get("id")
    object_kind = catalog_object.get("kind")
    revision = catalog_object.get("revision")
    etag = command_payload.get("etag")
    if (
        not isinstance(requested_id, str)
        or not isinstance(requested_kind, str)
        or object_id != requested_id
        or object_kind != requested_kind
        or isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or etag != f'"rev-{revision}"'
        or not isinstance(command_payload.get("changed"), bool)
        or not isinstance(command_payload.get("replayed"), bool)
        or not isinstance(catalog_object.get("parent_path"), list)
        or (not command_payload["replayed"] and catalog_object["parent_path"] != [])
    ):
        raise _invalid_upstream_response()

    return {
        **command_payload,
        "parent_ref": None,
        "owner_assignment": {
            "principal": "authenticated_caller",
            "role": "owner",
            "scope": "self",
        },
        "revision": revision,
    }


def _self_contained_service_credential_reference_payload(
    command_payload: JSON,
    *,
    requested_service_id: str,
    requested_access_method_index: int,
    requested_object: JSON,
) -> JSON:
    """Prove the upstream result is exactly the requested reference and link."""
    catalog_object = command_payload.get("credential_reference")
    owner_grant = command_payload.get("owner_grant")
    if not isinstance(catalog_object, dict) or not isinstance(owner_grant, dict):
        raise _invalid_upstream_response()

    requested_id = requested_object.get("id")
    object_id = catalog_object.get("id")
    revision = catalog_object.get("revision")
    service_revision = command_payload.get("service_revision")
    if (
        not isinstance(requested_id, str)
        or object_id != requested_id
        or catalog_object.get("kind") != "credential_reference"
        or catalog_object.get("parent_path") != []
        or isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or command_payload.get("etag") != f'"rev-{revision}"'
        or command_payload.get("service_id") != requested_service_id
        or isinstance(service_revision, bool)
        or not isinstance(service_revision, int)
        or service_revision < 2
        or command_payload.get("service_etag") != f'"rev-{service_revision}"'
        or command_payload.get("access_method_index") != requested_access_method_index
        or command_payload.get("link_path")
        != f"data.access_methods[{requested_access_method_index}].credential_references"
        or owner_grant.get("role") != "owner"
        or owner_grant.get("scope") != "self"
        or not isinstance(command_payload.get("changed"), bool)
        or not isinstance(command_payload.get("replayed"), bool)
    ):
        raise _invalid_upstream_response()

    return {
        **command_payload,
        "service_ref": f"service:{requested_service_id}",
        "owner_assignment": {
            "principal": "authenticated_caller",
            "role": "owner",
            "scope": "self",
        },
        "revision": revision,
    }


def _invalid_upstream_response() -> UpstreamError:
    return UpstreamError(
        "upstream_invalid_response",
        "Blockwart Agent API returned an invalid response.",
    )
