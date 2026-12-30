"""Presentation context for object details and navigation."""

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import Request
from pydantic import ValidationError

from blockwart.domain.asset_state import (
    ASSET_HEALTH_VALUES,
    ASSET_LIFECYCLES,
    ENVIRONMENT_VALUES,
)
from blockwart.domain.auth import GrantScope, Permission, Role
from blockwart.domain.comment_markdown import render_comment_source
from blockwart.domain.decisions import (
    DECISION_SOURCE_TYPE_VALUES,
    DECISION_STATUS_VALUES,
)
from blockwart.domain.monitoring import MONITORING_PROVIDER_VALUES
from blockwart.domain.network_profiles import NETWORK_ROLES, association, network_role
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    DEVICE_CATEGORIES,
    INSTALLED_SOFTWARE_KINDS,
    NETWORK_CATEGORIES,
    is_absolute_http_url,
)
from blockwart.domain.projects import project_category_fields
from blockwart.domain.relationships import NETWORK_DEVICE_CATEGORIES
from blockwart.domain.release_monitoring import (
    RELEASE_PROVIDER_VALUES,
)
from blockwart.domain.service_components import (
    SERVICE_COMPONENT_ROLE_VALUES,
    service_components_view,
)
from blockwart.domain.ui_schema import (
    schema_field_payload,
    ui_schema_payload,
)
from blockwart.schemas.catalog import (
    CatalogObjectIn,
    CatalogObjectOut,
)
from blockwart.services.audit import UNKNOWN_AUDIT_SUMMARY
from blockwart.services.command_support import form_links_tag
from blockwart.services.commands import (
    revision_etag,
)
from blockwart.services.credential_safe import MAX_VERSIONS, PRESETS
from blockwart.services.queries import (
    CatalogDetailReadModel,
    preferred_attachments,
    primary_name_value,
)
from blockwart.services.reference_navigation import service_references
from blockwart.ui.i18n import translation_context
from blockwart.ui.link_coverage import link_coverage
from blockwart.ui.object_fields import (
    ATTACHMENT_RELATION_TYPE,
    CATALOG_KINDS,
    DECISION_KIND,
    DECISION_REFERENCE_LIST_FIELDS,
    DEVICE_LINK_KINDS,
    DEVICE_OBJECT_KIND,
    ENDPOINT_TYPES,
    HARDWARE_OBJECT_KINDS,
    NETWORK_ADDRESS_EDIT_KINDS,
    NETWORK_ENDPOINT_EDIT_KINDS,
    NETWORK_LINK_MODES,
    NETWORK_PORT_EDIT_KINDS,
    OBJECT_KINDS,
    OBJECT_STATUSES_UI,
    PLATFORM_TYPES,
    PROJECT_KIND,
    REFERENCE_UI_SCHEMA,
    RELATION_TYPES,
    RUNBOOK_KIND,
    SERVICE_INFORMATION_OBJECT_KINDS,
    _decision_form_values,
    _display_access_methods,
    _endpoint_form_type,
    _endpoint_type_options,
    _list_of_mappings,
    _padded_mappings,
    _split_form_lines,
)
from blockwart.ui.project_forms import (
    PROJECT_CATEGORY_OPTIONS,
    PROJECT_EVIDENCE_GRADE_OPTIONS,
    PROJECT_MANAGED_BY_KIND_OPTIONS,
    PROJECT_REFERENCE_KIND_OPTIONS,
    PROJECT_REFERENCE_LIST_FIELDS,
    PROJECT_SOURCE_TYPE_OPTIONS,
    PROJECT_STATUS_OPTIONS,
    PROJECT_TABLES,
    PROJECT_TEXT_LIST_FIELDS,
    PROJECT_TIMELINE_TYPE_OPTIONS,
    blank_project_rows,
    canonical_project_rows,
    project_form_values,
    split_form_lines,
)
from blockwart.ui.runbook_forms import (
    RUNBOOK_CHANGE_FALLBACK_OPTIONS,
    RUNBOOK_REFERENCE_LIST_FIELDS,
    RUNBOOK_RISK_OPTIONS,
    RUNBOOK_SOURCE_TYPE_OPTIONS,
    RUNBOOK_STATUS_OPTIONS,
    RUNBOOK_TABLES,
    RUNBOOK_TEXT_LIST_FIELDS,
    blank_runbook_rows,
    canonical_runbook_rows,
    runbook_form_values,
    runbook_has_legacy_rows,
)
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
)


def _metadata_timestamp(value: str | None, translator: Any) -> str:
    if not value:
        return "-"
    parsed = _parse_timestamp(value)
    if parsed is None:
        return value
    exact = translator(
        "timestamp.exact",
        value=parsed.strftime("%Y-%m-%d %H:%M"),
    )
    return f"{exact} · {_relative_timestamp(parsed, translator)}"


def _parse_timestamp(value: str) -> datetime | None:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def _relative_timestamp(value: datetime, translator: Any) -> str:
    now = datetime.now(UTC).replace(tzinfo=None)
    delta_seconds = int((now - value).total_seconds())
    if delta_seconds < 0:
        return translator("timestamp.just_now")
    minute = 60
    hour = 60 * minute
    day = 24 * hour
    if delta_seconds < minute:
        return translator("timestamp.just_now")
    if delta_seconds < hour:
        minutes = delta_seconds // minute
        return translator(
            "timestamp.minute_ago" if minutes == 1 else "timestamp.minutes_ago",
            count=minutes,
        )
    if delta_seconds < day:
        hours = delta_seconds // hour
        return translator(
            "timestamp.hour_ago" if hours == 1 else "timestamp.hours_ago",
            count=hours,
        )
    days = delta_seconds // day
    return translator(
        "timestamp.day_ago" if days == 1 else "timestamp.days_ago",
        count=days,
    )


