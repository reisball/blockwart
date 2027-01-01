import json
import re
from collections.abc import Mapping
from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.domain.activity import ACTIVITY_EVENT_TYPES
from blockwart.domain.asset_state import (
    DEFAULT_ENVIRONMENT,
    ENVIRONMENT_DATA_KEY,
    ENVIRONMENT_VALUES,
)
from blockwart.domain.attention import (
    ATTENTION_CATEGORY_VALUES,
    ATTENTION_REASON_VALUES,
    ATTENTION_SEVERITY_VALUES,
    AttentionItem,
)
from blockwart.domain.auth import GrantScope, Permission, Role, validate_grant_target
from blockwart.domain.comment_markdown import render_comment_source
from blockwart.domain.equipment import ROLE_KEYS, set_equipment_labels
from blockwart.domain.interfaces import DEFAULT_ACCESS_TYPE, normalize_interface_data
from blockwart.domain.network_profiles import NETWORK_ROLES, association
from blockwart.domain.network_profiles import network_role as stored_network_role
from blockwart.domain.object_schema import (
    DEVICE_CATEGORIES,
    INSTALLED_SOFTWARE_KINDS,
    NETWORK_CATEGORIES,
)
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE, PlacementError
from blockwart.domain.projects import ProjectCategory, ProjectStatus
from blockwart.domain.provenance import CatalogProvenance
from blockwart.domain.relationships import (
    RELATIONSHIP_RULES,
    RelationshipIntegrityError,
)
from blockwart.domain.release_monitoring import (
    RELEASE_STATUS_VALUES,
)
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.domain.search import normalize_search_text
from blockwart.domain.security import find_secret_violations, redact_secret_values
from blockwart.domain.service_components import (
    put_service_component,
    put_service_component_dependency,
    remove_service_component,
    remove_service_component_dependency,
)
from blockwart.domain.ui_schema import (
    CREATE_KIND_ORDER,
    create_parent_kinds,
    create_root_field_keys,
    get_ui_schema,
    schema_field_payload,
)
from blockwart.models import CatalogObject
from blockwart.schemas.catalog import (
    OBJECT_KINDS as ATTENTION_OBJECT_KINDS,
)
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.schemas.v1 import MAX_OBJECT_ID_LENGTH
from blockwart.services.access import LastOwnerError
from blockwart.services.activity import (
    ActivityQueryError,
    query_activity_page,
)
from blockwart.services.attention import (
    ATTENTION_ITEM_SIGNAL_STATES,
    AttentionQueryError,
    query_attention_page,
)
from blockwart.services.catalog import get_object
from blockwart.services.command_support import form_links_tag, visible_knowledge_data
from blockwart.services.commands import (
    CommandAuthorizationDenied,
    CommandPreconditionFailed,
    authorize_object_command,
    create_attached_device,
    create_catalog_root,
    create_child_object,
    create_object_relationship,
    delete_catalog_object,
    delete_object_relationship,
    move_placement,
    parse_if_match,
    preview_placement_move,
    revision_etag,
    update_catalog_object,
    verify_documentation,
)
from blockwart.services.comments import add_object_comment, query_comment_page
from blockwart.services.grant_management import (
    actor_can_manage_owner_grants,
    adopt_ownerless_object,
    create_managed_grant,
    preview_grant_scope,
    query_object_access,
    revoke_managed_grant,
    search_manageable_principals,
    update_managed_grant,
)
from blockwart.services.pagination import InvalidCursor
from blockwart.services.principal_management import can_change_own_password
from blockwart.services.project_access_preview import project_access_previews
from blockwart.services.project_chronology import (
    add_project_chronology_entry,
    query_project_chronology_page,
    query_project_overview_page,
)
from blockwart.services.project_workspace import item_summary
from blockwart.services.queries import (
    CatalogBrowseReadModel,
    object_id_from_ref,
    primary_name_value,
    query_catalog_browse,
    query_catalog_detail,
    query_device_graph,
    query_network_path,
    query_network_topology,
)
from blockwart.services.read_access import ReadAccess
from blockwart.services.reference_navigation import reference_consumers
from blockwart.services.release_monitoring import (
    check_authorized_service_release,
    query_release_overview,
    release_monitoring_settings,
)
from blockwart.ui.auth import password_router
from blockwart.ui.form_errors import FormRoute, LocalizedFormError, form_error
from blockwart.ui.forms import ParsedForm
from blockwart.ui.i18n import translation_context
from blockwart.ui.impact import Analysis, load_analysis
from blockwart.ui.inventory import inventory_context, inventory_query
from blockwart.ui.object_detail import (
    _detail_navigation_context,
    _detail_template_context,
    _fields_by_key,
    _is_credential_ref,
    _localized_ui_schema_payload,
    _new_owner_scope,
    _project_detail_data,
    _supports_device_attachment_parent,
    access_reference_choices,
    reference_choices,
)
from blockwart.ui.object_fields import (
    ATTACHMENT_RELATION_TYPE,
    CATALOG_KINDS,
    DEVICE_OBJECT_KIND,
    HARDWARE_OBJECT_KINDS,
    NETWORK_ADDRESS_EDIT_KINDS,
    NETWORK_ENDPOINT_EDIT_KINDS,
    NETWORK_PORT_EDIT_KINDS,
    OBJECT_KINDS,
    OBJECT_STATUSES_UI,
    PATH_RELATIONS,
    PLATFORM_TYPES,
    PROJECT_FORM_KEYS,
    PROJECT_KIND,
    REFERENCE_UI_SCHEMA,
    RELATION_TYPES,
    RUNBOOK_FORM_KEYS,
    RUNBOOK_KIND,
    SAFE_DATA_JSON_FALLBACK,
    SERVICE_INFORMATION_OBJECT_KINDS,
)
from blockwart.ui.object_forms import (
    DeviceForm,
    _access_form_rows,
    _apply_device_fields,
    _apply_endpoint_rows,
    _apply_hardware_fields,
    _apply_service_information_fields,
    _bind_row_choices,
    _editable_data_copy,
    _network_form_rows,
    _parse_object_form_data,
    _relationship_metadata_from_form,
    _split_label_values,
    _submitted_form_rows,
    _submitted_gatus_document,
    _validated_address_rows,
    _validated_port_rows,
    path_field_errors,
    retain_omitted_references,
)
from blockwart.ui.object_icons import object_icon_key
from blockwart.ui.project_context import project_return
from blockwart.ui.project_forms import (
    PROJECT_CATEGORY_OPTIONS,
    PROJECT_EVIDENCE_GRADE_OPTIONS,
    PROJECT_MANAGED_BY_KIND_OPTIONS,
    PROJECT_REFERENCE_KIND_OPTIONS,
    PROJECT_REFERENCE_LIST_FIELDS,
    PROJECT_SOURCE_TYPE_OPTIONS,
    PROJECT_STATUS_OPTIONS,
    PROJECT_TABLES,
    PROJECT_TIMELINE_TYPE_OPTIONS,
    ProjectEditSection,
    ProjectForm,
    apply_project_form_data,
    apply_project_workspace_form_data,
    blank_project_rows,
    canonical_project_rows,
    project_form_values,
    project_has_legacy_rows,
    safe_project_form_rows,
    safe_project_form_values,
    submitted_project_controls,
)
from blockwart.ui.project_sections import ProjectSection, project_groups, project_section_records
from blockwart.ui.publications import apply_publication, publication_context, publication_draft
from blockwart.ui.relationships import (
    REMOVABLE_RELATIONS,
    placement_targets,
    relationship_editors,
    removal_actions,
)
from blockwart.ui.rendering import templates
from blockwart.ui.runbook_forms import (
    RUNBOOK_CHANGE_FALLBACK_OPTIONS,
    RUNBOOK_REFERENCE_LIST_FIELDS,
    RUNBOOK_RISK_OPTIONS,
    RUNBOOK_SOURCE_TYPE_OPTIONS,
    RUNBOOK_STATUS_OPTIONS,
    RUNBOOK_TABLES,
    RunbookForm,
    apply_runbook_form_data,
    apply_runbook_step,
    blank_runbook_rows,
    runbook_has_legacy_rows,
    safe_runbook_form_rows,
    safe_runbook_form_values,
    submitted_runbook_step,
)
from blockwart.ui.runbook_workspace import runbook_context, runbook_query
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
    read_access_from_request,
    require_browser_read_access,
    require_browser_write_csrf,
)
from blockwart.ui.write_commands import execute_ui_command, ui_write_context

router = APIRouter(
    route_class=FormRoute,
    tags=["ui"],
    include_in_schema=False,
    dependencies=[Depends(require_browser_read_access)],
)
router.include_router(password_router)

# One choice in both creation dialogs, so a profile can never be combined
# with a device category. The combined values are local to the form.
_SEGMENT_PROFILES = {f"segment:{role}": role for role in NETWORK_ROLES}


def _index_template_context(
    request: Request,
    read_model: CatalogBrowseReadModel,
    *,
    q: str,
    kind: str,
    view: str,
    form: dict[str, str],
    error: str | None,
    show_create_form: bool,
    can_write_enabled: bool,
    form_kind: str | None = None,
    show_create_root_form: bool = False,
    guided: bool = False,
    selected_asset_ref_override: str = "",
    detail_mode: bool = False,
    detail_query_string: str = "",
    topology_mode: str = "placement",
    network_category: str = "",
    include_inherited_services: bool = False,
) -> dict[str, Any]:
    i18n = translation_context(request)
    translator = i18n["t"]
    localized_schemas = _localized_ui_schema_payload(
        str(i18n["locale"]),
        translator,
    )
    acting_principal = read_access_from_request(request).principal
    # Root creation is delegated per kind: a catalog owner may create every
    # root, the narrow project creator exactly one. Offer only what the actor
    # may actually create, so the form never opens on a denied kind.
    root_kind_options = tuple(
        kind for kind in OBJECT_KINDS if acting_principal.may_create_root_kind(kind)
    )
    can_create_root = bool(root_kind_options)
    retry_root = guided and error and show_create_root_form
    show_create_root_form = not guided and show_create_root_form and can_create_root
    selected_form_kind = (
        form_kind if form_kind in OBJECT_KINDS else str(form.get("kind") or OBJECT_KINDS[0])
    )
    if selected_form_kind not in OBJECT_KINDS:
        selected_form_kind = OBJECT_KINDS[0]
    if show_create_root_form and selected_form_kind not in root_kind_options:
        # Keep the submitted form state on the kind the form actually renders,
        # so the control, its fields, and its selected option agree.
        selected_form_kind = root_kind_options[0]
        form = {**form, "kind": selected_form_kind}
    explorer = read_model.explorer
    normalized_query = normalize_search_text(q)
    selected_asset_ref = selected_asset_ref_override or next(
        (
            f"{catalog_object.kind}:{catalog_object.id}"
            for catalog_object in read_model.objects
            if normalized_query
            and normalized_query
            in {
                normalize_search_text(catalog_object.id),
                normalize_search_text(read_model.display_names[catalog_object.id]),
            }
        ),
        next(
            (f"{catalog_object.kind}:{catalog_object.id}" for catalog_object in read_model.objects),
            next(iter(explorer["assets"]), ""),
        ),
    )
    if not selected_asset_ref_override and (sites := explorer.get("sites")):
        if selected_asset_ref not in sites.refs or not normalized_query:
            selected_asset_ref = next(
                (root.ref or root.children[0].ref for root in sites.roots), ""
            )
    create_parents = [
        target
        for target in read_model.relation_targets
        if Permission.CREATE_CHILD in target.capabilities
    ]
    create_parent_options = _create_parent_options(
        create_parents,
        read_model.display_names,
        read_model.create_parent_instances,
    )
    # `create_child` is a generic object grant.  A principal can therefore
    # hold it on an object such as a service or an ordinary network segment
    # that no supported create-flow kind may actually use as its parent.  Do
    # not advertise or open a dead-end create flow in that case.
    show_create_form = not guided and show_create_form and bool(create_parent_options)
    create_kind_options = _create_kind_options(
        create_parent_options,
        localized_schemas,
        translator,
    )
    creatable_kinds = [str(option["kind"]) for option in create_kind_options if option["enabled"]]
    guided_kinds = tuple(
        key for key in OBJECT_KINDS if key in root_kind_options or key in creatable_kinds
    )
    guided_kind = ""
    guided_target = ""
    if guided:
        # A filter is a useful starting point, not permission to create that kind.
        # Never silently change the submitted kind or placement on a retry.
        if (form_kind or kind) in guided_kinds:
            guided_kind = form_kind or kind
        elif not error and len(guided_kinds) == 1:
            guided_kind = guided_kinds[0]
        if guided_kind:
            selected_form_kind = guided_kind
            if retry_root and guided_kind in root_kind_options:
                guided_target = "root"
            elif any(
                parent["ref"] == form.get("relation_target_ref")
                and parent["instance_id"] == form.get("parent_instance_id")
                and guided_kind in parent["child_kinds"]
                for parent in create_parent_options
            ):
                guided_target = form["relation_target_ref"]
    if show_create_form and selected_form_kind not in creatable_kinds:
        # Never open the child create form on a type this principal cannot
        # place. Canonical placement wins over attachment so the ordinary case
        # stays the default, and an empty catalog still falls back to a kind the
        # form can explain.
        selected_form_kind = next(
            (
                kind
                for kind in creatable_kinds
                if localized_schemas[kind]["create_guide"]["relation_type"]
                == CANONICAL_PLACEMENT_RELATION_TYPE
            ),
            next(iter(creatable_kinds), CREATE_KIND_ORDER[0]),
        )
    selected_create_parent = _selected_create_parent(
        create_parent_options,
        form,
        selected_form_kind,
    )
    create_guide = localized_schemas[selected_form_kind].get("create_guide")
    create_parent_summary = (
        translator(
            f"create.parent.{create_guide['relation_type']}",
            parent=f"{selected_create_parent['label']} · {selected_create_parent['ref']}",
        )
        if create_guide is not None and selected_create_parent is not None
        else translator("create.parent.none")
    )
    default_detail_params = [
        ("view", view),
        ("q", q),
        ("kind", kind),
    ]
    if view == "topology" and topology_mode == "network":
        default_detail_params.append(("topology_mode", topology_mode))
        if request.query_params.get("network_view") == "sites":
            default_detail_params.append(("network_view", "sites"))
        if network_category:
            default_detail_params.append(("network_category", network_category))
        if include_inherited_services:
            default_detail_params.append(("services", "1"))
    return {
        "title": "Blockwart",
        "objects": read_model.objects,
        "q": q,
        "kind": kind,
        "view": view,
        "topology_mode": topology_mode,
        "network_category": network_category,
        "network_categories": tuple(sorted(NETWORK_CATEGORIES)),
        "segment_profiles": _SEGMENT_PROFILES,
        "role_keys": ROLE_KEYS,
        "include_inherited_services": include_inherited_services,
        "is_filtered": bool(q or kind),
        "object_kinds": CATALOG_KINDS if view == "catalog" else OBJECT_KINDS,
        "object_statuses": OBJECT_STATUSES_UI,
        "platform_types": PLATFORM_TYPES,
        "environment_values": ENVIRONMENT_VALUES,
        "device_categories": sorted(DEVICE_CATEGORIES),
        "runbook_statuses": RUNBOOK_STATUS_OPTIONS,
        "runbook_risks": RUNBOOK_RISK_OPTIONS,
        "runbook_change_fallbacks": RUNBOOK_CHANGE_FALLBACK_OPTIONS,
        "runbook_source_types": RUNBOOK_SOURCE_TYPE_OPTIONS,
        "project_categories": PROJECT_CATEGORY_OPTIONS,
        "project_statuses": PROJECT_STATUS_OPTIONS,
        "project_source_types": PROJECT_SOURCE_TYPE_OPTIONS,
        "project_reference_kinds": PROJECT_REFERENCE_KIND_OPTIONS,
        "project_evidence_grades": PROJECT_EVIDENCE_GRADE_OPTIONS,
        "project_owner_kinds": PROJECT_MANAGED_BY_KIND_OPTIONS,
        "project_timeline_types": PROJECT_TIMELINE_TYPE_OPTIONS,
        "ui_schemas": localized_schemas,
        "form_ui_schema": localized_schemas[selected_form_kind],
        # One create control per canonical data path, so a path shared by two
        # kinds cannot become two controls writing the same stored value.
        "create_root_field_keys": create_root_field_keys(
            localized_schemas,
            selected_form_kind,
        ),
        "create_fields_by_key": {
            **{
                str(field["key"]): field
                for schema in localized_schemas.values()
                for field in schema["create_field_definitions"]
            },
            **_fields_by_key(localized_schemas[selected_form_kind]["create_field_definitions"]),
        },
        "display_names": read_model.display_names,
        "object_counts": read_model.object_counts,
        "health_counts": read_model.health_counts,
        "total_objects": read_model.total_objects,
        "relationship_count": read_model.relationship_count,
        "error": error,
        "form": form,
        "systems": read_model.systems,
        "show_guided_form": guided and bool(guided_kinds or error),
        "guided_kinds": guided_kinds,
        "guided_kind": guided_kind,
        "guided_target": guided_target,
        "max_object_id_length": MAX_OBJECT_ID_LENGTH,
        "create_parent_options": create_parent_options,
        "create_kind_options": create_kind_options,
        "create_guide": create_guide,
        "selected_create_parent_ref": (
            selected_create_parent["ref"] if selected_create_parent else ""
        ),
        "create_parent_summary": create_parent_summary,
        "relation_types": RELATION_TYPES,
        "show_create_form": show_create_form,
        "explorer": explorer,
        "icon_keys": {obj.id: object_icon_key(obj) for obj in read_model.all_objects},
        "sites": explorer.get("sites"),
        "selected_asset_ref": selected_asset_ref,
        "detail_mode": detail_mode,
        "detail_query_string": detail_query_string or urlencode(default_detail_params),
        "unassigned_count": (
            len(explorer["standalone_systems"])
            + len(explorer["standalone_services"])
            + sum(len(branch["services"]) for branch in explorer["standalone_systems"])
        ),
        "can_write": can_write_enabled,
        "can_create": bool(create_parent_options),
        "can_create_root": can_create_root,
        "root_kind_options": root_kind_options,
        "show_create_root_form": show_create_root_form,
        "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
        **i18n,
    }


