"""Shared object field definitions and value adapters."""

import re
from collections.abc import Mapping
from typing import Any

from blockwart.domain.interfaces import DEFAULT_ACCESS_TYPE, normalize_interface_data
from blockwart.domain.relationships import (
    LINK_KINDS,
    RELATIONSHIP_TYPES,
    UPLINK_MODES,
)
from blockwart.domain.ui_schema import (
    UiTypeSchema,
)
from blockwart.schemas.catalog import (
    ENDPOINT_TYPE_OPTIONS,
    OBJECT_STATUSES,
    PUBLIC_OBJECT_KINDS,
    CatalogObjectOut,
)
from blockwart.services.queries import (
    RelatedRelationshipReadModel,
)
from blockwart.ui.project_forms import (
    project_form_values,
)
from blockwart.ui.runbook_forms import (
    runbook_form_values,
)

OBJECT_KINDS = (*PUBLIC_OBJECT_KINDS, "runbook", "decision", "project")
RUNBOOK_KIND = "runbook"
DECISION_KIND = "decision"

# Existing references have detail/edit forms, but remain outside generic creation.
REFERENCE_UI_SCHEMA = UiTypeSchema(
    kind="credential_reference",
    primary_name_label_key="field.primary_name.credential_reference.label",
    primary_name_storage="label",
    supports_platform=False,
    fields=("kind", "object_id", "primary_name", "status", "summary"),
    create_fields=(),
    panels=(),
)
CATALOG_KINDS = (*OBJECT_KINDS, REFERENCE_UI_SCHEMA.kind)
PROJECT_KIND = "project"
DECISION_TEXT_FIELDS = ("context", "decision", "rationale")
DECISION_TIMESTAMP_FIELDS = ("decided_at", "effective_at", "review_after")
DECISION_TEXT_LIST_FIELDS = ("alternatives", "consequences")
DECISION_REFERENCE_LIST_FIELDS = (
    "applies_to",
    "related_projects",
    "related_runbooks",
    "related_decisions",
    "supersedes",
)
PROJECT_FORM_KEYS = tuple(project_form_values({}))
RUNBOOK_FORM_KEYS = tuple(runbook_form_values({}))
OBJECT_STATUSES_UI = OBJECT_STATUSES
RELATION_TYPES = RELATIONSHIP_TYPES
PATH_RELATIONS = {"member_of": "memberships", "routes_via": "routes"}
PLATFORM_TYPES = ("LXC", "VM", "WSL")
SAFE_DATA_JSON_FALLBACK = '{\n  "schema_version": 1\n}'
HARDWARE_OBJECT_KINDS = {"host", "system"}
DEVICE_OBJECT_KIND = "device"
ATTACHMENT_RELATION_TYPE = "attached_to"
NETWORK_ADDRESS_EDIT_KINDS = {"host", "system", "network"}
NETWORK_PORT_EDIT_KINDS: set[str] = set()
NETWORK_ENDPOINT_EDIT_KINDS = {"host", "system", "network", "service"}
SERVICE_INFORMATION_OBJECT_KINDS = {"service"}
ENDPOINT_TYPES = ENDPOINT_TYPE_OPTIONS
DEVICE_LINK_KINDS = tuple(sorted(LINK_KINDS))
NETWORK_LINK_MODES = tuple(sorted(UPLINK_MODES))


def _split_form_lines(value: str | None) -> list[str]:
    if value is None:
        return []
    return [line for raw in value.splitlines() if (line := raw.strip())]


def _decision_form_values(data: Mapping[str, Any]) -> dict[str, str]:
    values = {
        field_name: str(data.get(field_name) or "")
        for field_name in (
            "decision_status",
            *DECISION_TEXT_FIELDS,
            *DECISION_TIMESTAMP_FIELDS,
            "superseded_by",
        )
    }
    for field_name in (*DECISION_TEXT_LIST_FIELDS, *DECISION_REFERENCE_LIST_FIELDS):
        raw = data.get(field_name)
        values[field_name] = (
            "\n".join(str(item) for item in raw if isinstance(item, str))
            if isinstance(raw, list)
            else ""
        )
    return values


def _display_access_methods(
    catalog_object: CatalogObjectOut,
    relationship_groups: dict[str, list[RelatedRelationshipReadModel]],
    object_map: dict[str, CatalogObjectOut],
) -> list[dict[str, Any]]:
    methods = _access_methods(
        catalog_object.data,
        source_kind=catalog_object.kind,
        source_label=catalog_object.label,
        source_ref=f"{catalog_object.kind}:{catalog_object.id}",
    )
    if catalog_object.kind != "system":
        return methods
    for relationship in relationship_groups.get("outbound", []):
        if relationship.get("relation_type") != "hosts":
            continue
        service = object_map.get(relationship.get("to_ref", ""))
        if service is None or service.kind != "service":
            continue
        methods.extend(
            _access_methods(
                service.data,
                source_kind="service",
                source_label=service.label,
                source_ref=f"service:{service.id}",
            )
        )
    return methods


def _access_methods(
    data: Mapping[str, Any],
    *,
    source_kind: str,
    source_label: str,
    source_ref: str,
) -> list[dict[str, Any]]:
    methods = _list_of_mappings(data.get("access_methods"))
    # Resolve ID-only rows for display without persisting synthesized aliases.
    resolved = methods
    if any(method.get("endpoint_id") and not method.get("endpoint") for method in methods):
        resolved = normalize_interface_data(dict(data), kind=source_kind).data["access_methods"]
    return [
        {
            "type": str(method.get("type") or DEFAULT_ACCESS_TYPE),
            "endpoint": str(resolved[index].get("endpoint") or "").strip(),
            "auth_mode": str(method.get("auth_mode") or "unknown"),
            "source_kind": source_kind,
            "source_label": source_label,
            "source_ref": source_ref,
            "index": index,
        }
        for index, method in enumerate(methods)
    ]


def _endpoint_form_type(endpoint: Mapping[str, Any]) -> str:
    """Compare submissions against the same selection shown for sparse rows."""
    stored = str(endpoint.get("type") or "").strip()
    display = stored or endpoint.get("name") or endpoint.get("label")
    return _normalize_endpoint_type(display) or stored


def _endpoint_type_options(endpoint: Mapping[str, Any]) -> tuple[str, ...]:
    # Only the stored row can extend the editor choices, never a submitted draft.
    current = _endpoint_form_type(endpoint)
    if current and current not in ENDPOINT_TYPES:
        return (*ENDPOINT_TYPES, current)
    return ENDPOINT_TYPES


def _normalize_endpoint_type(value: object, options: tuple[str, ...] = ENDPOINT_TYPES) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"[^a-z0-9]+", "", raw.lower())
    aliases = {
        "web": "Web",
        "webui": "Web",
        "ui": "Web",
        "rest": "REST API",
        "restapi": "REST API",
        "api": "REST API",
        "apibase": "REST API",
        "managementapi": "REST API",
        "lanmanagementapi": "REST API",
        "publicmanagementapi": "REST API",
        "mcp": "MCP",
        "hec": "HEC",
        "ssh": "SSH",
    }
    return aliases.get(compact, raw if raw in options else "")


def _padded_mappings(value: Any, count: int) -> list[dict[str, Any]]:
    items = [dict(item) for item in _list_of_mappings(value)]
    while len(items) < count:
        items.append({})
    return items[:count]


def _list_of_mappings(value: Any) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]