def _localized_audit_lines(
    event: Mapping[str, Any],
    translator: Any,
) -> list[str]:
    details = event.get("details")
    if not isinstance(details, Mapping):
        return [str(event.get("summary") or event.get("action") or "")]
    action = str(details.get("event") or event.get("action") or "")
    if action == "legacy":
        return [str(details.get("legacy_summary") or event.get("summary") or "")]
    if action == "update":
        changes = details.get("changes")
        lines = (
            [
                _localized_audit_change(change, translator)
                for change in changes
                if isinstance(change, Mapping)
            ]
            if isinstance(changes, list)
            else []
        )
        return lines or [
            translator(
                "audit.update",
                object_ref=str(details.get("object_ref") or ""),
            )
        ]
    template_key = {
        "create": "audit.create",
        "create_attached_device": "audit.create_attached_device",
        "create_root": "audit.create_root",
        "create_service_credential_reference": "audit.create_service_credential_reference",
        "credential_reference_link": "audit.credential_reference_link",
        "delete": "audit.delete",
        "documentation_verified": "audit.documentation_verified",
        "relationship_create": "audit.relationship_create",
        "relationship_delete": "audit.relationship_delete",
        "relationship_metadata_replace": "audit.relationship_metadata_replace",
        "grant_create": "audit.grant_create",
        "grant_update": "audit.grant_update",
        "grant_revoke": "audit.grant_revoke",
        "comment_create": "audit.comment_create",
        "object_renamed": "audit.object_renamed",
        "placement_assign": "audit.placement_assign",
        "placement_move": "audit.placement_move",
        "seed_create": "audit.seed_create",
        "seed_update": "audit.seed_update",
        "seed_relationship_create": "audit.seed_relationship_create",
        "seed_skip_manual_override": "audit.seed_skip_manual_override",
        "interface_normalize": "audit.interface_normalize",
        "decision_normalize": "audit.decision_normalize",
        "project_normalize": "audit.project_normalize",
        "runbook_normalize": "audit.runbook_normalize",
        "placement_state_normalize": "audit.placement_state_normalize",
    }.get(action)
    if template_key is None:
        # Keep the stored action visible on the object timeline without
        # displaying an unknown name or text supplied by the details payload.
        if event.get("summary") == UNKNOWN_AUDIT_SUMMARY:
            return [str(event.get("action") or UNKNOWN_AUDIT_SUMMARY)]
        return [str(event.get("summary") or action)]
    values = {key: value for key, value in details.items() if isinstance(value, str | int | float)}
    if action in {"grant_create", "grant_update", "grant_revoke"}:
        values["target_principal_id"] = str(
            details.get("target_principal_id") or details.get("principal_id") or ""
        )
    return [translator(template_key, **values)]


def _localized_audit_change(
    change: Mapping[str, Any],
    translator: Any,
) -> str:
    field = str(change.get("field") or "data")
    field_label = translator(f"audit.field.{field}")
    if field_label == f"audit.field.{field}":
        field_label = field
    if change.get("value_change") is True:
        old_value = str(change.get("old") or translator("audit.empty"))
        new_value = str(change.get("new") or translator("audit.empty"))
        return translator(
            "audit.field_change",
            field=field_label,
            old=old_value,
            new=new_value,
        )
    return translator("audit.field_changed", field=field_label)


def _localized_ui_schema_payload(
    locale: str,
    translator: Any,
) -> dict[str, dict[str, Any]]:
    payload = ui_schema_payload()
    payload["credential_reference"] = {
        **REFERENCE_UI_SCHEMA.as_dict(),
        "schema_fields": schema_field_payload(REFERENCE_UI_SCHEMA),
        "create_field_definitions": [],
    }
    for schema in payload.values():
        for collection in ("schema_fields", "create_field_definitions"):
            for field in schema[collection]:
                labels = field.get("localized_labels")
                placeholders = field.get("localized_placeholders")
                field["label"] = (
                    labels.get(locale)
                    if isinstance(labels, dict) and labels.get(locale)
                    else translator(str(field["label_key"]))
                )
                field["placeholder"] = (
                    placeholders.get(locale, "")
                    if isinstance(placeholders, dict) and locale in placeholders
                    else (
                        translator(str(field["placeholder_key"]))
                        if field.get("placeholder_key")
                        else ""
                    )
                )
                # The browser needs the resolved copy and structural metadata,
                # not internal translation keys. Keeping those keys in the
                # serialized page made a missing translation indistinguishable
                # from inert configuration text when inspecting rendered HTML.
                for internal_key in (
                    "label_key",
                    "placeholder_key",
                    "localized_labels",
                    "localized_placeholders",
                ):
                    field.pop(internal_key, None)
        primary_field = next(
            field for field in schema["schema_fields"] if field["key"] == "primary_name"
        )
        schema["primary_name_label"] = primary_field["label"]
        for panel in schema["panels"]:
            panel["label"] = translator(str(panel["label_key"]))
            panel.pop("label_key", None)
        if "create_guide" in schema:
            _localize_create_guide(schema, translator)
    return payload


def _localize_create_guide(schema: dict[str, Any], translator: Any) -> None:
    """Resolve one create guide into the copy the page and the browser render."""

    guide = schema["create_guide"]
    parent_kind_labels = [translator(f"kind.{kind}") for kind in guide["parent_kinds"]]
    guide["purpose"] = translator(str(guide["purpose_key"]))
    guide["placement"] = translator(
        str(guide["placement_key"]),
        parents=_joined_labels(parent_kind_labels),
    )
    guide["parent_note"] = (
        translator(str(guide["parent_note_key"])) if guide["parent_note_key"] else ""
    )
    guide["relation_label"] = translator(f"create.relation.{guide['relation_type']}")
    field_labels = {str(field["key"]): str(field["label"]) for field in schema["schema_fields"]}
    deferred = [field_labels[key] for key in guide["deferred_fields"]]
    guide["deferred_labels"] = deferred
    guide["deferred_summary"] = translator("create.detail.later", count=len(deferred))
    guide["deferred_hint"] = translator(
        "create.detail.later_hint" if deferred else "create.detail.none"
    )
    guide["panels"] = translator(
        "create.detail.panels",
        panels=_joined_labels([str(panel["label"]) for panel in schema["panels"]]),
    )
    for internal_key in ("purpose_key", "placement_key", "parent_note_key"):
        guide.pop(internal_key, None)


def _joined_labels(labels: list[str]) -> str:
    return ", ".join(labels)


def reference_choices(detail: CatalogDetailReadModel) -> dict[str, dict[str, str]]:
    """Suggest only readable, well-formed targets of the field's declared kind."""
    obj = detail.catalog_object
    return {
        field.path.removesuffix("[]"): {
            ref: peer.label
            for ref, peer in detail.object_map.items()
            if peer.kind in field.reference_kinds and peer.id != obj.id
            and peer.visibility == "detail" and peer.record_state == "valid"
        }
        for field in BUILTIN_SCHEMAS[obj.kind].fields
        if field.field_type == "reference" and "." not in field.path
    }