def _create_parent_options(
    create_parents: list[Any],
    display_names: dict[str, str],
    parent_instances: dict[str, str],
) -> list[dict[str, Any]]:
    """Describe every authorized parent the child create flow can actually use.

    A parent that no supported child kind accepts is left out entirely: it can
    only produce a rejected write, so offering it would misrepresent the
    `create_child` boundary instead of explaining it.
    """

    options: list[dict[str, Any]] = []
    for target in create_parents:
        child_kinds = _create_child_kinds_for_parent(target)
        if not child_kinds:
            continue
        options.append(
            {
                "ref": f"{target.kind}:{target.id}",
                "id": target.id,
                "instance_id": parent_instances[target.id],
                "kind": target.kind,
                "label": display_names.get(target.id, target.id),
                "child_kinds": child_kinds,
            }
        )
    return options


def _create_child_kinds_for_parent(target: Any) -> tuple[str, ...]:
    """Return the child kinds one authorized parent object accepts."""

    accepted: list[str] = []
    for kind in CREATE_KIND_ORDER:
        parent_kinds = create_parent_kinds(kind)
        if target.kind not in parent_kinds:
            continue
        if kind == DEVICE_OBJECT_KIND and not _supports_device_attachment_parent(target):
            continue
        accepted.append(kind)
    return tuple(accepted)


def _selected_create_parent(
    create_parent_options: list[dict[str, Any]],
    form: dict[str, str],
    selected_kind: str,
) -> dict[str, Any] | None:
    """Resolve the parent the create form shows as selected."""

    submitted_ref = form.get("relation_target_ref", "")
    submitted_system = form.get("hosted_on_system_id", "")
    submitted = next(
        (
            option
            for option in create_parent_options
            if option["ref"] == submitted_ref
            or (submitted_system and option["id"] == submitted_system)
        ),
        None,
    )
    if submitted is not None and selected_kind in submitted["child_kinds"]:
        return submitted
    return next(
        (option for option in create_parent_options if selected_kind in option["child_kinds"]),
        None,
    )


def _create_kind_options(
    create_parent_options: list[dict[str, Any]],
    localized_schemas: dict[str, dict[str, Any]],
    translator: Any,
) -> list[dict[str, Any]]:
    """Describe the asset types of the create form, including why one is off."""

    available_kinds = {
        child_kind for option in create_parent_options for child_kind in option["child_kinds"]
    }
    options: list[dict[str, Any]] = []
    for kind in CREATE_KIND_ORDER:
        guide = localized_schemas[kind]["create_guide"]
        enabled = kind in available_kinds
        if enabled:
            reason = ""
        elif not guide["parent_kinds"]:
            reason = translator("create.kind.reason.root_only")
        else:
            reason = translator("create.kind.reason.no_parent")
        options.append(
            {
                "kind": kind,
                "label": translator(f"kind.{kind}"),
                "enabled": enabled,
                "reason": reason,
                "purpose": guide["purpose"],
                "placement": guide["placement"],
            }
        )
    return options


@router.get("/", response_class=HTMLResponse)
def index(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    q: str = "",
    kind: str = "",
    create: str = "",
    create_root: str = "",
    view: str = "catalog",
    topology_mode: str = "placement",
    network_category: str = "",
    services: str = "",
):
    inventory = inventory_query(request)
    access = read_access_from_request(request)
    selected_view = view if view in {"catalog", "topology"} else "catalog"
    kinds = CATALOG_KINDS if selected_view == "catalog" else OBJECT_KINDS
    normalized_kind = kind if kind in kinds else ""
    selected_topology_mode = (
        topology_mode if topology_mode in {"placement", "network"} else "placement"
    )
    site_map = (
        selected_view == "topology" and selected_topology_mode == "network"
        and request.query_params.get("network_view") == "sites"
    )
    # The site map includes members of different types. Its creation default
    # must not turn into a hidden filter when switching topology modes.
    if site_map:
        normalized_kind = ""
    selected_network_category = network_category if network_category in NETWORK_CATEGORIES else ""
    include_inherited_services = services in {"1", "true"}
    read_model = query_catalog_browse(
        session,
        access,
        query="" if inventory else q,
        kind=None if inventory else normalized_kind or None,
        include_references=selected_view == "catalog" and not inventory,
        include_sites=not inventory and (
            site_map or (selected_view == "catalog" and normalized_kind == "network")
        ),
        include_network_topology=(
            selected_view == "topology" and selected_topology_mode == "network" and not site_map
        ),
        include_inherited_services=include_inherited_services,
        network_category=selected_network_category or None,
    )
    create_enabled = any(
        Permission.CREATE_CHILD in target.capabilities for target in read_model.relation_targets
    )
    form = _empty_form()
    if site_map:
        form["kind"] = "network"
    elif normalized_kind in OBJECT_KINDS:
        form["kind"] = normalized_kind
    if normalized_kind == PROJECT_KIND:
        minimal_project = minimal_object_data(PROJECT_KIND)
        form["category"] = str(minimal_project["category"])
        form["project_status"] = str(minimal_project["project_status"])
    if normalized_kind == RUNBOOK_KIND:
        minimal_runbook = minimal_object_data(RUNBOOK_KIND)
        form["runbook_status"] = str(minimal_runbook["runbook_status"])
        form["approval_required"] = "false"
    context = _index_template_context(
        request,
        read_model,
        q=q,
        kind=normalized_kind,
        form_kind="network" if site_map else None,
        view=selected_view,
        form=form,
        error=None,
        show_create_form=create_enabled and create == "1",
        show_create_root_form=create_root == "1",
        guided=request.query_params.get("add") == "1",
        can_write_enabled=False,
        topology_mode=selected_topology_mode,
        network_category=selected_network_category,
        include_inherited_services=include_inherited_services,
    )
    if inventory:
        context.update(inventory_context(session, access, inventory, read_model.explorer))
    return templates.TemplateResponse(
        request, "inventory.html" if inventory else "index.html", context=context
    )


def _attention_href(item: AttentionItem) -> str | None:
    """Keep record and catalog links intact; land on a readable detail panel."""
    target = item.target
    if target.scope != "object" or not target.detail_path:
        return target.detail_path
    section = {
        "lifecycle": "overview",
        "monitoring": "monitoring-title",
        "endpoint": "monitoring-title",
        "release": "release-monitoring-title",
        "provenance": "documentation",
        "source_coverage": "documentation-source",
        "placement": "relationships",
        "relationship_integrity": "relationships",
        "runbook": "relationships" if target.kind == "service" else "runbook-title",
        "knowledge": "project-classification-title",
    }.get(item.category)
    if item.detail_code == "adoption_available":
        section = "object-permissions-title"
    return f"{target.detail_path}#{section}" if section else target.detail_path


@router.get("/attention", response_class=HTMLResponse)
def attention_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    category: str | None = None,
    severity: str | None = None,
    signal_state: str | None = None,
    kind: str | None = None,
    reason_code: str | None = None,
    cursor: str | None = None,
):
    """Render the authorized attention view from the shared application result."""
    access = read_access_from_request(request)
    try:
        page = query_attention_page(
            session,
            access,
            channel="ui",
            category=category or None,
            severity=severity or None,
            signal_state=signal_state or None,
            kind=kind or None,
            reason_code=reason_code or None,
            limit=100,
            cursor=cursor,
            direction="asc",
            include_total=False,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid pagination cursor") from exc
    except AttentionQueryError as exc:
        raise HTTPException(status_code=400, detail="Invalid attention filter") from exc
    params = {
        "category": category,
        "severity": severity,
        "signal_state": signal_state,
        "kind": kind,
        "reason_code": reason_code,
        "cursor": page.next_cursor,
    }
    next_url = (
        f"/attention?{urlencode({key: value for key, value in params.items() if value})}"
        if page.next_cursor
        else None
    )
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "attention.html",
        context={
            "title": i18n["t"]("attention.title"),
            "summary": page.summary,
            "items": page.items,
            "attention_href": _attention_href,
            "categories": list(ATTENTION_CATEGORY_VALUES),
            "kinds": list(ATTENTION_OBJECT_KINDS),
            "reason_codes": list(ATTENTION_REASON_VALUES),
            "severities": list(ATTENTION_SEVERITY_VALUES),
            "signal_states": sorted(ATTENTION_ITEM_SIGNAL_STATES),
            "selected_category": category or "",
            "selected_severity": severity or "",
            "selected_signal_state": signal_state or "",
            "selected_kind": kind or "",
            "selected_reason_code": reason_code or "",
            "generated_at": page.generated_at,
            "next_url": next_url,
            **i18n,
        },
    )


@router.get("/activity", response_class=HTMLResponse)
def activity_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    event_type: str | None = None,
    since: str | None = None,
    cursor: str | None = None,
):
    """Render the authorized activity feed from the shared application result."""
    access = read_access_from_request(request)
    try:
        page = query_activity_page(
            session,
            access,
            since=since or None,
            event_type=event_type or None,
            limit=100,
            cursor=cursor,
            direction="desc",
            include_total=False,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid pagination cursor") from exc
    except ActivityQueryError as exc:
        raise HTTPException(status_code=400, detail="Invalid activity filter") from exc
    params = {
        "event_type": event_type,
        "since": since,
        "cursor": page.next_cursor,
    }
    next_url = (
        f"/activity?{urlencode({key: value for key, value in params.items() if value})}"
        if page.next_cursor
        else None
    )
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "activity.html",
        context={
            "title": i18n["t"]("activity.title"),
            "items": page.items,
            "event_types": list(ACTIVITY_EVENT_TYPES),
            "selected_event_type": event_type or "",
            "selected_since": since or "",
            "generated_at": page.generated_at,
            "next_url": next_url,
            **i18n,
        },
    )


@router.get("/release-updates", response_class=HTMLResponse)
def release_updates_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    status: str | None = None,
    cursor: str | None = None,
):
    access = read_access_from_request(request)
    try:
        page = query_release_overview(
            session,
            access,
            status=status or None,
            limit=100,
            cursor=cursor,
            direction="asc",
            include_total=False,
        )
    except (InvalidCursor, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid release filter") from exc
    parameters = {"status": status or "", "cursor": page.next_cursor or ""}
    next_url = (
        f"/release-updates?{urlencode({key: value for key, value in parameters.items() if value})}"
        if page.next_cursor
        else None
    )
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "release_updates.html",
        context={
            "title": i18n["t"]("release_updates.title"),
            "items": page.items,
            "statuses": RELEASE_STATUS_VALUES,
            "selected_status": status or "",
            "generated_at": page.generated_at,
            "next_url": next_url,
            **i18n,
        },
    )


@router.get("/attention/filters/normalize")
def normalize_attention_filter_submission(
    category: str | None = None,
    severity: str | None = None,
    signal_state: str | None = None,
    kind: str | None = None,
    reason_code: str | None = None,
) -> RedirectResponse:
    """Redirect a native attention filter form to its canonical typed URL."""
    parameters = [
        (name, value)
        for name, value in (
            ("category", category),
            ("severity", severity),
            ("signal_state", signal_state),
            ("kind", kind),
            ("reason_code", reason_code),
        )
        if value not in (None, "")
    ]
    target = "/attention"
    if parameters:
        target = f"{target}?{urlencode(parameters)}"
    return RedirectResponse(target, status_code=303)