def _detail_template_context(
    request: Request,
    read_model: Any,
    *,
    ui_schemas: Mapping[str, Mapping[str, Any]],
    error: str | None,
    notice: str | None,
    edit_section: str,
    can_write_enabled: bool,
    can_manage_access_enabled: bool,
    can_manage_owner_grants: bool,
    grant_access: Any | None,
    grant_scope_preview: Any | None,
    principal_results: tuple[Any, ...],
    principal_query: str,
    device_graph: Mapping[str, Any] | None = None,
    network_topology: Mapping[str, Any] | None = None,
    relationship_form: Mapping[str, Any] | None = None,
    form_rows: Mapping[str, list[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    catalog_object = read_model.catalog_object
    i18n = translation_context(
        request, edit_section="" if catalog_object.visibility == "stub" else edit_section
    )
    translator = i18n["t"]
    if catalog_object.visibility == "stub":
        return {
            "title": f"{catalog_object.label} - Blockwart",
            "object": catalog_object,
            "is_stub": True,
            "can_write": False,
            "error": None,
            "notice": None,
            "edit_section": "",
            **i18n,
        }
    object_data = catalog_object.data
    is_credential_reference = catalog_object.kind == "credential_reference"
    can_read_reference_content = (
        is_credential_reference and Permission.READ_REFERENCE_CONTENT in catalog_object.capabilities
    )
    can_write_reference_content = (
        is_credential_reference
        and Permission.WRITE_REFERENCE_CONTENT in catalog_object.capabilities
    )
    metadata_data = dict(object_data)
    if is_credential_reference:
        # The separate content editor is the only UI that submits this subtree.
        metadata_data.pop("reference", None)
    ui_schema = ui_schemas[catalog_object.kind]
    schema_fields = list(ui_schema["schema_fields"])
    access_methods = _display_access_methods(
        catalog_object,
        read_model.relationship_groups,
        read_model.object_map,
    )
    network = _network_summary(object_data)
    network_data = object_data.get("network")
    segment = (
        catalog_object.kind == "network" and isinstance(network_data, Mapping)
        and network_data.get("category") == "segment"
    )
    role = network_role(object_data) if segment else ""
    profile_links = {}
    if catalog_object.kind == "network":
        for direction, edges in read_model.relationship_groups.items():
            for edge in edges:
                peer = read_model.object_map.get(edge["other_ref"])
                if not peer or peer.visibility != "detail" or peer.kind != "network":
                    continue
                source, target = (
                    (object_data, peer.data)
                    if direction == "outbound" else (peer.data, object_data)
                )
                code = association(source, edge["relation_type"], target)
                if code:
                    profile_links[direction, edge["relation_type"], edge["other_ref"]] = code
    hardware = _hardware_summary(object_data)
    hardware_fields = _hardware_schema_fields(schema_fields, hardware)
    device = _device_summary(object_data)
    device_fields = _device_schema_fields(schema_fields, device)
    ports = _list_of_mappings(object_data.get("ports"))
    endpoints = _list_of_mappings(object_data.get("endpoints"))
    service_information = _service_information_summary(object_data)
    service_information_fields = _service_information_schema_fields(
        schema_fields,
        service_information,
    )
    installed_software = _installed_software_summary(object_data)
    service_components = service_components_view(object_data)
    monitoring = read_model.monitoring
    # A standalone reader may not know that this app has paused its poller.
    # Preserve the recorded evidence without advertising a live comparison.
    if (
        monitoring is not None
        and monitoring["collection"] == "active"
        and not request.app.state.settings.monitoring_poller_enabled
    ):
        monitoring = {**monitoring, "collection": "paused", "health_disagreement": False}
    release_monitoring = read_model.release_monitoring
    monitoring_document = object_data.get("monitoring")
    monitoring_form = {
        "enabled": bool(
            isinstance(monitoring_document, Mapping) and monitoring_document.get("enabled") is True
        ),
        "provider": (
            str(monitoring["provider"])
            if monitoring is not None and monitoring["provider"] in MONITORING_PROVIDER_VALUES
            else MONITORING_PROVIDER_VALUES[0]
        ),
        "interval_overridden": bool(monitoring is not None and monitoring["interval_overridden"]),
        "interval_seconds": (
            str(monitoring["interval_seconds"])
            if monitoring is not None
            and monitoring["interval_overridden"]
            and isinstance(monitoring["interval_seconds"], int)
            else ""
        ),
        **_gatus_form_values(monitoring_document),
    }
    release_document = object_data.get("release_monitoring")
    release_github = (
        release_document.get("github") if isinstance(release_document, Mapping) else None
    )
    release_monitoring_form = {
        "enabled": bool(
            isinstance(release_document, Mapping) and release_document.get("enabled") is True
        ),
        "provider": RELEASE_PROVIDER_VALUES[0],
        "interval_overridden": bool(
            release_monitoring is not None and release_monitoring["interval_overridden"]
        ),
        "interval_seconds": (
            str(release_monitoring["interval_seconds"])
            if release_monitoring is not None and release_monitoring["interval_overridden"]
            else ""
        ),
        "owner": (
            str(release_github.get("owner") or "") if isinstance(release_github, Mapping) else ""
        ),
        "repo": (
            str(release_github.get("repo") or "") if isinstance(release_github, Mapping) else ""
        ),
    }
    service_component_names = {
        str(component.get("id")): str(component.get("name") or component.get("id"))
        for component in service_components["items"]
    }
    can_edit_network_addresses = catalog_object.kind in NETWORK_ADDRESS_EDIT_KINDS
    can_edit_network_ports = catalog_object.kind in NETWORK_PORT_EDIT_KINDS
    can_edit_network_endpoints = catalog_object.kind in NETWORK_ENDPOINT_EDIT_KINDS
    can_edit_device = catalog_object.kind == DEVICE_OBJECT_KIND
    submitted_rows = form_rows or {}
    # Runbooks and projects both define "sources", with different row schemas.
    runbook_data = object_data if catalog_object.kind == RUNBOOK_KIND else {}
    runbook_detail = _runbook_detail_data(runbook_data, read_model.object_map)
    runbook_form_state = runbook_form_values(runbook_data)
    submitted_runbook_forms = submitted_rows.get("runbook_form") or []
    if submitted_runbook_forms:
        runbook_form_state.update(
            {str(key): str(value or "") for key, value in submitted_runbook_forms[0].items()}
        )
    runbook_table_rows = {
        table: submitted_rows.get(
            f"runbook_{table}",
            canonical_runbook_rows(runbook_data, table) or blank_runbook_rows(table),
        )
        for table in RUNBOOK_TABLES
    }
    project_data = object_data if catalog_object.kind == PROJECT_KIND else {}
    project_detail = _project_detail_data(project_data, read_model.object_map)
    project_form_state = project_form_values(project_data)
    submitted_project_forms = submitted_rows.get("project_form") or []
    if submitted_project_forms:
        project_form_state.update(
            {str(key): str(value or "") for key, value in submitted_project_forms[0].items()}
        )
    project_table_rows = {
        table: submitted_rows.get(
            f"project_{table}",
            project_detail[table] or blank_project_rows(table),
        )
        for table in PROJECT_TABLES
    }
    decision_detail = _decision_detail_data(object_data, read_model.object_map)
    decision_form = _decision_form_values(object_data)
    submitted_decision_forms = submitted_rows.get("decision_form") or []
    if submitted_decision_forms:
        decision_form.update(
            {str(key): str(value or "") for key, value in submitted_decision_forms[0].items()}
        )
    decision_docs_rows = _mapping_rows_override(
        submitted_rows.get("decision_docs"),
        _canonical_decision_docs(object_data)
        or [
            {
                "source_type": "",
                "title": "",
                "url": "",
                "published_at": "",
            }
        ],
    )
    installed_software_rows = _mapping_rows_override(
        submitted_rows.get("installed_software"),
        installed_software or [{"name": "", "version": "", "url": ""}],
    )
    submitted_device_rows = submitted_rows.get("device_fields") or []
    if submitted_device_rows:
        submitted_device = submitted_device_rows[0]
        for field in device_fields:
            key = field["key"].removeprefix("device_")
            if key in submitted_device:
                field["value"] = str(submitted_device[key] or "")
    network_address_rows = _mapping_rows_override(
        submitted_rows.get("network_addresses"),
        _padded_mappings(
            network["addresses"],
            max(1, len(network["addresses"])),
        ),
    )
    port_rows = _mapping_rows_override(
        submitted_rows.get("network_ports"),
        _padded_mappings(ports, max(1, len(ports))),
    )
    endpoint_rows = _endpoint_edit_rows(endpoints, submitted_rows.get("network_endpoints"))
    own_ref = f"{catalog_object.kind}:{catalog_object.id}"
    access_method_rows = [
        row
        for row in _mapping_rows_override(
            submitted_rows.get("access_methods"),
            _access_method_rows(catalog_object, access_methods),
        )
        if str(row.get("source_ref")) == own_ref
    ]
    own_access_method_count = len(_list_of_mappings(object_data.get("access_methods")))
    audit_events = [
        {
            **event,
            "summary_lines": _localized_audit_lines(event, translator),
        }
        for event in read_model.audit_events
    ]
    return {
        "title": f"{catalog_object.label} - Blockwart",
        "object": catalog_object,
        "relationships": read_model.relationships,
        "relationship_groups": read_model.relationship_groups,
        "link_coverage": link_coverage(read_model),
        "relation_types": RELATION_TYPES,
        "recent_comments": [
            {
                **comment.model_dump(),
                "rendered_html": render_comment_source(comment.body, comment.format),
            }
            for comment in read_model.recent_comments
        ],
        "comment_idempotency_key": f"ui-comment-{uuid4().hex}",
        "audit_events": audit_events,
        "ui_schema": ui_schema,
        "schema_fields_by_key": _fields_by_key(schema_fields),
        "primary_name_value": primary_name_value(catalog_object),
        "network": network,
        "network_roles": NETWORK_ROLES if segment else (),
        "network_role": role,
        "profile_links": profile_links,
        "profile_actions": (
            ("at_site", "on_lan") if _is_network_device(catalog_object)
            else ("vpn_on",) if role == "vpn_access"
            else ("at_site",) if segment and role in {"", "lan"}
            else ()
        ),
        "hardware": hardware,
        "hardware_fields": hardware_fields,
        "supports_hardware": catalog_object.kind in HARDWARE_OBJECT_KINDS,
        "container": _container_summary(object_data),
        "service_information": service_information,
        "service_information_fields": service_information_fields,
        "supports_service_information": (catalog_object.kind in SERVICE_INFORMATION_OBJECT_KINDS),
        "supports_service_components": catalog_object.kind == "service",
        "supports_monitoring": catalog_object.kind == "service",
        "monitoring": monitoring,
        "monitoring_form": monitoring_form,
        "monitoring_providers": MONITORING_PROVIDER_VALUES,
        "supports_release_monitoring": catalog_object.kind == "service",
        "release_monitoring": release_monitoring,
        "release_monitoring_form": release_monitoring_form,
        "release_monitoring_providers": RELEASE_PROVIDER_VALUES,
        "service_components": service_components,
        "service_component_names": service_component_names,
        "service_component_roles": SERVICE_COMPONENT_ROLE_VALUES,
        "supports_project": catalog_object.kind == PROJECT_KIND,
        "project_detail": project_detail,
        "project_form": project_form_state,
        "project_table_rows": project_table_rows,
        "project_categories": PROJECT_CATEGORY_OPTIONS,
        "project_statuses": PROJECT_STATUS_OPTIONS,
        "project_source_types": PROJECT_SOURCE_TYPE_OPTIONS,
        "project_reference_kinds": PROJECT_REFERENCE_KIND_OPTIONS,
        "project_evidence_grades": PROJECT_EVIDENCE_GRADE_OPTIONS,
        "project_owner_kinds": PROJECT_MANAGED_BY_KIND_OPTIONS,
        "project_timeline_types": PROJECT_TIMELINE_TYPE_OPTIONS,
        "supports_runbook": catalog_object.kind == RUNBOOK_KIND,
        "runbook_detail": runbook_detail,
        "runbook_form": runbook_form_state,
        "runbook_table_rows": runbook_table_rows,
        "runbook_statuses": RUNBOOK_STATUS_OPTIONS,
        "runbook_risks": RUNBOOK_RISK_OPTIONS,
        "runbook_change_fallbacks": RUNBOOK_CHANGE_FALLBACK_OPTIONS,
        "runbook_source_types": RUNBOOK_SOURCE_TYPE_OPTIONS,
        "supports_decision": catalog_object.kind == DECISION_KIND,
        "decision_detail": decision_detail,
        "decision_form": decision_form,
        "decision_docs_rows": decision_docs_rows,
        "decision_statuses": DECISION_STATUS_VALUES,
        "decision_source_types": DECISION_SOURCE_TYPE_VALUES,
        "supports_installed_software": (catalog_object.kind in INSTALLED_SOFTWARE_KINDS),
        "installed_software": installed_software,
        "installed_software_rows": installed_software_rows,
        "ports": ports,
        "endpoints": endpoints,
        "device": device,
        "device_fields": device_fields,
        "can_edit_device": can_edit_device,
        "device_categories": tuple(sorted(DEVICE_CATEGORIES)),
        "device_chain_rows": _device_chain_rows(device_graph),
        "show_device_chain": bool(
            catalog_object.kind == DEVICE_OBJECT_KIND
            or (device_graph and device_graph.get("edges"))
        ),
        "device_link_kinds": DEVICE_LINK_KINDS,
        "network_link_modes": NETWORK_LINK_MODES,
        "network_topology": _network_topology_display(network_topology),
        "relationship_form": dict(relationship_form or {}),
        "network_address_rows": network_address_rows,
        "port_rows": port_rows,
        "endpoint_rows": endpoint_rows,
        "endpoint_types": ENDPOINT_TYPES,
        "can_edit_network_addresses": can_edit_network_addresses,
        "can_edit_network_ports": can_edit_network_ports,
        "can_edit_network_endpoints": can_edit_network_endpoints,
        "can_edit_network": bool(
            can_edit_network_addresses or can_edit_network_ports or can_edit_network_endpoints
        ),
        "network_has_editable_rows": bool(
            (can_edit_network_addresses and network["addresses"])
            or (can_edit_network_ports and ports)
            or (can_edit_network_endpoints and endpoints)
        ),
        "access_methods": access_methods,
        "access_method_rows": access_method_rows,
        "access_has_rows": bool(access_methods),
        "access_add_row": {
            "type": "",
            "endpoint": "",
            "auth_mode": "",
            "source_kind": catalog_object.kind,
            "source_label": catalog_object.label,
            "source_ref": f"{catalog_object.kind}:{catalog_object.id}",
            "index": own_access_method_count,
        },
        "is_credential_reference": is_credential_reference,
        "can_read_reference_content": can_read_reference_content,
        "can_write_reference_content": can_write_reference_content,
        "safe_presets": PRESETS,
        "safe_max_version": MAX_VERSIONS,
        "reference_content_json": (
            json.dumps(object_data.get("reference", {}), indent=2, sort_keys=True)
            if can_read_reference_content
            else ""
        ),
        "credential_references": service_references(catalog_object, read_model.all_objects),
        "data_json": json.dumps(
            _without_credential_references(metadata_data),
            indent=2,
            sort_keys=True,
        ),
        "created_at_display": _metadata_timestamp(
            catalog_object.created_at,
            translator,
        ),
        "updated_at_display": _metadata_timestamp(
            catalog_object.last_changed or catalog_object.updated_at,
            translator,
        ),
        "object_kinds": (("credential_reference",) if is_credential_reference else OBJECT_KINDS),
        "object_statuses": OBJECT_STATUSES_UI,
        "asset_lifecycles": ASSET_LIFECYCLES,
        "asset_health_values": ASSET_HEALTH_VALUES,
        "platform_types": PLATFORM_TYPES,
        "environment_values": ENVIRONMENT_VALUES,
        "error": error,
        "notice": notice,
        "edit_section": edit_section,
        "can_write": can_write_enabled,
        "can_manage_access": can_manage_access_enabled,
        "can_manage_owner_grants": can_manage_owner_grants,
        "grant_access": grant_access,
        "grant_scope_preview": grant_scope_preview,
        "grant_principal_results": principal_results,
        "grant_principal_query": principal_query,
        "grant_preview_principal": request.query_params.get("preview_principal"),
        "grant_new_owner_scope": _new_owner_scope(catalog_object.kind),
        "grant_roles": tuple(
            role
            for role in Role
            if is_credential_reference
            or role not in {Role.REFERENCE_CONTENT_READER, Role.REFERENCE_CONTENT_EDITOR}
        ),
        "grant_scopes": tuple(
            scope for scope in GrantScope
            if scope != GrantScope.RESPONSIBILITY
            or catalog_object.kind in {"host", "system", "service"}
        ),
        "grant_responsibility_eligible": catalog_object.kind in {"host", "system", "service"},
        "can_delete": Permission.DELETE in catalog_object.capabilities,
        "object_etag": revision_etag(catalog_object.revision),
        "reference_choices": (
            reference_choices(read_model)
            if can_write_enabled and edit_section in {RUNBOOK_KIND, PROJECT_KIND, DECISION_KIND}
            else {}
        ),
        "links_tag": None if error else form_links_tag(catalog_object.kind, object_data),
        "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
        **i18n,
    }


def _detail_navigation_context(
    request: Request,
    object_id: str,
) -> dict[str, Any]:
    view_value = request.query_params.get("view", "")
    view = view_value if view_value in {"catalog", "topology"} else "catalog"
    kind_value = request.query_params.get("kind", "")
    kinds = CATALOG_KINDS if view == "catalog" else OBJECT_KINDS
    kind = kind_value if kind_value in kinds else ""
    topology_mode_value = request.query_params.get("topology_mode", "")
    topology_mode = (
        topology_mode_value if topology_mode_value in {"placement", "network"} else "placement"
    )
    network_category_value = request.query_params.get("network_category", "")
    network_category = (
        network_category_value if network_category_value in NETWORK_CATEGORIES else ""
    )
    include_inherited_services = request.query_params.get("services", "") in {
        "1",
        "true",
    }
    query = request.query_params.get("q", "")[:200]
    state_value = request.query_params.get("return_state", "")
    return_state = state_value if re.fullmatch(r"[A-Za-z0-9_-]{12,64}", state_value) else ""
    detail_params = [
        ("view", view),
        ("q", query),
        ("kind", kind),
    ]
    if view == "topology" and topology_mode == "network":
        detail_params.append(("topology_mode", topology_mode))
        if request.query_params.get("network_view") == "sites":
            detail_params.append(("network_view", "sites"))
        if network_category:
            detail_params.append(("network_category", network_category))
        if include_inherited_services:
            detail_params.append(("services", "1"))
    if return_state:
        detail_params.append(("return_state", return_state))
    detail_query_string = urlencode(detail_params)
    detail_href = f"/objects/{object_id}?{detail_query_string}"
    # Keep direct Safe links bare when there is no explorer state to restore.
    safe_query = (
        f"?{detail_query_string}" if view != "catalog" or query or kind or return_state else ""
    )
    return_params = [
        ("view", view),
        ("q", query),
        ("kind", kind),
    ]
    if view == "topology" and topology_mode == "network":
        return_params.append(("topology_mode", topology_mode))
        if request.query_params.get("network_view") == "sites":
            return_params.append(("network_view", "sites"))
        if network_category:
            return_params.append(("network_category", network_category))
        if include_inherited_services:
            return_params.append(("services", "1"))
    if return_state:
        return_params.append(("restore", return_state))
    return_query_string = urlencode(return_params)
    translator = translation_context(request)["t"]
    edit_sections = (
        "overview",
        "hardware",
        "service-information",
        "components",
        "monitoring",
        "release-monitoring",
        "installed-software",
        "device",
        "runbook",
        "decision",
        "project",
        "network",
        "access",
        "permissions",
        "reference-content",
        "relationship-add",
    )
    return {
        "view": view,
        "q": query,
        "kind": kind,
        "topology_mode": topology_mode,
        "network_category": network_category,
        "include_inherited_services": include_inherited_services,
        "return_state": return_state,
        "detail_query_string": detail_query_string,
        "detail_params": detail_params,
        "detail_href": detail_href,
        "safe_back_href": f"/objects/{object_id}{safe_query}",
        "detail_edit_hrefs": {
            section: f"{detail_href}&edit={section}" for section in edit_sections
        },
        "detail_post_urls": {
            "overview": detail_href,
            "safe": f"/objects/{object_id}/safe{safe_query}",
            "verify_documentation": (
                f"/objects/{object_id}/verify-documentation?{detail_query_string}"
            ),
            "reference_content": (f"/objects/{object_id}/reference-content?{detail_query_string}"),
            "network": f"/objects/{object_id}/network?{detail_query_string}",
            "installed_software": (
                f"/objects/{object_id}/installed-software?{detail_query_string}"
            ),
            "components": f"/objects/{object_id}/components?{detail_query_string}",
            "monitoring": f"/objects/{object_id}/monitoring?{detail_query_string}",
            "release_monitoring": (
                f"/objects/{object_id}/release-monitoring?{detail_query_string}"
            ),
            "release_check": (f"/objects/{object_id}/release-check?{detail_query_string}"),
            "component_remove": (f"/objects/{object_id}/components/remove?{detail_query_string}"),
            "component_dependencies": (
                f"/objects/{object_id}/component-dependencies?{detail_query_string}"
            ),
            "component_dependency_remove": (
                f"/objects/{object_id}/component-dependencies/remove?{detail_query_string}"
            ),
            "access": f"/objects/{object_id}/access?{detail_query_string}",
            "grants": (f"/objects/{object_id}/permissions/grants?{detail_query_string}"),
            "relationships": (f"/objects/{object_id}/relationships?{detail_query_string}"),
            "comments": f"/objects/{object_id}/comments?{detail_query_string}",
        },
        "comments_all_url": f"/objects/{object_id}/comments?{detail_query_string}",
        "detail_return_href": f"/?{return_query_string}",
        "detail_back_label": translator(
            "detail.back_topology" if view == "topology" else "detail.back"
        ),
    }


def _new_owner_scope(object_kind: str) -> GrantScope:
    if object_kind in {"host", "system"}:
        # Hosts and systems are the two placement parent kinds.
        return GrantScope.SUBTREE
    if object_kind == "service":
        return GrantScope.RESPONSIBILITY
    return GrantScope.SELF


def _canonical_decision_doc(raw: Any) -> dict[str, str] | None:
    try:
        candidate = CatalogObjectIn(
            id="decision-source-validation",
            kind=DECISION_KIND,
            label="Decision source validation",
            data={"schema_version": 1, "decision_status": "proposed", "docs": [raw]},
        )
    except ValidationError:
        return None
    normalized = candidate.data["docs"][0]
    return {
        "source_type": str(normalized.get("source_type") or ""),
        "title": str(normalized.get("title") or ""),
        "url": str(normalized.get("url") or ""),
        "published_at": str(normalized.get("published_at") or ""),
        "safe_url": str(normalized.get("url") or ""),
    }


def _canonical_decision_docs(data: Mapping[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    raw_docs = data.get("docs")
    if isinstance(raw_docs, list):
        for raw in raw_docs:
            canonical = _canonical_decision_doc(raw)
            if canonical is not None:
                rows.append(canonical)
    return rows


def _decision_has_legacy_docs(data: Mapping[str, Any]) -> bool:
    raw_docs = data.get("docs")
    return isinstance(raw_docs, list) and len(_canonical_decision_docs(data)) != len(raw_docs)


def _decision_reference_display(
    values: Any,
    object_map: Mapping[str, Any],
) -> list[dict[str, str]]:
    if not isinstance(values, list):
        return []
    rendered: list[dict[str, str]] = []
    for value in values:
        if not isinstance(value, str):
            continue
        target = object_map.get(value)
        if target is None:
            continue
        rendered.append(
            {
                "ref": value,
                "id": str(getattr(target, "id", "")),
                "label": str(getattr(target, "label", "")),
            }
        )
    return rendered


def _decision_detail_data(
    data: Mapping[str, Any],
    object_map: Mapping[str, Any],
) -> dict[str, Any]:
    form_values = _decision_form_values(data)
    result: dict[str, Any] = {
        **form_values,
        "alternatives_list": _split_form_lines(form_values["alternatives"]),
        "consequences_list": _split_form_lines(form_values["consequences"]),
        "docs": _canonical_decision_docs(data),
        "legacy_docs_blocked": _decision_has_legacy_docs(data),
    }
    for field_name in DECISION_REFERENCE_LIST_FIELDS:
        result[f"{field_name}_links"] = _decision_reference_display(
            data.get(field_name),
            object_map,
        )
    successor = data.get("superseded_by")
    successor_links = _decision_reference_display([successor], object_map)
    result["superseded_by_link"] = successor_links[0] if successor_links else None
    return result


def _runbook_detail_data(data: Mapping[str, Any], object_map: Mapping[str, Any]) -> dict[str, Any]:
    values = runbook_form_values(data)
    result: dict[str, Any] = {
        **values,
        "approval_required": data.get("approval_required") is True,
        "legacy_rows_blocked": sorted(
            table for table in RUNBOOK_TABLES if runbook_has_legacy_rows(data, table)
        ),
    }
    for field_name in RUNBOOK_TEXT_LIST_FIELDS:
        result[f"{field_name}_list"] = _split_form_lines(values[field_name])
    for field_name in RUNBOOK_REFERENCE_LIST_FIELDS:
        result[f"{field_name}_links"] = _decision_reference_display(
            data.get(field_name), object_map
        )
    successor = data.get("superseded_by")
    successor_links = _decision_reference_display([successor], object_map)
    result["superseded_by_link"] = successor_links[0] if successor_links else None
    for table in RUNBOOK_TABLES:
        result[table] = canonical_runbook_rows(data, table)
    return result


def _project_detail_data(
    data: Mapping[str, Any],
    object_map: Mapping[str, Any],
) -> dict[str, Any]:
    form_values = project_form_values(data)
    category = form_values.get("category", "")
    sources = canonical_project_rows(data, "sources")
    tables = {
        "sources": sources,
        "findings": canonical_project_rows(data, "findings", sources=sources),
        "measurements": canonical_project_rows(data, "measurements"),
    }
    result: dict[str, Any] = {
        **form_values,
        **tables,
        "category_fields": list(project_category_fields(category)),
        "legacy_rows_blocked": sorted(
            table
            for table, rows in tables.items()
            if isinstance(data.get(table), list) and len(rows) != len(data[table])
        ),
    }
    for field_name in PROJECT_TEXT_LIST_FIELDS:
        result[f"{field_name}_list"] = split_form_lines(form_values[field_name])
    for field_name in PROJECT_REFERENCE_LIST_FIELDS:
        result[f"{field_name}_links"] = _decision_reference_display(
            data.get(field_name),
            object_map,
        )
    return result


def _access_method_rows(
    catalog_object: CatalogObjectOut,
    access_methods: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if access_methods:
        return access_methods
    return [
        {
            "type": "",
            "endpoint": "",
            "auth_mode": "",
            "source_kind": catalog_object.kind,
            "source_label": catalog_object.label,
            "source_ref": f"{catalog_object.kind}:{catalog_object.id}",
            "index": 0,
        }
    ]


def _network_summary(data: Mapping[str, Any]) -> dict[str, list[Mapping[str, Any]] | list[str]]:
    network = data.get("network")
    if not isinstance(network, Mapping):
        return {"hostnames": [], "addresses": [], "mac_addresses": []}
    hostnames = network.get("hostnames")
    hostname_values = (
        [str(hostname) for hostname in hostnames] if isinstance(hostnames, list) else []
    )
    return {
        "hostnames": hostname_values,
        "addresses": _list_of_mappings(network.get("addresses")),
        "mac_addresses": _list_of_mappings(network.get("mac_addresses")),
    }


def _container_summary(data: Mapping[str, Any]) -> Mapping[str, Any] | None:
    container = data.get("container")
    return container if isinstance(container, Mapping) else None


def _hardware_summary(data: Mapping[str, Any]) -> dict[str, str]:
    hardware = data.get("hardware")
    if not isinstance(hardware, Mapping):
        return {
            "model": "",
            "cpu_vendor": "",
            "cpu_name": "",
            "cpu_cores": "",
            "memory": "",
            "gpu": "",
            "storage": "",
        }
    cpu = hardware.get("cpu")
    cpu_data = cpu if isinstance(cpu, Mapping) else {}
    return {
        "model": str(hardware.get("model") or ""),
        "cpu_vendor": str(cpu_data.get("vendor") or ""),
        "cpu_name": str(cpu_data.get("name") or ""),
        "cpu_cores": str(cpu_data.get("cores") or ""),
        "memory": str(hardware.get("memory") or ""),
        "gpu": str(hardware.get("gpu") or ""),
        "storage": str(hardware.get("storage") or ""),
    }


def _hardware_schema_fields(
    schema_fields: list[dict[str, object]],
    hardware: Mapping[str, str],
) -> list[dict[str, str]]:
    hardware_values = {
        "hardware_model": hardware.get("model", ""),
        "hardware_cpu_vendor": hardware.get("cpu_vendor", ""),
        "hardware_cpu_name": hardware.get("cpu_name", ""),
        "hardware_cpu_cores": hardware.get("cpu_cores", ""),
        "hardware_memory": hardware.get("memory", ""),
        "hardware_gpu": hardware.get("gpu", ""),
        "hardware_storage": hardware.get("storage", ""),
    }
    return [
        {
            "key": str(field["key"]),
            "label": str(field["label"]),
            "placeholder": str(field["placeholder"] or ""),
            "value": hardware_values.get(str(field["key"]), ""),
        }
        for field in schema_fields
        if str(field["key"]).startswith("hardware_")
    ]


def _service_information_summary(data: Mapping[str, Any]) -> dict[str, Any]:
    service_information = data.get("service_information")
    if not isinstance(service_information, Mapping):
        return {
            "sources": [],
            "sources_text": "",
            "running_version": "",
        }
    raw_sources = service_information.get("sources")
    if isinstance(raw_sources, list):
        sources = [str(source) for source in raw_sources if str(source).strip()]
    elif isinstance(raw_sources, str):
        sources = _split_form_lines(raw_sources)
    else:
        sources = []
    return {
        "sources": sources,
        "sources_text": "\n".join(sources),
        "running_version": str(service_information.get("running_version") or ""),
    }


def _service_information_schema_fields(
    schema_fields: list[dict[str, object]],
    service_information: Mapping[str, Any],
) -> list[dict[str, str]]:
    service_information_values = {
        "service_sources": str(service_information.get("sources_text") or ""),
        "service_running_version": str(service_information.get("running_version") or ""),
    }
    return [
        {
            "key": str(field["key"]),
            "label": str(field["label"]),
            "placeholder": str(field["placeholder"] or ""),
            "value": service_information_values.get(str(field["key"]), ""),
        }
        for field in schema_fields
        if str(field["key"]).startswith("service_")
    ]


def _installed_software_summary(data: Mapping[str, Any]) -> list[dict[str, str]]:
    entries = data.get("installed_software")
    if not isinstance(entries, list):
        return []
    summarized: list[dict[str, str]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        url = entry.get("url")
        url_text = url if isinstance(url, str) else ""
        summarized.append(
            {
                "name": entry.get("name") if isinstance(entry.get("name"), str) else "",
                "version": (entry.get("version") if isinstance(entry.get("version"), str) else ""),
                "url": url_text,
                "safe_url": url_text if is_absolute_http_url(url_text) else "",
            }
        )
    return summarized


def _device_summary(data: Mapping[str, Any]) -> dict[str, str]:
    device = data.get("device")
    if not isinstance(device, Mapping):
        return {
            "category": "",
            "manufacturer": "",
            "model": "",
        }
    return {
        "category": str(device.get("category") or ""),
        "manufacturer": str(device.get("manufacturer") or ""),
        "model": str(device.get("model") or ""),
    }


def _supports_device_attachment_parent(catalog_object: Any) -> bool:
    if catalog_object.kind in {"host", "system", DEVICE_OBJECT_KIND}:
        return True
    return _is_network_device(catalog_object)


def _is_network_device(catalog_object: Any) -> bool:
    if catalog_object.kind != "network":
        return False
    data = getattr(catalog_object, "data", None)
    if not isinstance(data, Mapping):
        return False
    network = data.get("network")
    return isinstance(network, Mapping) and network.get("category") in NETWORK_DEVICE_CATEGORIES


def _device_schema_fields(
    schema_fields: list[dict[str, object]],
    device: Mapping[str, str],
) -> list[dict[str, str]]:
    device_values = {
        "device_category": device.get("category", ""),
        "device_manufacturer": device.get("manufacturer", ""),
        "device_model": device.get("model", ""),
    }
    return [
        {
            "key": str(field["key"]),
            "label": str(field["label"]),
            "placeholder": str(field["placeholder"] or ""),
            "value": device_values.get(str(field["key"]), ""),
        }
        for field in schema_fields
        if str(field["key"]).startswith("device_")
    ]


def _device_chain_rows(
    graph: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    if not graph:
        return []
    node_by_ref = {
        str(node.get("ref")): node
        for node in graph.get("nodes", [])
        if isinstance(node, Mapping) and node.get("ref")
    }
    edges = [
        edge
        for edge in graph.get("edges", [])
        if isinstance(edge, Mapping)
        and edge.get("relation_type") == ATTACHMENT_RELATION_TYPE
        and edge.get("from_ref") in node_by_ref
        and edge.get("to_ref") in node_by_ref
    ]
    children_by_parent: dict[str, list[Mapping[str, Any]]] = {}
    upstream = preferred_attachments(edges)
    for edge in upstream.values():
        parent_ref = str(edge["to_ref"])
        children_by_parent.setdefault(parent_ref, []).append(edge)

    def node_key(ref: str) -> tuple[str, str]:
        node = node_by_ref[ref]
        return (str(node.get("label") or ref).casefold(), ref)

    def edge_key(edge: Mapping[str, Any]) -> tuple[bool, str, str]:
        metadata = edge.get("metadata")
        return (
            not (isinstance(metadata, Mapping) and metadata.get("primary") is True),
            *node_key(str(edge["from_ref"])),
        )

    rows: list[dict[str, Any]] = []
    visited: set[str] = set()

    def add_branch(
        ref: str,
        depth: int,
        edge: Mapping[str, Any] | None = None,
    ) -> None:
        if ref in visited:
            return
        visited.add(ref)
        rows.append(
            {
                "node": node_by_ref[ref],
                "depth": depth,
                "parent_ref": str(edge["to_ref"]) if edge else "",
                "metadata": dict(edge.get("metadata") or {}) if edge else {},
                "current": ref == graph.get("object_ref"),
            }
        )
        for child_edge in sorted(children_by_parent.get(ref, []), key=edge_key):
            add_branch(str(child_edge["from_ref"]), depth + 1, child_edge)

    roots = sorted(node_by_ref.keys() - upstream.keys(), key=node_key)
    for root_ref in roots:
        add_branch(root_ref, 0)
    for remaining_ref in sorted(set(node_by_ref) - visited, key=node_key):
        add_branch(remaining_ref, 0)
    return rows


def _network_topology_display(
    topology: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if not topology:
        return None
    node_by_ref = {
        str(node.get("ref")): dict(node)
        for node in topology.get("nodes", [])
        if isinstance(node, Mapping) and node.get("ref")
    }
    edge_by_pair = {
        frozenset((str(edge.get("from_ref")), str(edge.get("to_ref")))): edge
        for edge in topology.get("edges", [])
        if isinstance(edge, Mapping) and edge.get("from_ref") and edge.get("to_ref")
    }
    paths: list[dict[str, Any]] = []
    for path in topology.get("paths", []):
        if not isinstance(path, Mapping):
            continue
        refs = path.get("refs")
        if not isinstance(refs, list):
            continue
        rows: list[dict[str, Any]] = []
        previous_ref = ""
        for raw_ref in reversed(refs):
            ref = str(raw_ref)
            node = node_by_ref.get(ref)
            if node is None:
                continue
            edge = edge_by_pair.get(frozenset((previous_ref, ref))) if previous_ref else None
            rows.append(
                {
                    "node": node,
                    "relation_type": str(edge.get("relation_type") or "") if edge else "",
                    "metadata": dict(edge.get("metadata") or {}) if edge else {},
                }
            )
            previous_ref = ref
        if rows:
            paths.append({"rows": rows, "status": str(path.get("status") or "incomplete")})
    return {
        "object_ref": str(topology.get("object_ref") or ""),
        "paths": paths,
        "resolution": topology.get("resolution"),
        "resolution_source": topology.get("resolution_source"),
        "resolution_source_ref": topology.get("resolution_source_ref"),
        "status": str(topology.get("status") or "unconnected"),
        "truncated": bool(topology.get("truncated")),
    }


def _gatus_form_values(document: Any) -> dict[str, str]:
    """Read the stored Gatus identity back into editable form values.

    Reading the stored document directly — rather than the projection — is what
    makes the form round-trip: an identity that names a source this deployment
    does not bind is still shown and still submittable, so a reader cannot
    destroy it by saving an unrelated monitoring change.
    """

    gatus = document.get("gatus") if isinstance(document, Mapping) else None
    values = {"gatus_source": "", "gatus_group": "", "gatus_endpoint": ""}
    if not isinstance(gatus, Mapping):
        return values
    for key in ("source", "group", "endpoint"):
        value = gatus.get(key)
        if isinstance(value, str):
            values[f"gatus_{key}"] = value
    return values


def _endpoint_edit_rows(
    endpoints: list[Mapping[str, Any]], submitted: list[Mapping[str, Any]] | None = None
) -> list[dict[str, Any]]:
    rows = _mapping_rows_override(submitted, _padded_mappings(endpoints, max(1, len(endpoints))))
    for index, row in enumerate(rows):
        original = endpoints[index] if index < len(endpoints) else {}
        row["type_options"] = _endpoint_type_options(original)
        if not submitted:
            row["type"] = _endpoint_form_type(original)
    return rows


def _mapping_rows_override(
    override: list[Mapping[str, Any]] | None,
    fallback: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not override:
        return fallback
    return [dict(row) for row in override]


def _fields_by_key(fields: list[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(field["key"]): field for field in fields}


def _without_credential_references(value: Any) -> Any:
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for key, child in value.items():
            if key == "credential_references":
                continue
            cleaned[key] = _without_credential_references(child)
        return cleaned
    if isinstance(value, list):
        return [
            cleaned_child
            for item in value
            if not _is_credential_ref(item)
            for cleaned_child in [_without_credential_references(item)]
        ]
    if _is_credential_ref(value):
        return ""
    return value


def _is_credential_ref(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("credential_reference:")