@router.get("/projects", response_class=HTMLResponse)
def project_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    project_category: ProjectCategory | None = None,
    project_status: ProjectStatus | None = None,
    cursor: str | None = None,
    q: str = "",
):
    access = read_access_from_request(request)
    q = q.strip()
    try:
        page = query_project_overview_page(
            session,
            access,
            project_category=project_category,
            project_status=project_status,
            search=q,
            limit=100,
            cursor=cursor,
            sort="last_activity",
            direction="desc",
            include_total=False,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid pagination cursor") from exc
    params = {
        "project_category": project_category,
        "project_status": project_status,
        "q": q,
        "cursor": page.next_cursor,
    }
    next_url = (
        f"/projects?{urlencode({key: value for key, value in params.items() if value})}"
        if page.next_cursor
        else None
    )
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "projects.html",
        context={
            "title": i18n["t"]("project.workspace.overview_title"),
            "projects": page.items,
            "q": q,
            "selected_category": project_category or "",
            "selected_status": project_status or "",
            "category_choices": [
                (key, i18n["t"](f"project.category.{key}")) for key in PROJECT_CATEGORY_OPTIONS
            ],
            "status_choices": [
                (key, i18n["t"](f"project.status.{key}")) for key in PROJECT_STATUS_OPTIONS
            ],
            "next_url": next_url,
            "can_create_root": access.principal.may_create_root_kind(PROJECT_KIND),
            **i18n,
        },
    )


@router.get("/projects/filters/normalize")
def normalize_project_filter_submission(
    project_category: str | None = None,
    project_status: str | None = None,
    q: str = "",
) -> RedirectResponse:
    """Redirect a native Project filter form to its canonical typed URL."""
    parameters = [
        (name, value)
        for name, value in (
            ("project_category", project_category),
            ("project_status", project_status),
            ("q", q.strip()),
        )
        if value not in (None, "")
    ]
    target = "/projects"
    if parameters:
        target = f"{target}?{urlencode(parameters)}"
    return RedirectResponse(target, status_code=303)


def _require_editable_links(kind: str, data: dict) -> None:
    if kind in (PROJECT_KIND, RUNBOOK_KIND) and not form_links_tag(kind, data):
        raise HTTPException(400, "Repair legacy references before using the structured editor.")


def _draft_etag(if_match: str) -> str:
    """Keep the original precondition without reflecting arbitrary submitted text."""
    try:
        return revision_etag(parse_if_match(if_match))
    except (CommandPreconditionFailed, ValueError):
        return ""


def _draft_links_tag(submitted: str | None) -> str | None:
    """Keep only the original well-formed digest; the command checks freshness."""
    return submitted if submitted and re.fullmatch(r"[a-f0-9]{64}", submitted) else None


def _runbook_response(
    request: Request,
    session: Session,
    object_id: str | None,
    *,
    tab: str = "instructions",
    edit_step: int | None = None,
    draft: dict[str, str] | None = None,
    submitted_etag: str = "",
    submitted_links_tag: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    context = runbook_context(request, session, read_access_from_request(request), object_id)
    selected = context["selected"]
    i18n = translation_context(request)
    context.update(
        i18n,
        title=f"{selected.label if selected else i18n['t']('context.runbooks')} - Blockwart",
        tab=tab if tab in ("verification", "fallback") else "instructions",
        csrf_token=request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
    )
    if not selected:
        context["status_choices"] = [
            (key, i18n["t"](f"runbook.status.{key}")) for key in context["statuses"]
        ]
        context["target_choices"] = [
            (ref, f"{obj.label} · {ref}") for ref, obj in context["targets"]
        ]
    if selected and selected.visibility == "detail":
        context.update(
            object_etag=(
                revision_etag(selected.revision) if draft is None else _draft_etag(submitted_etag)
            ),
            links_tag=(
                form_links_tag(selected.kind, selected.data)
                if draft is None else _draft_links_tag(submitted_links_tag)
            ),
        )
        if context["can_write"] and edit_step is not None:
            context.update(edit_step=edit_step, draft=redact_secret_values(draft), error=error)
    response = templates.TemplateResponse(
        request,
        "runbook_workspace.html" if selected else "runbooks.html",
        context=context,
        status_code=status_code,
    )
    if selected and selected.visibility == "detail":
        response.headers["ETag"] = revision_etag(selected.revision)
    return response


@router.get("/runbooks", response_class=HTMLResponse)
def runbook_overview(request: Request, session: Annotated[Session, Depends(get_session)]):
    return _runbook_response(request, session, None)


@router.get("/runbooks/{object_id}", response_class=HTMLResponse)
def runbook_workspace(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    tab: str = "instructions",
    edit_step: int | None = None,
):
    return _runbook_response(request, session, object_id, tab=tab, edit_step=edit_step)


@router.post(
    "/runbooks/{object_id}/steps/{step_number}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_runbook_step(
    request: Request,
    object_id: str,
    step_number: int,
    session: Annotated[Session, Depends(get_session)],
    fields: Annotated[dict[str, str], Depends(submitted_runbook_step)],
    if_match: Annotated[str, Form()] = "",
    if_links_match: Annotated[str | None, Form()] = None,
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session, context, object_id=object_id, permission=Permission.WRITE,
        ),
    )
    existing = get_object(session, object_id)
    if existing is None or existing.kind != RUNBOOK_KIND:
        raise HTTPException(404, "Catalog object not found")
    try:
        data = visible_knowledge_data(existing.kind, existing.data, access.policy)
        _require_editable_links(existing.kind, data)
        apply_runbook_step(data, step_number, fields)
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=object_id,
            kind=RUNBOOK_KIND,
            label=existing.label,
            status=existing.status,
            summary=existing.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(request, if_match, existing.revision),
                if_links_match=if_links_match,
            ),
        )
    except (HTTPException, ValueError) as exc:
        if isinstance(exc, HTTPException) and exc.status_code == 403:
            raise
        return _runbook_response(
            request,
            session,
            object_id,
            edit_step=step_number,
            draft=fields,
            submitted_etag=if_match,
            submitted_links_tag=if_links_match,
            error=form_error(request, exc, fallback="ui06.runbook.invalid"),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 400,
        )
    return RedirectResponse(
        f"/runbooks/{object_id}{runbook_query(request)}#runbook-step-{step_number}",
        status_code=303,
    )


def _project_workspace_response(
    request: Request,
    session: Session,
    object_id: str,
    *,
    error: str | None = None,
    edit: bool = False,
    edit_section: ProjectEditSection | None = None,
    section: ProjectSection = "overview",
    section_cursor: str | None = None,
    chronology_body: str = "",
    chronology_kind: str = "",
    submitted_form: ProjectForm | None = None,
    submitted_controls: frozenset[str] | None = None,
    submitted_etag: str = "",
    submitted_links_tag: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    access = read_access_from_request(request)
    read_model = query_catalog_detail(session, object_id, access)
    if read_model is None or read_model.catalog_object.kind != PROJECT_KIND:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    project = read_model.catalog_object
    i18n = translation_context(request)
    if project.visibility == "stub":
        context = {
            "title": f"{project.label} - Blockwart",
            "object": project,
            "is_stub": True,
            "can_write": False,
            "error": None,
            **i18n,
        }
    else:
        can_write = Permission.WRITE in project.capabilities
        if not can_write:
            edit = False
            edit_section = None
        if edit or edit_section:
            section = "overview"
        groups = project_groups(read_model)
        try:
            records = (
                project_section_records(session, access, object_id, section, section_cursor)
                if not edit
                else None
            )
            chronology_page = query_project_chronology_page(
                session, access, object_id=object_id, limit=100,
                cursor=request.query_params.get("chronology_cursor"), include_total=False,
            )
        except InvalidCursor as exc:
            raise HTTPException(400, "Invalid pagination cursor") from exc
        chronology = (
            []
            if chronology_page is None
            else [
                {
                    **entry.model_dump(),
                    "rendered_html": render_comment_source(entry.body, entry.format),
                }
                for entry in chronology_page.items
            ]
        )
        detail = _project_detail_data(project.data, read_model.object_map)
        form_values = project_form_values(project.data)
        source_rows = canonical_project_rows(project.data, "sources") or blank_project_rows(
            "sources"
        )
        if submitted_form is not None:
            form_values.update(
                safe_project_form_values(submitted_form, submitted_controls=submitted_controls)
            )
            source_rows = safe_project_form_rows(submitted_form, "sources")
        context = {
            "title": f"{project.label} - Blockwart",
            "object": project,
            "is_stub": False,
            "can_write": can_write,
            "edit": edit,
            "edit_section": edit_section if not edit else None,
            "section": section,
            "section_records": records,
            "project_groups": groups,
            "project_count": sum(map(len, groups.values())),
            "can_create_root": access.principal.may_create_root_kind(PROJECT_KIND),
            "chronology_body": redact_secret_values(chronology_body),
            "chronology_kind": chronology_kind,
            "error": error,
            "project": detail,
            "external_access": project_access_previews(
                session, access, [session.get(CatalogObject, object_id)],
            ).get(object_id),
            "project_form": form_values,
            "reference_choices": reference_choices(read_model) if edit and can_write else {},
            "source_rows": source_rows,
            "project_source_types": PROJECT_SOURCE_TYPE_OPTIONS,
            "project_reference_kinds": PROJECT_REFERENCE_KIND_OPTIONS,
            "chronology": chronology,
            "item_summary": item_summary(session, access, object_id, project_data=project.data),
            "chronology_next_cursor": chronology_page.next_cursor if chronology_page else None,
            "project_statuses": PROJECT_STATUS_OPTIONS,
            "chronology_kinds": (
                "intent",
                "implementation",
                "result",
                "decision",
                "milestone",
                "blocker",
                "note",
            ),
            "object_etag": (
                revision_etag(project.revision)
                if submitted_form is None
                else _draft_etag(submitted_etag)
            ),
            "links_tag": (
                _draft_links_tag(submitted_links_tag)
                if error
                else form_links_tag(project.kind, project.data)
            ),
            "chronology_idempotency_key": f"ui-project-chronology-{uuid4().hex}",
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **i18n,
        }
    response = templates.TemplateResponse(
        request,
        "project_workspace.html",
        context=context,
        status_code=status_code,
    )
    if project.visibility == "detail":
        response.headers["ETag"] = revision_etag(project.revision)
    return response


@router.get("/projects/{object_id}", response_class=HTMLResponse)
def project_workspace(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    edit: bool = False,
    edit_section: ProjectEditSection | None = None,
    section: ProjectSection = "overview",
    section_cursor: str | None = None,
):
    return _project_workspace_response(
        request,
        session,
        object_id,
        edit=edit,
        edit_section=edit_section,
        section=section,
        section_cursor=section_cursor,
    )


@router.post(
    "/projects/{object_id}/work",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_project_workspace(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    project_form: Annotated[ProjectForm, Depends()],
    submitted_controls: Annotated[frozenset[str], Depends(submitted_project_controls)],
    edit_section: Annotated[ProjectEditSection | None, Form()] = None,
    if_links_match: Annotated[str | None, Form()] = None,
    if_match: Annotated[str, Form()] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    try:
        existing = get_object(session, object_id)
        if existing is None or existing.kind != PROJECT_KIND:
            raise HTTPException(status_code=404, detail="Catalog object not found")
        data = visible_knowledge_data(existing.kind, existing.data, access.policy)
        _require_editable_links(existing.kind, data)
        retain_omitted_references(existing.kind, data, project_form.values, submitted_controls)
        apply_project_workspace_form_data(
            data,
            project_form,
            edit_section=edit_section,
            submitted_controls=submitted_controls,
            preserve_legacy_sources=project_has_legacy_rows(data, "sources"),
        )
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=object_id,
            kind=PROJECT_KIND,
            label=existing.label,
            status=existing.status,
            summary=existing.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                if_links_match=if_links_match,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing.revision,
                ),
            ),
        )
    except (HTTPException, ValidationError, ValueError) as exc:
        return _project_workspace_response(
            request,
            session,
            object_id,
            error=(
                form_error(request, exc)
                if isinstance(exc, HTTPException)
                else _project_form_error(request, exc)
            ),
            edit=edit_section is None,
            edit_section=edit_section,
            submitted_form=project_form,
            submitted_controls=submitted_controls,
            submitted_etag=if_match,
            submitted_links_tag=if_links_match,
            status_code=400,
        )
    return RedirectResponse(f"/projects/{object_id}", status_code=303)


@router.post(
    "/projects/{object_id}/chronology",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def append_project_chronology_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    chronology_kind: Annotated[str, Form(max_length=24)],
    body: Annotated[str, Form(max_length=4000)],
    idempotency_key: Annotated[str, Form(max_length=128)],
):
    if chronology_kind not in {
        "intent",
        "implementation",
        "result",
        "decision",
        "milestone",
        "blocker",
        "note",
    }:
        return _project_workspace_response(
            request,
            session,
            object_id,
            error=translation_context(request)["t"]("validation.chronology"),
            section="chronology",
            chronology_body=body,
            status_code=400,
        )
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    settings = request.app.state.settings
    try:
        execute_ui_command(
            session,
            context,
            lambda: add_project_chronology_entry(
                session,
                context,
                object_id=object_id,
                kind=chronology_kind,
                body=body,
                idempotency_key=idempotency_key,
                idempotency_ttl_seconds=settings.idempotency_ttl_seconds,
            ),
        )
    except (HTTPException, ValueError) as exc:
        return _project_workspace_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            section="chronology",
            chronology_body=body,
            chronology_kind=chronology_kind,
            status_code=400,
        )
    return RedirectResponse(f"/projects/{object_id}#chronology", status_code=303)


@router.get("/settings/schema", response_class=HTMLResponse)
def schema_settings(
    request: Request,
    kind: str = "system",
):
    selected_kind = kind if kind in OBJECT_KINDS else "system"
    return templates.TemplateResponse(
        request,
        "schema_settings.html",
        context=_schema_settings_context(
            request,
            selected_kind=selected_kind,
        ),
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_hub(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
):
    access = read_access_from_request(request)
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "settings.html",
        context={
            "title": i18n["t"]("settings.title"),
            "can_change_password": can_change_own_password(session, access),
            "is_platform_admin": access.principal.is_admin,
            **i18n,
        },
    )


def _schema_settings_context(
    request: Request,
    *,
    selected_kind: str,
) -> dict[str, Any]:
    i18n = translation_context(request)
    schemas = _localized_ui_schema_payload(str(i18n["locale"]), i18n["t"])
    schema = schemas[selected_kind]
    schema_fields = list(schema["schema_fields"])
    return {
        "title": i18n["t"]("schema.title"),
        "object_kinds": OBJECT_KINDS,
        "selected_kind": selected_kind,
        "ui_schema": schema,
        "schema_fields": schema_fields,
        "schema_fields_by_key": _fields_by_key(schema_fields),
        "create_fields": list(schema["create_field_definitions"]),
        "ui_schemas": schemas,
        **i18n,
    }


def _render_object_detail(
    request: Request,
    session: Session,
    object_id: str,
    *,
    read_model: Any | None = None,
    analysis: Analysis | None = None,
    error: str | None,
    notice: str | None = None,
    edit_section: str,
    can_write_enabled: bool,
    relationship_form: Mapping[str, Any] | None = None,
    editor_if_match: str | None = None,
    editor_if_links_match: str | None = None,
    form_rows: Mapping[str, list[Mapping[str, Any]]] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    access = read_access_from_request(request)
    detail_read_model = read_model or query_catalog_detail(
        session,
        object_id,
        access,
    )
    if detail_read_model is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    device_graph = query_device_graph(
        session,
        object_id,
        access,
    )
    network_topology = query_network_topology(
        session,
        object_id,
        access,
    )
    navigation = _detail_navigation_context(request, object_id)
    browse_read_model = query_catalog_browse(
        session,
        access,
        query=str(navigation["q"]),
        kind=str(navigation["kind"]) or None,
        include_references=navigation["view"] == "catalog",
        include_sites=(
            navigation["view"] == "catalog" and navigation["kind"] == "network"
        ) or (
            navigation["view"] == "topology" and navigation["topology_mode"] == "network"
            and request.query_params.get("network_view") == "sites"
        ),
    )
    object_ref = f"{detail_read_model.catalog_object.kind}:{detail_read_model.catalog_object.id}"
    if detail_read_model.catalog_object.visibility == "stub":
        can_write_enabled = False
        can_manage_access_enabled = False
        edit_section = ""
    else:
        can_write_enabled = Permission.WRITE in detail_read_model.catalog_object.capabilities
        can_manage_access_enabled = (
            Permission.MANAGE_ACCESS in detail_read_model.catalog_object.capabilities
        )
        edit_allowed = {
            "permissions": can_manage_access_enabled,
            "reference-content": (
                detail_read_model.catalog_object.kind == "credential_reference"
                and Permission.WRITE_REFERENCE_CONTENT
                in detail_read_model.catalog_object.capabilities
            ),
        }.get(edit_section, can_write_enabled)
        if edit_section and not edit_allowed:
            edit_section = ""
    principal_query = request.query_params.get("principal_q", "")[:100].strip()
    grant_access = None
    grant_scope_preview = None
    principal_results: tuple[Any, ...] = ()
    can_manage_owner_grants = False
    if can_manage_access_enabled:
        grant_context = ui_write_context(request, access)
        grant_access = query_object_access(
            session,
            grant_context,
            object_id=object_id,
        )
        can_manage_owner_grants = actor_can_manage_owner_grants(grant_context, object_id=object_id)
        object_kind = detail_read_model.catalog_object.kind
        try:
            selected_role = Role(request.query_params.get("preview_role", Role.DISCOVERER))
            if selected_role == Role.OWNER and not can_manage_owner_grants:
                raise ValueError("Owner is not a selectable role")
            default_scope = (
                _new_owner_scope(object_kind) if selected_role == Role.OWNER else GrantScope.SELF
            )
            selected_scope = GrantScope(request.query_params.get("preview_scope", default_scope))
            validate_grant_target(selected_role, selected_scope, object_kind=object_kind)
        except ValueError:
            selected_role, selected_scope = Role.DISCOVERER, GrantScope.SELF
        try:
            grant_scope_preview = preview_grant_scope(
                session, grant_context, object_id=object_id,
                scope=selected_scope, role=selected_role,
            )
        except CommandAuthorizationDenied:
            # A manually selected Owner-only scope must not expose hidden
            # reach or turn an otherwise accessible detail page into a 500.
            grant_scope_preview = preview_grant_scope(
                session, grant_context, object_id=object_id,
                scope=GrantScope.SELF, role=Role.DISCOVERER,
            )
        if len(principal_query) >= 2:
            principal_results = search_manageable_principals(
                session,
                grant_context,
                object_id=object_id,
                query=principal_query,
            )
    context = _index_template_context(
        request,
        browse_read_model,
        q=str(navigation["q"]),
        kind=str(navigation["kind"]),
        view=str(navigation["view"]),
        form=_empty_form(),
        error=None,
        show_create_form=False,
        can_write_enabled=can_write_enabled,
        selected_asset_ref_override=object_ref,
        detail_mode=True,
        detail_query_string=str(navigation["detail_query_string"]),
        topology_mode=str(navigation["topology_mode"]),
        network_category=str(navigation["network_category"]),
        include_inherited_services=bool(navigation["include_inherited_services"]),
    )
    context.update(
        _detail_template_context(
            request,
            detail_read_model,
            ui_schemas=context["ui_schemas"],
            error=error,
            notice=notice or _relationship_notice(request),
            edit_section=edit_section,
            can_write_enabled=can_write_enabled,
            can_manage_access_enabled=can_manage_access_enabled,
            can_manage_owner_grants=can_manage_owner_grants,
            grant_access=grant_access,
            grant_scope_preview=grant_scope_preview,
            principal_results=principal_results,
            principal_query=principal_query,
            device_graph=device_graph,
            network_topology=network_topology,
            relationship_form=relationship_form,
            form_rows=form_rows,
        )
    )
    if can_write_enabled:
        write_context = ui_write_context(request, access)
        context["removal_actions"] = removal_actions(write_context, detail_read_model)
        context["placement_targets"] = placement_targets(write_context, detail_read_model)
        if edit_section == "relationship-add":
            _add_relationship_editors(context, session, write_context, detail_read_model)
    if (detail_read_model.catalog_object.kind == "project"
            and detail_read_model.catalog_object.visibility == "detail"):
        context["external_access"] = project_access_previews(
            session, access, [session.get(CatalogObject, object_id)],
        ).get(object_id)
    # Only the retained draft belongs to the submitted revision. Other forms
    # and the response ETag still describe the current read model.
    context["editor_etag"] = (
        context.get("object_etag")
        if editor_if_match is None
        else _draft_etag(editor_if_match)
    )
    if (
        edit_section == "overview" and context.get("can_write") and context.get("equipment")
        and form_rows and form_rows.get("equipment")
    ):
        context["equipment_draft"] = {**context["equipment"], **form_rows["equipment"][0]}
    if editor_if_match is not None and edit_section in {PROJECT_KIND, RUNBOOK_KIND}:
        context["links_tag"] = _draft_links_tag(editor_if_links_match)
    context.update(navigation)
    context["analysis"] = analysis
    obj = detail_read_model.catalog_object
    if obj.visibility == "detail" and obj.kind == "service":
        context["detail_edit_hrefs"]["publications"] = context["detail_href"] + "&edit=publications"
        context["publication"] = publication_context(
            detail_read_model, request.query_params.get("publication", "new"),
            (form_rows or {}).get("publications"),
        )
    if request.method == "GET" and obj.visibility == "detail":
        context["project_return"] = project_return(
            request, session, access, detail_read_model.object_map
        )
    if context.get("is_credential_reference"):
        context["reference_consumers"] = reference_consumers(session, detail_read_model)
        settings = request.app.state.settings
        context["safe_configured"] = bool(settings.safe_url.rstrip("/") and settings.safe_auth_file)
    if obj.visibility == "detail" and obj.kind in RELATIONSHIP_RULES["routes_via"].from_kinds:
        destination = request.query_params.get("destination", "").strip()
        try:
            context["network_path"] = query_network_path(
                session, object_id, access, destination=destination or None
            )
        except ValueError:
            context["invalid_destination"] = destination
    context["detail_mode"] = True
    response = templates.TemplateResponse(
        request,
        "index.html",
        context=context,
        status_code=status_code,
    )
    if detail_read_model.catalog_object.visibility == "detail":
        response.headers["ETag"] = revision_etag(detail_read_model.catalog_object.revision)
    return response


def _detail_redirect_url(request: Request, object_id: str) -> str:
    return str(_detail_navigation_context(request, object_id)["detail_href"])


def _add_relationship_editors(context, session, write_context, read_model) -> None:
    editors = relationship_editors(session, write_context, read_model)
    context["path_editors"] = [e for e in editors if e.relation in PATH_RELATIONS]
    context["relationship_editors"] = [e for e in editors if e.relation not in PATH_RELATIONS]


def _inspection_response(
    request: Request, session: Session, read_model: Any, *, writable: bool, edit: str
) -> HTMLResponse:
    """Render one permission-filtered selection without rendering a second explorer."""
    i18n = translation_context(request)
    context = _detail_template_context(
        request, read_model,
        ui_schemas=_localized_ui_schema_payload(str(i18n["locale"]), i18n["t"]),
        error=None, notice=None, edit_section=edit if writable else "",
        can_write_enabled=writable, can_manage_access_enabled=False,
        can_manage_owner_grants=False, grant_access=None, grant_scope_preview=None,
        principal_results=(), principal_query="",
    )
    obj = read_model.catalog_object
    context.update(_detail_navigation_context(request, obj.id))
    context["editor_etag"] = context.get("object_etag")
    titles = {
        "overview": "detail.overview",
        "hardware": "detail.hardware" if context.get("supports_hardware") else "",
        "device": "panel.device" if context.get("can_edit_device") else "",
        "installed-software": (
            "software.title" if context.get("supports_installed_software") else ""
        ),
        "network": "panel.network" if context.get("can_edit_network") else "",
        "relationship-add": "lens.connections",
    }
    context["inspector_title"] = titles.get(edit, "") if writable else ""
    if not context["inspector_title"]:
        context["edit_section"] = ""
    if writable and edit == "relationship-add":
        writer = ui_write_context(request, read_access_from_request(request))
        _add_relationship_editors(context, session, writer, read_model)
        context["removal_actions"] = removal_actions(writer, read_model)
        context["display_names"] = {
            peer.id: peer.label for peer in read_model.object_map.values()
        }
    return templates.TemplateResponse(
        request, "_inspection.html", context=context,
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/objects/{object_id}", response_class=HTMLResponse)
def object_detail(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    edit: str = "",
):
    read_model = query_catalog_detail(
        session,
        object_id,
        read_access_from_request(request),
    )
    if read_model is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    write_enabled = (
        read_model.catalog_object.visibility == "detail"
        and Permission.WRITE in read_model.catalog_object.capabilities
    )
    if request.query_params.get("inspector") == "1":
        return _inspection_response(
            request, session, read_model, writable=write_enabled, edit=edit
        )
    manage_access_enabled = (
        read_model.catalog_object.visibility == "detail"
        and Permission.MANAGE_ACCESS in read_model.catalog_object.capabilities
    )
    edit_allowed = {
        "permissions": manage_access_enabled,
        "reference-content": (
            read_model.catalog_object.visibility == "detail"
            and read_model.catalog_object.kind == "credential_reference"
            and Permission.WRITE_REFERENCE_CONTENT in read_model.catalog_object.capabilities
        ),
    }.get(edit, write_enabled)
    analysis = None
    mode = request.query_params.get("analysis")
    obj = read_model.catalog_object
    if obj.visibility == "detail" and mode in ("impact", "prerequisites"):
        depth = 4 if request.query_params.get("depth") == "4" else 2
        analysis = load_analysis(session, read_access_from_request(request), obj, mode, depth)
    return _render_object_detail(
        request,
        session,
        object_id,
        read_model=read_model,
        analysis=analysis,
        error=None,
        edit_section=edit if edit_allowed else "",
        can_write_enabled=write_enabled,
    )


@router.post(
    "/objects/{object_id}/permissions/grants",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def create_object_grant_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    principal_id: Annotated[str, Form(max_length=36)],
    role: Annotated[str, Form(max_length=32)],
    scope: Annotated[str, Form(max_length=16)],
    if_match: Annotated[str, Form()],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.MANAGE_ACCESS,
        ),
    )
    try:
        resolved_role = Role(role)
        resolved_scope = GrantScope(scope)
    except ValueError:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=translation_context(request)["t"]("validation.grant"),
            status_code=422,
        )
    try:
        execute_ui_command(
            session,
            context,
            lambda: create_managed_grant(
                session,
                context,
                object_id=object_id,
                principal_id=principal_id,
                role=resolved_role,
                scope=resolved_scope,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&edit=permissions",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/permissions/grants/{grant_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_object_grant_from_ui(
    request: Request,
    object_id: str,
    grant_id: int,
    session: Annotated[Session, Depends(get_session)],
    role: Annotated[str, Form(max_length=32)],
    scope: Annotated[str, Form(max_length=16)],
    if_match: Annotated[str, Form()],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.MANAGE_ACCESS,
        ),
    )
    try:
        resolved_role = Role(role)
        resolved_scope = GrantScope(scope)
    except ValueError:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=translation_context(request)["t"]("validation.grant"),
            status_code=422,
        )
    try:
        execute_ui_command(
            session,
            context,
            lambda: update_managed_grant(
                session,
                context,
                object_id=object_id,
                grant_id=grant_id,
                role=resolved_role,
                scope=resolved_scope,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&edit=permissions",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/permissions/adopt",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def adopt_ownerless_object_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    principal_id: Annotated[str, Form(max_length=36)],
    if_match: Annotated[str, Form()],
):
    """Browser form for the audited ownerless-object adoption command.

    The shared command resolves the catalog-owner authority first, so no
    separate object pre-authorization is needed or wanted here.
    """
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    try:
        execute_ui_command(
            session,
            context,
            lambda: adopt_ownerless_object(
                session,
                context,
                object_id=object_id,
                principal_id=principal_id,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&edit=permissions",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/permissions/grants/{grant_id}/revoke",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def revoke_object_grant_from_ui(
    request: Request,
    object_id: str,
    grant_id: int,
    session: Annotated[Session, Depends(get_session)],
    if_match: Annotated[str, Form()],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.MANAGE_ACCESS,
        ),
    )
    try:
        execute_ui_command(
            session,
            context,
            lambda: revoke_managed_grant(
                session,
                context,
                object_id=object_id,
                grant_id=grant_id,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        return _grant_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&edit=permissions",
        status_code=303,
    )


def _create_error_response(
    request: Request,
    session: Session,
    form: dict[str, Any],
    error: str,
    status_code: int,
    *,
    root: bool,
) -> HTMLResponse:
    """Rebuild choices from current permissions, not submitted option lists."""
    form = redact_secret_values(form)
    navigation = _detail_navigation_context(request, form["id"])
    guided = request.query_params.get("add") == "1"
    if guided:
        # The command may have rejected a grant or catalog role that was still
        # present on entry. Refresh both the browse policy and request principal.
        session.expire_all()
        require_browser_read_access(request, session)
        # Either command can return to the same editor. Supply blank rows for
        # switching to a knowledge type, but keep the sanitized submitted values.
        form = {**_empty_form(), **form}
    network_mode = navigation["view"] == "topology" and navigation["topology_mode"] == "network"
    site_map = network_mode and request.query_params.get("network_view") == "sites"
    read_model = query_catalog_browse(
        session,
        read_access_from_request(request),
        query=navigation["q"],
        kind=navigation["kind"] or None,
        include_references=navigation["view"] == "catalog",
        include_sites=site_map or (
            navigation["view"] == "catalog" and navigation["kind"] == "network"
        ),
        include_network_topology=network_mode and not site_map,
        network_category=navigation["network_category"] or None,
        include_inherited_services=navigation["include_inherited_services"],
    )
    return templates.TemplateResponse(
        request,
        "index.html",
        context=_index_template_context(
            request,
            read_model,
            q=navigation["q"],
            kind=navigation["kind"],
            view=navigation["view"],
            topology_mode=navigation["topology_mode"],
            network_category=navigation["network_category"],
            include_inherited_services=navigation["include_inherited_services"],
            form=form,
            error=error,
            show_create_form=not root,
            show_create_root_form=root,
            guided=guided,
            can_write_enabled=True,
            form_kind=form["kind"],
        ),
        status_code=status_code,
    )


@router.post(
    "/objects",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def save_object(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    object_id: Annotated[str, Form()],
    kind: Annotated[str, Form()],
    label: Annotated[str | None, Form()] = None,
    primary_name: Annotated[str | None, Form()] = None,
    labels: Annotated[str, Form()] = "",
    equipment_role: Annotated[str, Form()] = "",
    equipment_room: Annotated[str, Form()] = "",
    platform: Annotated[str, Form()] = "",
    environment: Annotated[str | None, Form()] = None,
    hostname: Annotated[str | None, Form()] = None,
    device_category: Annotated[str | None, Form()] = None,
    device_manufacturer: Annotated[str | None, Form()] = None,
    device_model: Annotated[str | None, Form()] = None,
    status: Annotated[str, Form()] = "active",
    summary: Annotated[str, Form()] = "",
    data_json: Annotated[str, Form()] = "{}",
    hosted_on_system_id: Annotated[str, Form()] = "",
    relation_target_ref: Annotated[str, Form()] = "",
    parent_instance_id: Annotated[str | None, Form()] = None,
    relation_type: Annotated[str, Form()] = "hosts",
    idempotency_key: Annotated[str, Form(max_length=128)] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    can_create_child = bool(access.policy.authorized_ids(Permission.CREATE_CHILD))
    form = {
        "id": object_id,
        "kind": kind,
        "label": label or "",
        "primary_name": primary_name or hostname or label or "",
        "labels": labels,
        "equipment_role": equipment_role,
        "equipment_room": equipment_room,
        "platform": platform,
        "environment": environment or DEFAULT_ENVIRONMENT,
        "hostname": hostname or "",
        "device_category": device_category or "",
        "device_manufacturer": device_manufacturer or "",
        "device_model": device_model or "",
        "status": status,
        "summary": summary,
        "data_json": data_json,
        "hosted_on_system_id": hosted_on_system_id,
        "relation_target_ref": relation_target_ref,
        "parent_instance_id": parent_instance_id,
        "relation_type": relation_type,
        "idempotency_key": idempotency_key,
    }
    try:
        if not can_create_child:
            execute_ui_command(
                session,
                context,
                lambda: _raise_command_denial(
                    object_id="<placement-parent>",
                    permission=Permission.CREATE_CHILD,
                ),
            )
        data = _parse_object_form_data(data_json)
        _reject_secret_shaped_form_data(data)
        ui_schema = get_ui_schema(kind)
        label_values = _split_label_values(labels)
        if label_values:
            data["labels"] = label_values
        else:
            data.pop("labels", None)
        if kind in {"host", "device"}:
            set_equipment_labels(data, {
                k: v for k, v in (("role", equipment_role), ("room", equipment_room)) if v
            })
        if ui_schema.supports_platform:
            if platform and platform not in PLATFORM_TYPES:
                raise ValueError("Unsupported platform")
            if platform:
                data["platform"] = platform
            else:
                data.pop("platform", None)
        else:
            data.pop("platform", None)
        if environment is not None:
            data[ENVIRONMENT_DATA_KEY] = environment
        primary_value = (primary_name or hostname or label or object_id).strip()
        _apply_primary_name(data, ui_schema, primary_value)
        if kind == DEVICE_OBJECT_KIND:
            _apply_device_fields(
                data,
                category=device_category or "",
                manufacturer=device_manufacturer,
                model=device_model,
            )
        hosted_on_system_id = hosted_on_system_id.strip()
        relation_target_ref = relation_target_ref.strip()
        if hosted_on_system_id and not relation_target_ref:
            relation_target_ref = f"system:{hosted_on_system_id}"
            relation_type = "hosts"
        payload = CatalogObjectIn(
            id=object_id,
            kind=kind,
            label=primary_value or object_id,
            status=status or "active",
            summary=summary or None,
            data=data,
        )
        if not relation_target_ref:
            raise ValueError("An authorized placement parent is required")
        if ":" not in relation_target_ref:
            raise ValueError("An authorized placement parent is required")
        parent_kind, parent_id = relation_target_ref.split(":", 1)
        execute_ui_command(
            session,
            context,
            lambda: authorize_object_command(
                session,
                context,
                object_id=parent_id,
                permission=Permission.CREATE_CHILD,
            ),
        )
        parent = session.get(CatalogObject, parent_id)
        if parent is None or parent.kind != parent_kind:
            raise ValueError("Parent reference does not match the authorized object")
        # For older guided submissions with only a typed reference, bind the
        # preflight row through commit. Keep direct forms' idempotency unchanged.
        if parent_instance_id is None and request.query_params.get("add") == "1":
            parent_instance_id = parent.instance_id
            form["parent_instance_id"] = parent_instance_id
        command_result = None
        if kind == DEVICE_OBJECT_KIND:
            if relation_type != ATTACHMENT_RELATION_TYPE:
                raise ValueError("Device creation requires an attachment parent")
            command_result = execute_ui_command(
                session,
                context,
                lambda: create_attached_device(
                    session,
                    context,
                    parent_id=parent_id,
                    expected_parent_instance_id=parent_instance_id,
                    payload=payload,
                    metadata={},
                    idempotency_key=idempotency_key,
                    idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
                ),
            )
        else:
            if relation_type != "hosts":
                raise ValueError("Child creation requires the hosts placement relation")
            command_result = execute_ui_command(
                session,
                context,
                lambda: create_child_object(
                    session,
                    context,
                    parent_id=parent_id,
                    expected_parent_instance_id=parent_instance_id,
                    payload=payload,
                    idempotency_key=idempotency_key,
                    idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
                ),
            )
    except (HTTPException, json.JSONDecodeError, ValidationError, ValueError) as exc:
        if not can_create_child and request.query_params.get("add") != "1":
            # Preserve the direct endpoint's early denial response.
            raise
        form["data_json"] = SAFE_DATA_JSON_FALLBACK
        return _create_error_response(
            request,
            session,
            form,
            form_error(request, exc),
            exc.status_code if isinstance(exc, HTTPException) else 422,
            root=False,
        )
    notice = "device-created-replayed" if command_result.replayed else "device-created"
    return RedirectResponse(
        url=(
            f"{_detail_redirect_url(request, payload.id)}&notice={notice}"
            if kind == DEVICE_OBJECT_KIND
            else _detail_redirect_url(request, payload.id)
        ),
        status_code=303,
    )


def _create_source_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Ignore only blank browser rows, including the preset original-source type."""
    return [
        row
        for row in rows
        if row["source_type"].strip() not in ("", "original")
        or any(value.strip() for key, value in row.items() if key != "source_type")
    ]


@router.post(
    "/roots",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def save_root(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    project_form: Annotated[ProjectForm, Depends()],
    runbook_form: Annotated[RunbookForm, Depends()],
    object_id: Annotated[str, Form()],
    kind: Annotated[str, Form()],
    label: Annotated[str | None, Form()] = None,
    primary_name: Annotated[str | None, Form()] = None,
    labels: Annotated[str, Form()] = "",
    equipment_role: Annotated[str, Form()] = "",
    equipment_room: Annotated[str, Form()] = "",
    platform: Annotated[str, Form()] = "",
    environment: Annotated[str | None, Form()] = None,
    hostname: Annotated[str | None, Form()] = None,
    new_network_category: Annotated[str, Form()] = "",
    device_category: Annotated[str | None, Form()] = None,
    device_manufacturer: Annotated[str | None, Form()] = None,
    device_model: Annotated[str | None, Form()] = None,
    status: Annotated[str, Form()] = "active",
    summary: Annotated[str, Form()] = "",
    idempotency_key: Annotated[str, Form(max_length=128)] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    can_create_root = access.principal.may_create_root_kind(kind)
    form: dict[str, Any] = {
        "id": object_id,
        "kind": kind,
        "label": label or "",
        "primary_name": primary_name or hostname or label or "",
        "labels": labels,
        "equipment_role": equipment_role,
        "equipment_room": equipment_room,
        "platform": platform,
        "environment": environment or DEFAULT_ENVIRONMENT,
        "hostname": hostname or "",
        "new_network_category": new_network_category,
        "device_category": device_category or "",
        "device_manufacturer": device_manufacturer or "",
        "device_model": device_model or "",
        "status": status,
        "summary": summary,
        "idempotency_key": idempotency_key,
        **safe_runbook_form_values(runbook_form),
        "runbook_rows": {
            table: safe_runbook_form_rows(runbook_form, table) or blank_runbook_rows(table)
            for table in RUNBOOK_TABLES
        },
    }
    try:
        # Keep denial inside draft recovery, before parsing any mutation data.
        # The command still rechecks the current authority before creation.
        if not can_create_root:
            execute_ui_command(
                session,
                context,
                lambda: _raise_command_denial(
                    object_id="<catalog-root>",
                    permission=Permission.CREATE_CHILD,
                ),
            )
        data: dict[str, Any] = {}
        if kind == PROJECT_KIND:
            apply_project_form_data(data, project_form)
            _reject_secret_shaped_form_data(data)
        if kind == RUNBOOK_KIND:
            # Keep the original sanitized rows for a retry, even if the user
            # removed every source. Only populated rows belong in the payload.
            form["runbook_rows"]["sources"] = safe_runbook_form_rows(runbook_form, "sources")
            runbook_form.tables["sources"] = _create_source_rows(runbook_form.tables["sources"])
            apply_runbook_form_data(data, runbook_form)
            _reject_secret_shaped_form_data(data)
        ui_schema = get_ui_schema(kind)
        label_values = _split_label_values(labels)
        if label_values:
            data["labels"] = label_values
        if kind in {"host", "device"}:
            set_equipment_labels(data, {
                k: v for k, v in (("role", equipment_role), ("room", equipment_room)) if v
            })
        if ui_schema.supports_platform:
            if platform and platform not in PLATFORM_TYPES:
                raise ValueError("Unsupported platform")
            if platform:
                data["platform"] = platform
        if environment is not None:
            data[ENVIRONMENT_DATA_KEY] = environment
        primary_value = (primary_name or hostname or label or object_id).strip()
        _apply_primary_name(data, ui_schema, primary_value)
        if kind == "network" and new_network_category:
            role = _SEGMENT_PROFILES.get(new_network_category)
            data["network"] = (
                {"category": "segment", "topology_v1": {"role": role}}
                if role else {"category": new_network_category}
            )
        if kind == DEVICE_OBJECT_KIND:
            _apply_device_fields(
                data,
                category=device_category or "",
                manufacturer=device_manufacturer,
                model=device_model,
            )
        payload = CatalogObjectIn(
            id=object_id,
            kind=kind,
            label=primary_value or object_id,
            status=status or "active",
            summary=summary or None,
            data=data,
        )
        command_result = execute_ui_command(
            session,
            context,
            lambda: create_catalog_root(
                session,
                context,
                payload=payload,
                idempotency_key=idempotency_key,
                idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
            ),
        )
    except (HTTPException, ValidationError, ValueError) as exc:
        if not can_create_root and request.query_params.get("add") != "1":
            # Preserve the direct endpoint's early denial response.
            raise
        if kind == PROJECT_KIND:
            form.update(safe_project_form_values(project_form))
        return _create_error_response(
            request,
            session,
            form,
            form_error(request, exc)
            if isinstance(exc, HTTPException)
            else _project_form_error(request, exc)
            if kind == PROJECT_KIND
            else _runbook_form_error(request, exc)
            if kind == RUNBOOK_KIND
            else form_error(request, exc),
            exc.status_code if isinstance(exc, HTTPException) else 422,
            root=True,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, command_result.catalog_object.id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/relationships",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def save_relationship(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    direction: Annotated[str, Form()],
    relation_type: Annotated[str, Form()],
    target_ref: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
    source_interface: Annotated[str, Form(max_length=128)] = "",
    target_interface_or_port: Annotated[str, Form(max_length=128)] = "",
    link_kind: Annotated[str, Form(max_length=32)] = "",
    mode: Annotated[str, Form(max_length=32)] = "",
    primary: Annotated[str | None, Form()] = None,
    note: Annotated[str, Form(max_length=512)] = "",
    entries_json: Annotated[str, Form()] = "",
    profile_link: Annotated[str, Form()] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    catalog_object = get_object(session, object_id)
    if catalog_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    try:
        if relation_type not in RELATION_TYPES:
            raise ValueError("Unsupported relation type")
        if direction not in {"inbound", "outbound"}:
            raise ValueError("Unsupported relationship direction")
        object_ref = f"{catalog_object.kind}:{catalog_object.id}"
        if direction == "inbound":
            from_ref, to_ref = target_ref, object_ref
        else:
            from_ref, to_ref = object_ref, target_ref
        if relation_type in PATH_RELATIONS:
            if direction != "outbound":
                raise ValueError("Unsupported relationship direction")
            if not access.policy.can(Permission.READ, object_id_from_ref(target_ref)):
                raise HTTPException(404, "Resource not found")
        if profile_link:
            # A target's profile may have changed without advancing the source
            # ETag. Do not silently downgrade an assignment to a generic link.
            peer_id = object_id_from_ref(target_ref)
            if not access.policy.can(Permission.READ, peer_id):
                raise HTTPException(404, "Resource not found")
            peer = get_object(session, peer_id)
            if (
                not peer or direction != "outbound" or catalog_object.kind != "network"
                or peer.kind != "network" or target_ref != f"network:{peer.id}"
                or association(catalog_object.data, relation_type, peer.data) != profile_link
            ):
                raise ValueError("Invalid network assignment")
        metadata = _relationship_metadata_from_form(
            relation_type,
            entries_json=entries_json,
            source_interface=source_interface,
            target_interface_or_port=target_interface_or_port,
            link_kind=link_kind,
            mode=mode,
            primary=primary,
            note=note,
        )
        result = execute_ui_command(
            session,
            context,
            lambda: create_object_relationship(
                session,
                context,
                object_id=object_id,
                from_ref=from_ref,
                relation_type=relation_type,
                to_ref=to_ref,
                metadata=metadata,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    catalog_object.revision,
                ),
            ),
        )
    except (
        HTTPException,
        PlacementError,
        RelationshipIntegrityError,
        ValueError,
    ) as exc:
        error = form_error(request, exc)
        draft = _path_entries_draft(entries_json)
        return _render_object_detail(
            request,
            session,
            object_id,
            error=error,
            edit_section="relationship-add",
            can_write_enabled=True,
            relationship_form={
                "relation_type": relation_type,
                "entries_json": draft,
                "path_errors": path_field_errors(relation_type, draft),
                "profile_link": profile_link,
                "if_match": _draft_etag(if_match),
                "target_ref": target_ref,
                "source_interface": source_interface,
                "target_interface_or_port": target_interface_or_port,
                "link_kind": link_kind,
                "mode": mode,
                "primary": primary is not None,
                "note": note,
            },
            status_code=(
                exc.status_code
                if isinstance(exc, HTTPException)
                and (
                    relation_type == ATTACHMENT_RELATION_TYPE or exc.status_code in {403, 404, 412}
                )
                else 422
            ),
        )
    notice_code = "relationship-noop"
    if result.changed:
        notice_code = (
            "relationship-attached"
            if relation_type == ATTACHMENT_RELATION_TYPE
            else "relationship-saved"
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&notice={notice_code}",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/relationships/move/preview",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def preview_recorded_placement(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    parent_ref: Annotated[str, Form(max_length=192)],
    if_match: Annotated[str, Form()] = "",
):
    context = ui_write_context(request, read_access_from_request(request))
    preview = execute_ui_command(
        session, context,
        lambda: preview_placement_move(
            session, context, object_id=object_id, parent_ref=parent_ref,
            expected_revision=if_match or None,
        ),
        read_only=True,
    )
    return templates.TemplateResponse(
        request, "placement_preview.html",
        context={
            **translation_context(request), **_detail_navigation_context(request, object_id),
            "object_id": object_id, "preview": preview,
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
        },
        headers={"ETag": preview.etag, "Cache-Control": "no-store"},
    )


@router.post(
    "/objects/{object_id}/relationships/move",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def change_recorded_placement(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    parent_ref: Annotated[str, Form(max_length=192)],
    preview_digest: Annotated[str, Form(max_length=128)],
    if_match: Annotated[str, Form()] = "",
):
    context = ui_write_context(request, read_access_from_request(request))
    destination = execute_ui_command(
        session, context,
        lambda: move_placement(
            session, context, object_id=object_id, parent_ref=parent_ref,
            expected_revision=if_match or None, expected_digest=preview_digest,
        ),
    )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, destination)}&notice=placement-moved",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/relationships/remove-path",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def remove_path_relationship(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    from_ref: Annotated[str, Form()],
    relation_type: Annotated[str, Form()],
    to_ref: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
):
    return _remove_outgoing_relationship(
        request, object_id, session, from_ref, relation_type, to_ref, if_match, path_only=True,
    )


@router.post(
    "/objects/{object_id}/relationships/remove",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def remove_relationship(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    from_ref: Annotated[str, Form()],
    relation_type: Annotated[str, Form()],
    to_ref: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
):
    return _remove_outgoing_relationship(
        request, object_id, session, from_ref, relation_type, to_ref, if_match, path_only=False,
    )


def _remove_outgoing_relationship(
    request: Request,
    object_id: str,
    session: Session,
    from_ref: str,
    relation_type: str,
    to_ref: str,
    if_match: str,
    *,
    path_only: bool,
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session, context, object_id=object_id, permission=Permission.WRITE
        ),
    )
    source = get_object(session, object_id)
    if source is None:
        raise HTTPException(404, "Resource not found")
    allowed = PATH_RELATIONS if path_only else REMOVABLE_RELATIONS
    if relation_type not in allowed or from_ref != f"{source.kind}:{source.id}":
        raise HTTPException(422, "Unsupported outgoing relationship")
    if not access.policy.can(Permission.READ, object_id_from_ref(to_ref)):
        raise HTTPException(404, "Resource not found")
    try:
        execute_ui_command(
            session,
            context,
            lambda: delete_object_relationship(
                session,
                context,
                object_id=object_id,
                from_ref=from_ref,
                relation_type=relation_type,
                to_ref=to_ref,
                expected_revision=if_match or None,
            ),
        )
    except (HTTPException, LastOwnerError) as exc:
        # A runbook cannot lose its last owner. The command transaction has
        # already rolled back the attempted change.
        conflict = exc if isinstance(exc, HTTPException) else HTTPException(409)
        return _render_object_detail(
            request,
            session,
            object_id,
            error=form_error(request, conflict),
            edit_section="relationships",
            can_write_enabled=True,
            status_code=conflict.status_code,
        )
    notice = "path-removed" if path_only else "relationship-removed"
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&notice={notice}",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/relationships/detach",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def detach_relationship(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    from_ref: Annotated[str, Form()],
    to_ref: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    try:
        execute_ui_command(
            session,
            context,
            lambda: delete_object_relationship(
                session,
                context,
                object_id=object_id,
                from_ref=from_ref,
                relation_type=ATTACHMENT_RELATION_TYPE,
                to_ref=to_ref,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        return _render_object_detail(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="relationships",
            can_write_enabled=True,
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&notice=relationship-detached",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/comments",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_comment(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    comment: Annotated[str, Form(max_length=4000)] = "",
    idempotency_key: Annotated[str, Form(max_length=128)] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    try:
        execute_ui_command(
            session,
            context,
            lambda: add_object_comment(
                session,
                context,
                object_id=object_id,
                body=comment,
                idempotency_key=idempotency_key,
                idempotency_ttl_seconds=(request.app.state.settings.idempotency_ttl_seconds),
            ),
        )
    except HTTPException as exc:
        return _render_object_detail(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="comments",
            can_write_enabled=True,
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.get(
    "/objects/{object_id}/comments",
    response_class=HTMLResponse,
)
def object_comments_page(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    cursor: str | None = None,
) -> HTMLResponse:
    if cursor is not None and len(cursor) > 2048:
        raise HTTPException(status_code=400, detail="Invalid cursor")
    access = read_access_from_request(request)
    try:
        page = query_comment_page(
            session,
            access,
            object_id=object_id,
            limit=20,
            cursor=cursor,
            include_total=False,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid cursor") from exc
    if page is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    catalog_object = session.get(CatalogObject, object_id)
    if catalog_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    base_query = [
        (key, value) for key, value in request.query_params.multi_items() if key != "cursor"
    ]
    next_url = None
    if page.next_cursor is not None:
        next_query = urlencode([*base_query, ("cursor", page.next_cursor)])
        next_url = f"/objects/{object_id}/comments?{next_query}"
    detail_query = urlencode(base_query)
    detail_url = f"/objects/{object_id}"
    if detail_query:
        detail_url = f"{detail_url}?{detail_query}"
    return templates.TemplateResponse(
        request,
        "object_comments.html",
        context={
            "title": f"{catalog_object.label} · Comments · Blockwart",
            "object": catalog_object,
            "comments": _comment_display_rows(page),
            "next_url": next_url,
            "detail_url": detail_url,
            **translation_context(request),
        },
    )


def _comment_display_rows(page) -> list[dict[str, Any]]:
    if page is None:
        return []
    return [
        {
            **comment.model_dump(),
            "rendered_html": render_comment_source(comment.body, comment.format),
        }
        for comment in page.items
    ]


@router.post(
    "/objects/{object_id}/reference-content",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_reference_content(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    reference_json: Annotated[str, Form()] = "",
    if_match: Annotated[str, Form()] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE_REFERENCE_CONTENT,
        ),
    )
    existing_object = get_object(session, object_id)
    if existing_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing_object.kind != "credential_reference":
        raise HTTPException(status_code=422, detail="Object is not a credential reference")
    try:
        # An empty write-only form must never be interpreted as clearing content.
        # Explicit {} is a deliberate replacement with an empty object.
        reference = json.loads(reference_json)
        if not isinstance(reference, dict):
            raise ValueError("Reference content must be a JSON object")
        data = _editable_data_copy(existing_object.data)
        data["reference"] = reference
        payload = CatalogObjectIn(
            id=existing_object.id,
            kind=existing_object.kind,
            label=existing_object.label,
            status=existing_object.status,
            summary=existing_object.summary,
            data=data,
            provenance=CatalogProvenance.model_validate(
                existing_object.provenance.model_dump(exclude={"is_stale"})
            ),
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing_object.revision,
                ),
            ),
        )
    except (HTTPException, ValueError) as exc:
        # Validation may inspect existing protected values. Do not echo it or
        # the submitted document into an error response, even for write-only users.
        return _render_object_detail(
            request,
            session,
            object_id,
            error=translation_context(request)["t"]("reference_content.invalid"),
            edit_section="reference-content",
            can_write_enabled=False,
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(url=_detail_redirect_url(request, object_id), status_code=303)


@router.post(
    "/objects/{object_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_object(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    device_form: Annotated[DeviceForm, Depends()],
    project_form: Annotated[ProjectForm, Depends()],
    submitted_controls: Annotated[frozenset[str], Depends(submitted_project_controls)],
    runbook_form: Annotated[RunbookForm, Depends()],
    label: Annotated[str | None, Form()] = None,
    primary_name: Annotated[str | None, Form()] = None,
    kind: Annotated[str | None, Form()] = None,
    status: Annotated[str | None, Form()] = None,
    lifecycle: Annotated[str | None, Form()] = None,
    health: Annotated[str | None, Form()] = None,
    network_role: Annotated[str | None, Form()] = None,
    equipment_role: Annotated[str | None, Form()] = None,
    equipment_room: Annotated[str | None, Form()] = None,
    platform: Annotated[str | None, Form()] = None,
    environment: Annotated[str | None, Form()] = None,
    summary: Annotated[str | None, Form()] = None,
    hostname: Annotated[str | None, Form()] = None,
    container_id: Annotated[str | None, Form()] = None,
    container_label: Annotated[str | None, Form()] = None,
    hardware_model: Annotated[str | None, Form()] = None,
    hardware_cpu_vendor: Annotated[str | None, Form()] = None,
    hardware_cpu_name: Annotated[str | None, Form()] = None,
    hardware_cpu_cores: Annotated[str | None, Form()] = None,
    hardware_memory: Annotated[str | None, Form()] = None,
    hardware_gpu: Annotated[str | None, Form()] = None,
    hardware_storage: Annotated[str | None, Form()] = None,
    service_sources: Annotated[str | None, Form()] = None,
    service_running_version: Annotated[str | None, Form()] = None,
    data_json: Annotated[str | None, Form()] = None,
    if_links_match: Annotated[str | None, Form()] = None,
    if_match: Annotated[str, Form()] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    submitted_runbook = runbook_form.values.get("runbook_status") is not None
    submitted_project = project_form.values.get("category") is not None
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    hardware_values = {
        "hardware_model": hardware_model,
        "hardware_cpu_vendor": hardware_cpu_vendor,
        "hardware_cpu_name": hardware_cpu_name,
        "hardware_cpu_cores": hardware_cpu_cores,
        "hardware_memory": hardware_memory,
        "hardware_gpu": hardware_gpu,
        "hardware_storage": hardware_storage,
    }
    submitted_equipment = {
        key: value or "" for key, value in (("role", equipment_role), ("room", equipment_room))
        if f"equipment_{key}" in submitted_controls
    }
    submitted_hardware = hardware_values.keys() & submitted_controls
    # FastAPI converts submitted empty strings to None, just like missing controls.
    submitted_service_information = {
        "service_sources", "service_running_version"
    } & submitted_controls
    try:
        existing_object = get_object(session, object_id)
        if existing_object is None:
            raise HTTPException(status_code=404, detail="Catalog object not found")
        target_kind = kind or existing_object.kind
        data = _editable_data_copy(
            visible_knowledge_data(existing_object.kind, existing_object.data, access.policy)
            if data_json is None
            else _parse_object_form_data(data_json)
        )
        if data_json is None:
            _require_editable_links(existing_object.kind, data)
        if existing_object.kind in {"host", "device"} and target_kind in {"host", "device"}:
            set_equipment_labels(data, submitted_equipment)
        if "network_role" in submitted_controls:
            network = data.get("network")
            if network_role:
                if (
                    existing_object.kind != "network" or target_kind != "network"
                    or not isinstance(network, dict) or network.get("category") != "segment"
                    or network_role not in NETWORK_ROLES
                ):
                    raise ValueError("Invalid network profile")
                network["topology_v1"] = {"role": network_role}
            elif stored_network_role(data):
                network.pop("topology_v1", None)
        if existing_object.kind == "credential_reference" and data_json is None:
            # Metadata forms that do not carry a JSON document must not echo
            # unreadable protected content into the shared command gate.
            data.pop("reference", None)
        ui_schema = (
            REFERENCE_UI_SCHEMA
            if target_kind == "credential_reference"
            else get_ui_schema(target_kind)
        )
        if (
            (lifecycle is not None or health is not None)
            and data_json is None
            and target_kind == existing_object.kind
        ):
            # A state edit reposts the displayed hostname (or fallback label)
            # and textarea line breaks as CRLF. Neither is an intentional edit.
            if primary_name == primary_name_value(existing_object):
                primary_name = None
            if summary is not None and summary.replace("\r\n", "\n") == existing_object.summary:
                summary = existing_object.summary
        primary_value = None
        if primary_name is not None or hostname is not None or label is not None:
            primary_value = (primary_name or hostname or label or "").strip()
            _apply_primary_name(data, ui_schema, primary_value)
        # Do not materialize an implicit default on an unrelated overview edit.
        if environment is not None and (
            environment != DEFAULT_ENVIRONMENT or ENVIRONMENT_DATA_KEY in data
        ):
            data[ENVIRONMENT_DATA_KEY] = environment
        if "platform" in submitted_controls:
            cleaned_platform = (platform or "").strip()
            if ui_schema.supports_platform:
                if cleaned_platform and cleaned_platform not in PLATFORM_TYPES:
                    raise ValueError("Unsupported platform")
                if cleaned_platform:
                    data["platform"] = cleaned_platform
                else:
                    data.pop("platform", None)
            else:
                data.pop("platform", None)
        if container_id is not None or container_label is not None:
            container = dict(
                data.get("container") if isinstance(data.get("container"), Mapping) else {}
            )
            if container_id is not None:
                container["id"] = container_id.strip()
            if container_label is not None:
                container["label"] = container_label.strip()
            if container:
                data["container"] = container
        if target_kind in HARDWARE_OBJECT_KINDS and submitted_hardware:
            allowed = {field["key"] for field in schema_field_payload(ui_schema)}
            _apply_hardware_fields(
                data,
                **{
                    key.removeprefix("hardware_"): hardware_values[key] or ""
                    for key in submitted_hardware & allowed
                },
            )
        if target_kind == DEVICE_OBJECT_KIND and device_form.submitted:
            device_form.apply(data, ui_schema)
        if target_kind in SERVICE_INFORMATION_OBJECT_KINDS and submitted_service_information:
            allowed_service_information_fields = {
                str(field["key"])
                for field in schema_field_payload(ui_schema)
                if field["key"] in submitted_service_information
            }
            _apply_service_information_fields(
                data,
                sources=(
                    (service_sources or "")
                    if "service_sources" in allowed_service_information_fields
                    else None
                ),
                running_version=(
                    (service_running_version or "")
                    if "service_running_version" in allowed_service_information_fields
                    else None
                ),
            )
        if data_json is None and target_kind == existing_object.kind:
            knowledge_form = {
                PROJECT_KIND: project_form,
                RUNBOOK_KIND: runbook_form,
            }.get(target_kind)
            if knowledge_form is not None:
                retain_omitted_references(
                    target_kind, data, knowledge_form.values, submitted_controls,
                )
        if target_kind == PROJECT_KIND and submitted_project:
            if "agent_instructions" in submitted_controls:
                project_form.values["agent_instructions"] = (
                    project_form.values["agent_instructions"] or ""
                )
            apply_project_form_data(
                data,
                project_form,
                submitted_controls=submitted_controls,
                preserve_legacy_sources=project_has_legacy_rows(data, "sources"),
            )
        if target_kind == RUNBOOK_KIND and submitted_runbook:
            apply_runbook_form_data(
                data,
                runbook_form,
                preserve_legacy_sources=runbook_has_legacy_rows(data, "sources"),
            )
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=object_id,
            kind=target_kind,
            label=primary_value or label or existing_object.label,
            status=status or existing_object.status or "active",
            lifecycle=lifecycle,
            health=health,
            summary=(
                (summary or None) if "summary" in submitted_controls else existing_object.summary
            ),
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                if_links_match=if_links_match,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing_object.revision,
                ),
            ),
        )
    except (HTTPException, json.JSONDecodeError, ValidationError, ValueError) as exc:
        read_model = query_catalog_detail(
            session,
            object_id,
            read_access_from_request(request),
        )
        if read_model is None:
            raise HTTPException(status_code=404, detail="Catalog object not found") from exc
        # Shared controls (review_after, related_projects, ...) populate both
        # knowledge forms. Only reopen the stored object's own editor.
        stored_kind = read_model.catalog_object.kind
        project_edit = stored_kind == PROJECT_KIND and submitted_project
        runbook_edit = stored_kind == RUNBOOK_KIND and submitted_runbook
        return _render_object_detail(
            request,
            session,
            object_id,
            read_model=read_model,
            error=(
                form_error(request, exc)
                if isinstance(exc, HTTPException)
                else _project_form_error(request, exc)
                if project_edit
                else _runbook_form_error(request, exc)
                if runbook_edit
                else translation_context(request)["t"]("reference_content.metadata_invalid")
                if read_model.catalog_object.kind == "credential_reference"
                else form_error(request, exc)
            ),
            edit_section=(
                "project"
                if project_edit
                else "runbook"
                if runbook_edit
                else "device"
                if device_form.submitted
                else "service-information"
                if submitted_service_information
                else "hardware"
                if submitted_hardware
                else "overview"
            ),
            can_write_enabled=True,
            editor_if_match=if_match,
            editor_if_links_match=if_links_match,
            form_rows=(
                {
                    "project_form": [
                        safe_project_form_values(
                            project_form, submitted_controls=submitted_controls
                        )
                    ],
                    **{
                        f"project_{table}": safe_project_form_rows(project_form, table)
                        for table in PROJECT_TABLES
                    },
                }
                if project_edit
                else {
                    "runbook_form": [safe_runbook_form_values(runbook_form)],
                    **{
                        f"runbook_{table}": safe_runbook_form_rows(runbook_form, table)
                        for table in RUNBOOK_TABLES
                    },
                }
                if runbook_edit
                else device_form.draft_rows()
                if device_form.submitted
                else {"equipment": [redact_secret_values(submitted_equipment, replacement="")]}
                if submitted_equipment and stored_kind in {"host", "device"}
                else None
            ),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, payload.id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/installed-software",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_installed_software(
    request: Request,
    form: ParsedForm,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    existing_object = get_object(session, object_id)
    if existing_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing_object.kind not in INSTALLED_SOFTWARE_KINDS:
        raise HTTPException(
            status_code=422,
            detail="Installed software is supported only for hosts and systems",
        )
    if_match = str(form.get("if_match") or "")
    submitted_rows = _submitted_form_rows(
        form,
        {
            "name": "software_name",
            "version": "software_version",
            "url": "software_url",
        },
    )
    try:
        entries: list[dict[str, str]] = []
        for row in submitted_rows:
            name = str(row.get("name") or "")
            version = str(row.get("version") or "")
            url = str(row.get("url") or "")
            if not name and not version and not url:
                continue
            entry: dict[str, str] = {}
            if name:
                entry["name"] = name
            if version:
                entry["version"] = version
            if url:
                entry["url"] = url
            entries.append(entry)
        data = _editable_data_copy(existing_object.data)
        if entries:
            data["installed_software"] = entries
        else:
            data.pop("installed_software", None)
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing_object.id,
            kind=existing_object.kind,
            label=existing_object.label,
            status=existing_object.status,
            lifecycle=existing_object.lifecycle,
            health=existing_object.health,
            summary=existing_object.summary,
            data=data,
        )
    except (ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="installed-software",
            editor_if_match=if_match,
            form_rows={
                "installed_software": redact_secret_values(submitted_rows, replacement="")
            },
        )
    execute_ui_command(
        session,
        context,
        lambda: update_catalog_object(
            session,
            context,
            object_id=object_id,
            payload=payload,
            expected_revision=_ui_expected_revision(
                request,
                if_match,
                existing_object.revision,
            ),
        ),
    )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/verify-documentation",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def verify_documentation_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    if_match: Annotated[str, Form()] = "",
):
    context = ui_write_context(request, read_access_from_request(request))
    try:
        execute_ui_command(
            session,
            context,
            lambda: verify_documentation(
                session, context, object_id=object_id, expected_revision=if_match or None,
            ),
        )
    except HTTPException as exc:
        if exc.status_code not in {409, 412, 428}:
            raise
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="documentation",
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}#documentation",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/monitoring",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_service_monitoring_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    monitoring_enabled: Annotated[bool, Form()] = False,
    monitoring_provider: Annotated[str, Form(max_length=32)] = "builtin_http",
    monitoring_interval_overridden: Annotated[bool, Form()] = False,
    monitoring_interval_seconds: Annotated[str, Form(max_length=5)] = "",
    monitoring_gatus_submitted: Annotated[bool, Form()] = False,
    monitoring_gatus_source: Annotated[str, Form(max_length=64)] = "",
    monitoring_gatus_group: Annotated[str, Form(max_length=256)] = "",
    monitoring_gatus_endpoint: Annotated[str, Form(max_length=256)] = "",
    if_match: Annotated[str, Form()] = "",
):
    """Write monitoring through the ordinary service CAS/audit boundary."""

    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    existing_object = get_object(session, object_id)
    if existing_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing_object.kind != "service":
        raise HTTPException(
            status_code=422,
            detail="Monitoring is supported only for service objects",
        )
    try:
        document: dict[str, object] = {
            "enabled": monitoring_enabled,
            "provider": monitoring_provider,
        }
        if monitoring_interval_overridden:
            document["interval_seconds"] = int(monitoring_interval_seconds)
        data = _editable_data_copy(existing_object.data)
        gatus = _submitted_gatus_document(
            data.get("monitoring"),
            submitted=monitoring_gatus_submitted,
            source=monitoring_gatus_source,
            group=monitoring_gatus_group,
            endpoint=monitoring_gatus_endpoint,
        )
        if gatus is not None:
            document["gatus"] = gatus
        data["monitoring"] = document
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing_object.id,
            kind=existing_object.kind,
            label=existing_object.label,
            status=existing_object.status,
            lifecycle=existing_object.lifecycle,
            health=existing_object.health,
            summary=existing_object.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing_object.revision,
                ),
            ),
        )
    except (HTTPException, ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="monitoring",
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/release-monitoring",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_service_release_monitoring_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    release_monitoring_enabled: Annotated[bool, Form()] = False,
    release_monitoring_provider: Annotated[str, Form(max_length=32)] = "github_releases",
    release_monitoring_interval_overridden: Annotated[bool, Form()] = False,
    release_monitoring_interval_seconds: Annotated[str, Form(max_length=6)] = "",
    release_monitoring_owner: Annotated[str, Form(max_length=39)] = "",
    release_monitoring_repo: Annotated[str, Form(max_length=100)] = "",
    if_match: Annotated[str, Form()] = "",
):
    """Write the opt-in document through ordinary ETag/CAS and object audit."""

    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    existing = get_object(session, object_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing.kind != "service":
        raise HTTPException(
            status_code=422,
            detail="Release monitoring is supported only for service objects",
        )
    try:
        document: dict[str, object] = {
            "enabled": release_monitoring_enabled,
            "provider": release_monitoring_provider,
        }
        if release_monitoring_owner or release_monitoring_repo:
            document["github"] = {
                "owner": release_monitoring_owner,
                "repo": release_monitoring_repo,
            }
        if release_monitoring_interval_overridden:
            document["interval_seconds"] = int(release_monitoring_interval_seconds)
        data = _editable_data_copy(existing.data)
        data["release_monitoring"] = document
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing.id,
            kind=existing.kind,
            label=existing.label,
            status=existing.status,
            lifecycle=existing.lifecycle,
            health=existing.health,
            summary=existing.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing.revision,
                ),
            ),
        )
    except (HTTPException, ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="release-monitoring",
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/release-check",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def check_service_release_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    """Authorize the network action, then use the shared leased check path."""

    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session, context,
        lambda: check_authorized_service_release(
            session, context, object_id=object_id,
            settings=release_monitoring_settings(request.app.state.settings),
        ),
    )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/components",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_service_component_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    component_id: Annotated[str, Form()],
    component_name: Annotated[str, Form()],
    component_role: Annotated[str, Form()],
    component_description: Annotated[str, Form()],
    previous_id: Annotated[str, Form()] = "",
    if_match: Annotated[str, Form()] = "",
):
    return _execute_service_component_ui_update(
        request,
        session,
        object_id,
        if_match=if_match,
        transform=lambda data: put_service_component(
            data,
            component_id=component_id,
            name=component_name,
            role=component_role,
            description=component_description,
            previous_id=previous_id or None,
        ),
    )


@router.post(
    "/objects/{object_id}/components/remove",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def remove_service_component_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    component_id: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
):
    return _execute_service_component_ui_update(
        request,
        session,
        object_id,
        if_match=if_match,
        transform=lambda data: remove_service_component(
            data,
            component_id=component_id,
        ),
    )


@router.post(
    "/objects/{object_id}/component-dependencies",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_service_component_dependency_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    component_id: Annotated[str, Form()],
    depends_on: Annotated[str, Form()],
    dependency_description: Annotated[str, Form()] = "",
    if_match: Annotated[str, Form()] = "",
):
    return _execute_service_component_ui_update(
        request,
        session,
        object_id,
        if_match=if_match,
        transform=lambda data: put_service_component_dependency(
            data,
            component_id=component_id,
            depends_on=depends_on,
            description=dependency_description or None,
        ),
    )


@router.post(
    "/objects/{object_id}/component-dependencies/remove",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def remove_service_component_dependency_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    component_id: Annotated[str, Form()],
    depends_on: Annotated[str, Form()],
    if_match: Annotated[str, Form()] = "",
):
    return _execute_service_component_ui_update(
        request,
        session,
        object_id,
        if_match=if_match,
        transform=lambda data: remove_service_component_dependency(
            data,
            component_id=component_id,
            depends_on=depends_on,
        ),
    )


def _execute_service_component_ui_update(
    request: Request,
    session: Session,
    object_id: str,
    *,
    if_match: str,
    transform: Any,
) -> HTMLResponse:
    """Apply one safe form mutation through the parent service write command."""

    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    existing_object = get_object(session, object_id)
    if existing_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing_object.kind != "service":
        raise HTTPException(
            status_code=422,
            detail="Components are supported only for service objects",
        )
    try:
        data = transform(_editable_data_copy(existing_object.data))
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing_object.id,
            kind=existing_object.kind,
            label=existing_object.label,
            status=existing_object.status,
            lifecycle=existing_object.lifecycle,
            health=existing_object.health,
            summary=existing_object.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    existing_object.revision,
                ),
            ),
        )
    except (HTTPException, ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="components",
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/publications",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_service_publication_from_ui(
    request: Request,
    form: ParsedForm,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session, context, object_id=object_id, permission=Permission.WRITE,
        ),
    )
    existing = get_object(session, object_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if existing.kind != "service":
        raise HTTPException(status_code=422, detail="Publications require a service")
    if_match = str(form.get("if_match") or "")
    draft = publication_draft(form)
    try:
        # Row indices and proposed endpoint IDs belong to this exact revision.
        # The command checks the same precondition again atomically on write.
        if not if_match:
            raise HTTPException(status_code=428, detail="If-Match is required")
        if if_match.strip() != revision_etag(existing.revision):
            raise HTTPException(status_code=412, detail="object revision changed")
        data = _editable_data_copy(existing.data)
        apply_publication(data, draft, translation_context(request)["t"])
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing.id,
            kind=existing.kind,
            label=existing.label,
            status=existing.status,
            lifecycle=existing.lifecycle,
            health=existing.health,
            summary=existing.summary,
            data=data,
        )
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session, context, object_id=object_id, payload=payload, expected_revision=if_match,
            ),
        )
    except (HTTPException, ValueError) as exc:
        if isinstance(exc, HTTPException) and exc.status_code in {403, 404}:
            raise
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc, fallback="publication.invalid"),
            edit_section="publications",
            editor_if_match=if_match,
            form_rows={"publications": [redact_secret_values(draft, replacement="")]},
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}#publications",
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/network",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_network(
    request: Request,
    form: ParsedForm,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    existing_object = get_object(session, object_id)
    if existing_object is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if_match = str(form.get("if_match") or "")
    submitted_rows = _network_form_rows(form)
    translator = translation_context(request)["t"]
    try:
        _bind_row_choices(
            form, submitted_rows["network_endpoints"], "endpoint_exposure", "exposure", translator
        )
        data = _editable_data_copy(existing_object.data)
        network = dict(data.get("network") if isinstance(data.get("network"), Mapping) else {})
        if (
            existing_object.kind in NETWORK_ADDRESS_EDIT_KINDS
            and submitted_rows["network_addresses"]
        ):
            addresses = _validated_address_rows(
                network.get("addresses"),
                submitted_rows["network_addresses"],
                translator,
            )
            if addresses:
                network["addresses"] = addresses
            else:
                network.pop("addresses", None)
            if network:
                data["network"] = network
            else:
                data.pop("network", None)
        if existing_object.kind in NETWORK_PORT_EDIT_KINDS:
            data["ports"] = _validated_port_rows(
                data.get("ports"),
                submitted_rows["network_ports"],
                translator,
            )
        if (
            existing_object.kind in NETWORK_ENDPOINT_EDIT_KINDS
            and submitted_rows["network_endpoints"]
        ):
            _apply_endpoint_rows(data, submitted_rows["network_endpoints"], translator)
            if (
                existing_object.kind == "service"
                and isinstance(data.get("interface"), dict)
                and bool(existing_object.data.get("endpoints")) != bool(data["endpoints"])
            ):
                # Only reclassify explicit interfaces crossing the first/last endpoint.
                previous = data.pop("interface")
                classified = normalize_interface_data(data, kind="service").data["interface"]
                data["interface"] = {**previous, **classified}
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=existing_object.id,
            kind=existing_object.kind,
            label=existing_object.label,
            status=existing_object.status,
            summary=existing_object.summary,
            data=data,
        )
    except (ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=form_error(request, exc),
            edit_section="network",
            editor_if_match=if_match,
            form_rows=redact_secret_values(submitted_rows, replacement=""),
        )
    execute_ui_command(
        session,
        context,
        lambda: update_catalog_object(
            session,
            context,
            object_id=object_id,
            payload=payload,
            expected_revision=_ui_expected_revision(
                request,
                if_match,
                existing_object.revision,
            ),
        ),
    )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/access",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_access(
    request: Request,
    form: ParsedForm,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    execute_ui_command(
        session,
        context,
        lambda: authorize_object_command(
            session,
            context,
            object_id=object_id,
            permission=Permission.WRITE,
        ),
    )
    read_model = query_catalog_detail(
        session,
        object_id,
        read_access_from_request(request),
    )
    if read_model is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    if_match = str(form.get("if_match") or "")
    target = get_object(session, object_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    # Every row index (including new rows) belongs to one saved list. Check
    # before validation; the update command still checks atomically on write.
    if not if_match:
        raise HTTPException(status_code=428, detail="If-Match is required")
    if (
        if_match.strip() != revision_etag(target.revision)
        or read_model.catalog_object.revision != target.revision
    ):
        raise HTTPException(status_code=412, detail="object revision changed")
    submitted_rows, original_endpoints = _access_form_rows(form, read_model)
    translator = translation_context(request)["t"]
    own_ref = f"{target.kind}:{target.id}"
    data = _editable_data_copy(target.data)
    methods = data.get("access_methods") or []
    saved_count = len(methods)
    next_index = saved_count
    requested = [str(value) for value in form.getlist("method_remove") if value != ""]
    removed: set[int] = set()
    seen_rows: set[int] = set()
    choices = access_reference_choices(read_model)
    try:
        _bind_row_choices(
            form, submitted_rows, "method_credential_reference", "add_reference", translator
        )
        for row_number, row in enumerate(submitted_rows, start=1):
            ref = str(row["source_ref"])
            if ref != own_ref:
                raise LocalizedFormError(
                    translator("validation.access_source_invalid", row=row_number)
                )
            try:
                index = int(str(row["index"]))
            except ValueError as exc:
                raise LocalizedFormError(
                    translator("validation.access_row_invalid", row=row_number)
                ) from exc
            if index < 0 or index in seen_rows or index > next_index:
                raise LocalizedFormError(
                    translator("validation.access_row_invalid", row=row_number)
                )
            seen_rows.add(index)
            saved = index < saved_count
            addition = row.get("add_reference", "")
            # Check even already-linked IDs: a guess must not confirm a concealed target.
            if addition and addition not in choices:
                raise LocalizedFormError(
                    translator("validation.access_reference_invalid", row=row_number)
                )
            if str(index) in requested:
                if not saved or addition:
                    raise LocalizedFormError(
                        translator("validation.access_row_invalid", row=row_number)
                    )
                if methods[index].get("credential_references"):
                    raise LocalizedFormError(translator("validation.access_linked", row=row_number))
                removed.add(index)
                continue
            method_type = str(row["type"]).strip()
            endpoint = str(row["endpoint"]).strip()
            auth_mode = str(row["auth_mode"]).strip()
            if not saved:
                next_index += 1
                if not method_type and not endpoint and not auth_mode and not addition:
                    continue
            if not method_type:
                raise LocalizedFormError(
                    translator("validation.access_type_required", row=row_number)
                )
            if not endpoint:
                raise LocalizedFormError(
                    translator("validation.access_endpoint_required", row=row_number)
                )
            method_payload = methods[index] if saved else {}
            # Append to the stored list, not the visible projection. The catalog command
            # reauthorizes changed typed targets and checks the revision again on write.
            if addition and addition not in method_payload.get("credential_references", []):
                method_payload.setdefault("credential_references", []).append(addition)
            # Do not materialize displayed defaults on existing sparse rows.
            if not saved or method_type != method_payload.get("type", DEFAULT_ACCESS_TYPE):
                method_payload["type"] = method_type
            if endpoint != original_endpoints.get((ref, index)):
                # A changed URL selects a different destination, not a change
                # to the shared listener. Let normal URL resolution bind it.
                method_payload.pop("endpoint_id", None)
                method_payload["endpoint"] = endpoint
            if not auth_mode:
                method_payload.pop("auth_mode", None)
            elif not saved or auth_mode != method_payload.get("auth_mode", "unknown"):
                method_payload["auth_mode"] = auth_mode
            if not saved:
                methods.append(method_payload)
        if len(removed) != len(requested):
            raise LocalizedFormError(translator("validation.access_remove_invalid"))
        # All submitted indexes refer to the original revision, even when a
        # preceding method was marked for removal or a blank new row skipped.
        if removed or methods:
            data["access_methods"] = [
                method for index, method in enumerate(methods) if index not in removed
            ]
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=target.id,
            kind=target.kind,
            label=target.label,
            status=target.status,
            summary=target.summary,
            data=data,
        )
    except (ValidationError, ValueError) as exc:
        # Retain all requested actions, even rows after the first validation error.
        for row in submitted_rows:
            row["remove"] = row["index"] in requested
        # Do not re-query the saved list and bind these rows to newer indexes.
        return _render_object_detail(
            request,
            session,
            object_id,
            read_model=read_model,
            error=form_error(request, exc),
            edit_section="access",
            can_write_enabled=True,
            form_rows={"access_methods": redact_secret_values(submitted_rows, replacement="")},
            status_code=422,
        )
    if removed or methods:
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=_ui_expected_revision(
                    request,
                    if_match,
                    read_model.catalog_object.revision,
                ),
            ),
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
        status_code=303,
    )


@router.post(
    "/objects/{object_id}/delete",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def delete_object_from_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    if_match: Annotated[str, Form()],
    confirm_delete: Annotated[str, Form()],
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    if confirm_delete != object_id:
        raise HTTPException(status_code=422, detail="Invalid deletion confirmation")
    try:
        execute_ui_command(
            session,
            context,
            lambda: delete_catalog_object(
                session,
                context,
                object_id=object_id,
                expected_revision=if_match,
            ),
        )
    except HTTPException as exc:
        key = {412: "delete.stale", 409: "delete.blocked"}.get(exc.status_code)
        if key is None:
            raise
        return _detail_form_error_response(
            request, session, object_id, edit_section="delete",
            error=translation_context(request)["t"](key), status_code=exc.status_code,
        )
    return RedirectResponse(url="/?notice=object-deleted", status_code=303)


def _detail_form_error_response(
    request: Request,
    session: Session,
    object_id: str,
    *,
    error: str,
    edit_section: str,
    editor_if_match: str | None = None,
    form_rows: Mapping[str, list[Mapping[str, Any]]] | None = None,
    status_code: int = 422,
):
    read_model = query_catalog_detail(
        session,
        object_id,
        read_access_from_request(request),
    )
    if read_model is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    return _render_object_detail(
        request,
        session,
        object_id,
        read_model=read_model,
        error=error,
        edit_section=edit_section,
        can_write_enabled=True,
        editor_if_match=editor_if_match,
        form_rows=form_rows,
        status_code=status_code,
    )


def _grant_form_error_response(
    request: Request,
    session: Session,
    object_id: str,
    *,
    error: str,
    status_code: int,
) -> HTMLResponse:
    return _render_object_detail(
        request,
        session,
        object_id,
        error=error,
        edit_section="permissions",
        can_write_enabled=False,
        status_code=status_code,
    )


def _empty_form() -> dict[str, Any]:
    form: dict[str, Any] = {
        "id": "",
        "kind": "system",
        "label": "",
        "primary_name": "",
        "labels": "",
        "platform": "",
        "environment": DEFAULT_ENVIRONMENT,
        "hostname": "",
        "device_category": "",
        "device_manufacturer": "",
        "device_model": "",
        "status": "active",
        "summary": "",
        "data_json": SAFE_DATA_JSON_FALLBACK,
        "hosted_on_system_id": "",
        "relation_target_ref": "",
        "relation_type": "hosts",
        "idempotency_key": uuid4().hex,
    }
    form.update(dict.fromkeys(PROJECT_FORM_KEYS, ""))
    form.update(dict.fromkeys(RUNBOOK_FORM_KEYS, ""))
    form["runbook_status"] = "draft"
    form["approval_required"] = "false"
    form["runbook_rows"] = {table: blank_runbook_rows(table) for table in RUNBOOK_TABLES}
    return form


def _ui_expected_revision(
    _request: Request,
    if_match: str,
    _current_revision: int,
) -> int | str | None:
    if if_match:
        return if_match
    return None


def _raise_command_denial(
    *,
    object_id: str,
    permission: Permission,
) -> None:
    raise CommandAuthorizationDenied(
        object_id=object_id,
        permission=permission,
    )


def _concealed_runbook_references(
    data: Mapping[str, Any], access: ReadAccess
) -> dict[str, list[str]]:
    concealed: dict[str, list[str]] = {}
    for field_name in RUNBOOK_REFERENCE_LIST_FIELDS:
        raw = data.get(field_name)
        if not isinstance(raw, list):
            continue
        hidden = [
            value
            for value in raw
            if isinstance(value, str)
            and ":" in value
            and not access.policy.can(Permission.DISCOVER, value.split(":", 1)[1])
        ]
        if hidden:
            concealed[field_name] = hidden
    successor = data.get("superseded_by")
    if (
        isinstance(successor, str)
        and ":" in successor
        and not access.policy.can(Permission.DISCOVER, successor.split(":", 1)[1])
    ):
        concealed["superseded_by"] = [successor]
    return concealed


def _concealed_project_references(
    data: Mapping[str, Any],
    access: ReadAccess,
) -> dict[str, list[str]]:
    """Keep typed links the editor could not see out of the rewritten document."""
    concealed: dict[str, list[str]] = {}
    for field_name in PROJECT_REFERENCE_LIST_FIELDS:
        raw = data.get(field_name)
        if not isinstance(raw, list):
            continue
        hidden = [
            value
            for value in raw
            if isinstance(value, str)
            and ":" in value
            and not access.policy.can(Permission.DISCOVER, value.split(":", 1)[1])
        ]
        if hidden:
            concealed[field_name] = hidden
    return concealed


def _project_form_error(request: Request, exc: Exception) -> str:
    translator = translation_context(request)["t"]
    match = re.search(r"data\.([a-z_]+)", str(exc))
    field_name = match.group(1) if match is not None else "category"
    field_label = translator(f"project.field.{field_name}.label")
    if field_label == f"project.field.{field_name}.label":
        field_label = translator("project.panel.title")
    return translator("project.validation.field", field=field_label)


def _runbook_form_error(request: Request, exc: Exception) -> str:
    translator = translation_context(request)["t"]
    match = re.search(r"data\.([a-z_]+)", str(exc))
    field_name = match.group(1) if match is not None else "runbook_status"
    field_label = translator(f"runbook.field.{field_name}.label")
    if field_label == f"runbook.field.{field_name}.label":
        field_label = translator("runbook.panel.title")
    return translator("runbook.validation.field", field=field_label)


def _require_existing_ref(session: Session, ref: str) -> None:
    if ":" not in ref:
        raise HTTPException(status_code=422, detail="Invalid object reference")
    kind, object_id = ref.split(":", 1)
    target = get_object(session, object_id)
    if target is None or target.kind != kind:
        raise HTTPException(status_code=422, detail="Relationship target does not exist")


def _path_entries_draft(raw: str) -> str:
    """Only redisplay entries that can be parsed and redacted structurally."""
    try:
        entries = json.loads(raw)
        cleaned = json.dumps(redact_secret_values(entries, replacement=""), indent=2)
    except (ValueError, RecursionError):
        return ""
    return "" if find_secret_violations(cleaned) else cleaned


def _reject_secret_shaped_form_data(data: object) -> None:
    violations = find_secret_violations(data)
    if violations:
        raise ValueError("Catalog data contains secret-like content")


def _apply_primary_name(data: dict[str, Any], schema: Any, value: str) -> None:
    if schema.primary_name_storage != "network_hostname":
        return
    network = dict(data.get("network") if isinstance(data.get("network"), Mapping) else {})
    existing_hostnames = network.get("hostnames")
    hostname_values = (
        [str(hostname) for hostname in existing_hostnames]
        if isinstance(existing_hostnames, list)
        else []
    )
    network["hostnames"] = [value, *hostname_values[1:]] if value else hostname_values[1:]
    if network["hostnames"] or network.get("addresses") or network.get("mac_addresses"):
        data["network"] = network
    else:
        data.pop("network", None)


def _relationship_notice(request: Request) -> str | None:
    notice = request.query_params.get("notice", "")
    key = {
        "device-created": "device.notice.created",
        "device-created-replayed": "device.notice.created_replayed",
        "relationship-attached": "device.notice.attached",
        "relationship-detached": "device.notice.detached",
        "relationship-noop": "device.notice.noop",
        "relationship-saved": "relationship.notice.saved",
        "relationship-removed": "relationship.notice.removed",
        "placement-moved": "placement.notice.moved",
        "path-removed": "network_path.removed",
    }.get(notice)
    if key is None:
        return None
    return translation_context(request)["t"](key)


def _credential_references(data: Mapping[str, Any]) -> list[dict[str, str]]:
    return [
        {"ref": ref, "id": object_id_from_ref(ref)}
        for ref in sorted(_collect_credential_references(data))
    ]


def _collect_credential_references(value: Any) -> set[str]:
    references: set[str] = set()
    if isinstance(value, Mapping):
        for child in value.values():
            if _is_credential_ref(child):
                references.add(child)
            references.update(_collect_credential_references(child))
    elif isinstance(value, list):
        for child in value:
            if _is_credential_ref(child):
                references.add(child)
            references.update(_collect_credential_references(child))
    return references
