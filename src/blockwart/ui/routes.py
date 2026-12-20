import json
import re
from collections.abc import Mapping
from typing import Annotated, Any
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.domain.activity import ACTIVITY_EVENT_TYPES
from blockwart.domain.attention import (
    ATTENTION_CATEGORY_VALUES,
    ATTENTION_REASON_VALUES,
    ATTENTION_SEVERITY_VALUES,
)
from blockwart.domain.auth import GrantScope, Permission, Role, validate_grant_target
from blockwart.domain.comment_markdown import render_comment_source
from blockwart.domain.decisions import (
    DECISION_SOURCE_TYPE_VALUES,
    DECISION_STATUS_VALUES,
    DecisionIntegrityError,
)
from blockwart.domain.object_schema import (
    CREDENTIAL_PROVIDERS,
    DEVICE_CATEGORIES,
    INSTALLED_SOFTWARE_KINDS,
    NETWORK_CATEGORIES,
)
from blockwart.domain.placement import CANONICAL_PLACEMENT_RELATION_TYPE, PlacementError
from blockwart.domain.projects import ProjectCategory, ProjectStatus
from blockwart.domain.provenance import CatalogProvenance
from blockwart.domain.relationships import (
    RelationshipIntegrityError,
)
from blockwart.domain.release_monitoring import (
    RELEASE_STATUS_VALUES,
)
from blockwart.domain.schema_projection import minimal_object_data
from blockwart.domain.security import find_secret_violations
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
from blockwart.schemas.catalog import (
    CatalogObjectIn,
    CatalogObjectOut,
)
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
from blockwart.services.commands import (
    CommandAuthorizationDenied,
    authorize_object_command,
    create_attached_device,
    create_catalog_root,
    create_child_object,
    create_object_relationship,
    delete_catalog_object,
    delete_object_relationship,
    revision_etag,
    update_catalog_object,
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
from blockwart.services.project_access_preview import project_access_previews
from blockwart.services.project_chronology import (
    add_project_chronology_entry,
    query_project_chronology_page,
    query_project_overview_page,
)
from blockwart.services.project_workspace import item_summary
from blockwart.services.queries import (
    CatalogBrowseReadModel,
    list_authorized_relationships,
    object_id_from_ref,
    primary_name_value,
    query_catalog_browse,
    query_catalog_detail,
    query_device_graph,
    query_network_topology,
    query_sidebar_counts,
    sidebar_counts,
)
from blockwart.services.read_access import ReadAccess
from blockwart.services.release_monitoring import (
    check_authorized_service_release,
    query_release_overview,
    release_monitoring_settings,
)
from blockwart.ui.credential_usage import credential_usage
from blockwart.ui.forms import ParsedForm
from blockwart.ui.i18n import translation_context
from blockwart.ui.object_detail import (
    _decision_has_legacy_docs,
    _detail_navigation_context,
    _detail_template_context,
    _fields_by_key,
    _is_credential_ref,
    _localized_ui_schema_payload,
    _new_owner_scope,
    _project_detail_data,
    _supports_device_attachment_parent,
)
from blockwart.ui.object_fields import (
    ATTACHMENT_RELATION_TYPE,
    DECISION_KIND,
    DECISION_REFERENCE_LIST_FIELDS,
    DECISION_TEXT_FIELDS,
    DECISION_TEXT_LIST_FIELDS,
    DECISION_TIMESTAMP_FIELDS,
    DEVICE_OBJECT_KIND,
    HARDWARE_OBJECT_KINDS,
    NETWORK_ADDRESS_EDIT_KINDS,
    NETWORK_ENDPOINT_EDIT_KINDS,
    NETWORK_PORT_EDIT_KINDS,
    OBJECT_KINDS,
    OBJECT_STATUSES_UI,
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
    _access_form_rows,
    _apply_decision_form_data,
    _apply_device_fields,
    _apply_hardware_fields,
    _apply_service_information_fields,
    _decision_submitted_docs,
    _editable_data_copy,
    _network_form_rows,
    _parse_object_form_data,
    _relationship_metadata_from_form,
    _safe_decision_form_docs,
    _safe_decision_form_values,
    _split_label_values,
    _submitted_form_rows,
    _submitted_gatus_document,
    _validated_address_rows,
    _validated_endpoint_rows,
    _validated_port_rows,
)
from blockwart.ui.paths import TEMPLATE_DIR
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
from blockwart.ui.runbook_forms import (
    RUNBOOK_CHANGE_FALLBACK_OPTIONS,
    RUNBOOK_REFERENCE_LIST_FIELDS,
    RUNBOOK_RISK_OPTIONS,
    RUNBOOK_SOURCE_TYPE_OPTIONS,
    RUNBOOK_STATUS_OPTIONS,
    RUNBOOK_TABLES,
    RunbookForm,
    apply_runbook_form_data,
    blank_runbook_rows,
    runbook_has_legacy_rows,
    safe_runbook_form_rows,
    safe_runbook_form_values,
)
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
    read_access_from_request,
    require_browser_read_access,
    require_browser_write_csrf,
)
from blockwart.ui.write_commands import execute_ui_command, ui_write_context

templates = Jinja2Templates(directory=TEMPLATE_DIR)
router = APIRouter(
    tags=["ui"],
    include_in_schema=False,
    dependencies=[Depends(require_browser_read_access)],
)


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
    show_create_root_form = show_create_root_form and can_create_root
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
    normalized_query = q.strip().casefold()
    selected_asset_ref = selected_asset_ref_override or next(
        (
            f"{catalog_object.kind}:{catalog_object.id}"
            for catalog_object in read_model.objects
            if normalized_query
            and normalized_query
            in {
                catalog_object.id.casefold(),
                read_model.display_names[catalog_object.id].casefold(),
            }
        ),
        next(
            (f"{catalog_object.kind}:{catalog_object.id}" for catalog_object in read_model.objects),
            next(iter(explorer["assets"]), ""),
        ),
    )
    create_parents = [
        target
        for target in read_model.relation_targets
        if Permission.CREATE_CHILD in target.capabilities
    ]
    create_parent_options = _create_parent_options(
        create_parents,
        read_model.display_names,
    )
    # `create_child` is a generic object grant.  A principal can therefore
    # hold it on an object such as a service or an ordinary network segment
    # that no supported create-flow kind may actually use as its parent.  Do
    # not advertise or open a dead-end create flow in that case.
    show_create_form = show_create_form and bool(create_parent_options)
    create_kind_options = _create_kind_options(
        create_parent_options,
        localized_schemas,
        translator,
    )
    creatable_kinds = [str(option["kind"]) for option in create_kind_options if option["enabled"]]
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
        "include_inherited_services": include_inherited_services,
        "is_filtered": bool(q or kind),
        "object_kinds": OBJECT_KINDS,
        "object_statuses": OBJECT_STATUSES_UI,
        "platform_types": PLATFORM_TYPES,
        "device_categories": sorted(DEVICE_CATEGORIES),
        "decision_statuses": DECISION_STATUS_VALUES,
        "decision_source_types": DECISION_SOURCE_TYPE_VALUES,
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
        "sidebar_counts": _sidebar_counts_from_browse(read_model),
        "health_counts": read_model.health_counts,
        "total_objects": read_model.total_objects,
        "error": error,
        "form": form,
        "systems": read_model.systems,
        "create_parent_options": create_parent_options,
        "create_kind_options": create_kind_options,
        "create_guide": create_guide,
        "selected_create_parent_ref": (
            selected_create_parent["ref"] if selected_create_parent else ""
        ),
        "create_parent_summary": create_parent_summary,
        "relation_types": RELATION_TYPES,
        "show_create_form": show_create_form,
        "index_relationships": read_model.index_relationships,
        "explorer": explorer,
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
    normalized_kind = kind if kind in OBJECT_KINDS else ""
    selected_view = view if view in {"catalog", "topology"} else "catalog"
    selected_topology_mode = (
        topology_mode if topology_mode in {"placement", "network"} else "placement"
    )
    selected_network_category = network_category if network_category in NETWORK_CATEGORIES else ""
    include_inherited_services = services in {"1", "true"}
    read_model = query_catalog_browse(
        session,
        read_access_from_request(request),
        query=q,
        kind=normalized_kind or None,
        include_network_topology=(
            selected_view == "topology" and selected_topology_mode == "network"
        ),
        include_inherited_services=include_inherited_services,
        network_category=selected_network_category or None,
    )
    create_enabled = any(
        Permission.CREATE_CHILD in target.capabilities for target in read_model.relation_targets
    )
    form = _empty_form()
    if normalized_kind:
        form["kind"] = normalized_kind
    if normalized_kind == "decision":
        form["decision_status"] = str(minimal_object_data("decision")["decision_status"])
    if normalized_kind == PROJECT_KIND:
        minimal_project = minimal_object_data(PROJECT_KIND)
        form["category"] = str(minimal_project["category"])
        form["project_status"] = str(minimal_project["project_status"])
    if normalized_kind == RUNBOOK_KIND:
        minimal_runbook = minimal_object_data(RUNBOOK_KIND)
        form["runbook_status"] = str(minimal_runbook["runbook_status"])
        form["approval_required"] = "false"
    return templates.TemplateResponse(
        request,
        "index.html",
        context=_index_template_context(
            request,
            read_model,
            q=q,
            kind=normalized_kind,
            view=selected_view,
            form=form,
            error=None,
            show_create_form=create_enabled and create == "1",
            show_create_root_form=create_root == "1",
            can_write_enabled=False,
            topology_mode=selected_topology_mode,
            network_category=selected_network_category,
            include_inherited_services=include_inherited_services,
        ),
    )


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
            include_total=True,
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
            "total": page.total,
            "status_counts": page.status_counts,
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
):
    access = read_access_from_request(request)
    try:
        page = query_project_overview_page(
            session,
            access,
            project_category=project_category,
            project_status=project_status,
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
            "selected_category": project_category or "",
            "selected_status": project_status or "",
            "project_categories": PROJECT_CATEGORY_OPTIONS,
            "project_statuses": PROJECT_STATUS_OPTIONS,
            "next_url": next_url,
            "can_create_root": access.principal.may_create_root_kind(PROJECT_KIND),
            "sidebar_counts": query_sidebar_counts(session, access),
            **i18n,
        },
    )


def _sidebar_counts_from_browse(read_model: CatalogBrowseReadModel) -> dict[str, int]:
    return sidebar_counts((item.kind, item.visibility) for item in read_model.all_objects)


def _resolve_visible_ref_links(
    refs: Any,
    *,
    display_names: Mapping[str, str],
    visible_refs: set[str],
) -> list[dict[str, str]]:
    if not isinstance(refs, list):
        return []
    links: list[dict[str, str]] = []
    for raw_ref in refs:
        if not isinstance(raw_ref, str) or raw_ref not in visible_refs:
            continue
        target_id = object_id_from_ref(raw_ref)
        if not target_id:
            continue
        links.append(
            {
                "ref": raw_ref,
                "id": target_id,
                "label": display_names.get(target_id, target_id),
                "url": f"/objects/{target_id}",
            }
        )
    return links


@router.get("/runbooks", response_class=HTMLResponse)
def runbooks_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    q: str = "",
    status: str = "",
    risk: str = "",
):
    access = read_access_from_request(request)
    read_model = query_catalog_browse(session, access, query=q, kind="runbook")
    all_runbooks = [
        item for item in read_model.all_objects if item.kind == "runbook"
    ]
    visible_refs = {f"{item.kind}:{item.id}" for item in read_model.all_objects}
    normalized_status = status if status in RUNBOOK_STATUS_OPTIONS else ""
    normalized_risk = risk if risk in RUNBOOK_RISK_OPTIONS else ""

    rows: list[dict[str, Any]] = []
    for item in read_model.objects:
        is_stub = item.visibility == "stub"
        data = item.data if not is_stub and isinstance(item.data, Mapping) else {}
        rb_status = str(data.get("runbook_status") or "") if not is_stub else ""
        rb_risk = str(data.get("risk_level") or "") if not is_stub else ""
        if normalized_status and rb_status != normalized_status:
            continue
        if normalized_risk and rb_risk != normalized_risk:
            continue
        applies_to = (
            _resolve_visible_ref_links(
                data.get("applies_to"),
                display_names=read_model.display_names,
                visible_refs=visible_refs,
            )
            if not is_stub
            else []
        )
        rows.append(
            {
                "id": item.id,
                "ref": f"{item.kind}:{item.id}",
                "label": primary_name_value(item),
                "summary": "" if is_stub else (item.summary or ""),
                "is_stub": is_stub,
                "runbook_status": rb_status,
                "risk_level": rb_risk,
                "requires_approval": bool(
                    data.get("approval_required") or data.get("requires_approval")
                )
                if not is_stub
                else False,
                "applies_to": applies_to,
                "updated_at": "" if is_stub else (item.last_changed or item.updated_at or ""),
                "can_write": (not is_stub) and (Permission.WRITE in item.capabilities),
                "detail_url": f"/objects/{item.id}",
                "edit_url": f"/objects/{item.id}?edit=runbook",
            }
        )

    kpi_total = len(all_runbooks)
    kpi_verified = sum(
        1
        for item in all_runbooks
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("runbook_status") in ("active", "approved")
    )
    kpi_draft = sum(
        1
        for item in all_runbooks
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("runbook_status") == "draft"
    )
    kpi_elevated_risk = sum(
        1
        for item in all_runbooks
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("risk_level") in ("disruptive", "destructive")
    )

    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "runbooks.html",
        context={
            "title": i18n["t"]("runbooks.overview.title"),
            "runbooks": rows,
            "q": q,
            "selected_status": normalized_status,
            "selected_risk": normalized_risk,
            "runbook_statuses": RUNBOOK_STATUS_OPTIONS,
            "runbook_risks": RUNBOOK_RISK_OPTIONS,
            "kpi": {
                "total": kpi_total,
                "verified": kpi_verified,
                "draft": kpi_draft,
                "elevated_risk": kpi_elevated_risk,
            },
            "can_create_root": access.principal.may_create_root_kind("runbook"),
            "sidebar_counts": _sidebar_counts_from_browse(read_model),
            **i18n,
        },
    )


@router.get("/decisions", response_class=HTMLResponse)
def decisions_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    q: str = "",
    status: str = "",
):
    access = read_access_from_request(request)
    read_model = query_catalog_browse(session, access, query=q, kind="decision")
    all_decisions = [
        item for item in read_model.all_objects if item.kind == "decision"
    ]
    visible_refs = {f"{item.kind}:{item.id}" for item in read_model.all_objects}
    normalized_status = status if status in DECISION_STATUS_VALUES else ""

    rows: list[dict[str, Any]] = []
    for item in read_model.objects:
        is_stub = item.visibility == "stub"
        data = item.data if not is_stub and isinstance(item.data, Mapping) else {}
        dec_status = str(data.get("decision_status") or "") if not is_stub else ""
        if normalized_status and dec_status != normalized_status:
            continue
        applies_to = (
            _resolve_visible_ref_links(
                data.get("applies_to"),
                display_names=read_model.display_names,
                visible_refs=visible_refs,
            )
            if not is_stub
            else []
        )
        raw_supersedes = data.get("supersedes") if not is_stub else None
        supersedes_links = _resolve_visible_ref_links(
            [raw_supersedes] if isinstance(raw_supersedes, str) else raw_supersedes,
            display_names=read_model.display_names,
            visible_refs=visible_refs,
        )
        rows.append(
            {
                "id": item.id,
                "ref": f"{item.kind}:{item.id}",
                "label": primary_name_value(item),
                "summary": "" if is_stub else (item.summary or ""),
                "is_stub": is_stub,
                "decision_status": dec_status,
                "applies_to": applies_to,
                "supersedes": supersedes_links,
                "updated_at": "" if is_stub else (item.last_changed or item.updated_at or ""),
                "can_write": (not is_stub) and (Permission.WRITE in item.capabilities),
                "detail_url": f"/objects/{item.id}",
                "edit_url": f"/objects/{item.id}?edit=decision",
            }
        )

    kpi_total = len(all_decisions)
    kpi_accepted = sum(
        1
        for item in all_decisions
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("decision_status") == "accepted"
    )
    kpi_proposed = sum(
        1
        for item in all_decisions
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("decision_status") == "proposed"
    )
    kpi_superseded = sum(
        1
        for item in all_decisions
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("decision_status") == "superseded"
    )

    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "decisions.html",
        context={
            "title": i18n["t"]("decisions.overview.title"),
            "decisions": rows,
            "q": q,
            "selected_status": normalized_status,
            "decision_statuses": DECISION_STATUS_VALUES,
            "kpi": {
                "total": kpi_total,
                "accepted": kpi_accepted,
                "proposed": kpi_proposed,
                "superseded": kpi_superseded,
            },
            "can_create_root": access.principal.may_create_root_kind("decision"),
            "sidebar_counts": _sidebar_counts_from_browse(read_model),
            **i18n,
        },
    )


@router.get("/credentials", response_class=HTMLResponse)
def credentials_overview(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    q: str = "",
    provider: str = "",
    create: bool = False,
):
    """Fail-closed overview of credential references. Never fetches secret values on GET."""
    return _credentials_page(request, session, q=q, provider=provider, create=create)


def _credentials_page(
    request: Request,
    session: Session,
    *,
    q: str = "",
    provider: str = "",
    create: bool = False,
    status_code: int = 200,
):
    access = read_access_from_request(request)
    read_model = query_catalog_browse(session, access)
    all_credentials = [
        item
        for item in read_model.all_objects
        if item.kind == "credential_reference"
    ]
    usage = credential_usage(session, read_model, list_authorized_relationships(session, access))
    grant_context = ui_write_context(request, access)
    normalized_q = q.strip().lower()
    normalized_provider = provider if provider in ("safe", "external") else ""

    rows: list[dict[str, Any]] = []
    for item in all_credentials:
        is_stub = item.visibility == "stub"
        label = primary_name_value(item)
        summary = "" if is_stub else (item.summary or "")
        if normalized_q:
            haystack = f"{label} {item.id} {summary}".lower()
            if normalized_q not in haystack:
                continue
        data = item.data if not is_stub and isinstance(item.data, Mapping) else {}
        cred_provider = (
            "safe"
            if (not is_stub and data.get("provider") == "safe")
            else "external"
        )
        if normalized_provider and (is_stub or cred_provider != normalized_provider):
            continue
        caps = set(item.capabilities)
        if is_stub:
            access_scope = "restricted"
        elif Permission.MANAGE_ACCESS in caps:
            access_scope = (
                "owner"
                if actor_can_manage_owner_grants(grant_context, object_id=item.id)
                else "access_manager"
            )
        elif Permission.WRITE_REFERENCE_CONTENT in caps or Permission.WRITE in caps:
            access_scope = "write"
        elif Permission.READ_REFERENCE_CONTENT in caps:
            access_scope = "content"
        else:
            access_scope = "metadata"

        item_ref = f"{item.kind}:{item.id}"
        rows.append(
            {
                "id": item.id,
                "ref": item_ref,
                "label": label,
                "summary": summary,
                "is_stub": is_stub,
                "provider": "restricted" if is_stub else cred_provider,
                "access_scope": access_scope,
                "used_by": usage.get(item_ref, []),
                "updated_at": "" if is_stub else (item.last_changed or item.updated_at or ""),
                "can_write": (not is_stub) and (Permission.WRITE in caps),
                "detail_url": f"/objects/{item.id}",
                "edit_url": f"/objects/{item.id}?edit=overview",
            }
        )

    kpi_total = len(all_credentials)
    kpi_safe = sum(
        1
        for item in all_credentials
        if item.visibility != "stub"
        and isinstance(item.data, Mapping)
        and item.data.get("provider") == "safe"
    )
    kpi_external = sum(
        1
        for item in all_credentials
        if item.visibility != "stub"
        and (not isinstance(item.data, Mapping) or item.data.get("provider") != "safe")
    )

    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "credentials.html",
        status_code=status_code,
        context={
            "title": i18n["t"]("credentials.overview.title"),
            "credentials": rows,
            "show_create": create,
            "create_error": status_code >= 400,
            "providers": sorted(CREDENTIAL_PROVIDERS),
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            "idempotency_key": uuid4().hex,
            "q": q,
            "selected_provider": normalized_provider,
            "kpi": {
                "total": kpi_total,
                "safe": kpi_safe,
                "external": kpi_external,
            },
            "can_create_root": access.principal.may_create_root_kind(
                "credential_reference"
            ),
            "sidebar_counts": _sidebar_counts_from_browse(read_model),
            **i18n,
        },
    )


@router.post(
    "/credentials",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def create_credential_reference_root(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    object_id: Annotated[str, Form()],
    label: Annotated[str, Form()],
    provider: Annotated[str, Form()],
    idempotency_key: Annotated[str, Form(max_length=128)],
):
    """Create only reference metadata; no locator, value or service binding."""
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    if not access.principal.may_create_root_kind("credential_reference"):
        execute_ui_command(
            session,
            context,
            lambda: _raise_command_denial(
                object_id="<catalog-root>", permission=Permission.CREATE_CHILD
            ),
        )
    try:
        payload = CatalogObjectIn(
            id=object_id.strip(),
            kind="credential_reference",
            label=label.strip() or object_id.strip(),
            data={"schema_version": 1, "provider": provider, "secret_value_stored": False},
        )
        result = execute_ui_command(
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
    except (HTTPException, ValueError) as exc:
        status = exc.status_code if isinstance(exc, HTTPException) else 422
        if status not in (409, 422):
            raise
        return _credentials_page(request, session, create=True, status_code=status)
    return RedirectResponse(
        url=_detail_redirect_url(request, result.catalog_object.id), status_code=303
    )


@router.get("/projects/filters/normalize")
def normalize_project_filter_submission(
    project_category: str | None = None,
    project_status: str | None = None,
) -> RedirectResponse:
    """Redirect a native Project filter form to its canonical typed URL."""
    parameters = [
        (name, value)
        for name, value in (
            ("project_category", project_category),
            ("project_status", project_status),
        )
        if value not in (None, "")
    ]
    target = "/projects"
    if parameters:
        target = f"{target}?{urlencode(parameters)}"
    return RedirectResponse(target, status_code=303)


def _project_workspace_response(
    request: Request,
    session: Session,
    object_id: str,
    *,
    error: str | None = None,
    edit: bool = False,
    submitted_form: ProjectForm | None = None,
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
        try:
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
            form_values.update(safe_project_form_values(submitted_form))
            source_rows = safe_project_form_rows(submitted_form, "sources") or source_rows
        context = {
            "title": f"{project.label} - Blockwart",
            "object": project,
            "is_stub": False,
            "can_write": can_write,
            "edit": edit and can_write,
            "error": error,
            "project": detail,
            "external_access": project_access_previews(
                session, access, [session.get(CatalogObject, object_id)],
            ).get(object_id),
            "project_form": form_values,
            "source_rows": source_rows,
            "project_source_types": PROJECT_SOURCE_TYPE_OPTIONS,
            "project_reference_kinds": PROJECT_REFERENCE_KIND_OPTIONS,
            "chronology": chronology,
            "item_summary": item_summary(session, access, object_id),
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
            "object_etag": revision_etag(project.revision),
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
):
    return _project_workspace_response(
        request,
        session,
        object_id,
        edit=edit,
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
        data = _editable_data_copy(existing.data)
        apply_project_workspace_form_data(
            data,
            project_form,
            submitted_controls=submitted_controls,
            concealed_references=_concealed_project_references(data, access),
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
                str(exc.detail)
                if isinstance(exc, HTTPException)
                else _project_form_error(request, exc)
            ),
            edit=True,
            submitted_form=project_form,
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
            error="Invalid Project chronology kind",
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
            error=_safe_error_message(exc),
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
def settings_hub(request: Request):
    access = read_access_from_request(request)
    i18n = translation_context(request)
    return templates.TemplateResponse(
        request,
        "settings.html",
        context={
            "title": i18n["t"]("settings.title"),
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
    error: str | None,
    notice: str | None = None,
    edit_section: str,
    can_write_enabled: bool,
    relationship_form: Mapping[str, Any] | None = None,
    data_json_override: str | None = None,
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
            data_json_override=data_json_override,
            form_rows=form_rows,
        )
    )
    if (detail_read_model.catalog_object.kind == "project"
            and detail_read_model.catalog_object.visibility == "detail"):
        context["external_access"] = project_access_previews(
            session, access, [session.get(CatalogObject, object_id)],
        ).get(object_id)
    context.update(navigation)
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
    return _render_object_detail(
        request,
        session,
        object_id,
        read_model=read_model,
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
            error="Unsupported grant role or scope.",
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
            error=_grant_error_message(request, exc),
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
            error="Unsupported grant role or scope.",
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
            error=_grant_error_message(request, exc),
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
            error=_grant_error_message(request, exc),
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
            error=_grant_error_message(request, exc),
            status_code=exc.status_code,
        )
    return RedirectResponse(
        url=f"{_detail_redirect_url(request, object_id)}&edit=permissions",
        status_code=303,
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
    platform: Annotated[str, Form()] = "",
    hostname: Annotated[str | None, Form()] = None,
    device_category: Annotated[str | None, Form()] = None,
    device_manufacturer: Annotated[str | None, Form()] = None,
    device_model: Annotated[str | None, Form()] = None,
    status: Annotated[str, Form()] = "active",
    summary: Annotated[str, Form()] = "",
    data_json: Annotated[str, Form()] = "{}",
    hosted_on_system_id: Annotated[str, Form()] = "",
    relation_target_ref: Annotated[str, Form()] = "",
    relation_type: Annotated[str, Form()] = "hosts",
    idempotency_key: Annotated[str, Form(max_length=128)] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    if not access.policy.authorized_ids(Permission.CREATE_CHILD):
        execute_ui_command(
            session,
            context,
            lambda: _raise_command_denial(
                object_id="<placement-parent>",
                permission=Permission.CREATE_CHILD,
            ),
        )
    form = {
        "id": object_id,
        "kind": kind,
        "label": label or "",
        "primary_name": primary_name or hostname or label or "",
        "labels": labels,
        "platform": platform,
        "hostname": hostname or "",
        "device_category": device_category or "",
        "device_manufacturer": device_manufacturer or "",
        "device_model": device_model or "",
        "status": status,
        "summary": summary,
        "data_json": data_json,
        "hosted_on_system_id": hosted_on_system_id,
        "relation_target_ref": relation_target_ref,
        "relation_type": relation_type,
        "idempotency_key": idempotency_key,
    }
    try:
        data = _parse_object_form_data(data_json)
        _reject_secret_shaped_form_data(data)
        ui_schema = get_ui_schema(kind)
        label_values = _split_label_values(labels)
        if label_values:
            data["labels"] = label_values
        else:
            data.pop("labels", None)
        if ui_schema.supports_platform:
            if platform and platform not in PLATFORM_TYPES:
                raise ValueError("Unsupported platform")
            if platform:
                data["platform"] = platform
            else:
                data.pop("platform", None)
        else:
            data.pop("platform", None)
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
        parent = get_object(session, parent_id)
        if parent is None or parent.kind != parent_kind:
            raise ValueError("Parent reference does not match the authorized object")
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
                    payload=payload,
                    idempotency_key=idempotency_key,
                    idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
                ),
            )
    except (HTTPException, json.JSONDecodeError, ValidationError, ValueError) as exc:
        form["data_json"] = SAFE_DATA_JSON_FALLBACK
        read_model = query_catalog_browse(
            session,
            read_access_from_request(request),
        )
        return templates.TemplateResponse(
            request,
            "index.html",
            context=_index_template_context(
                request,
                read_model,
                q="",
                kind="",
                view="catalog",
                form=form,
                error=(
                    str(exc.detail)
                    if isinstance(exc, HTTPException)
                    else _decision_form_error(request, exc)
                    if kind == DECISION_KIND
                    else _safe_error_message(exc)
                ),
                show_create_form=True,
                can_write_enabled=True,
                form_kind=kind,
            ),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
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
    platform: Annotated[str, Form()] = "",
    hostname: Annotated[str | None, Form()] = None,
    device_category: Annotated[str | None, Form()] = None,
    device_manufacturer: Annotated[str | None, Form()] = None,
    device_model: Annotated[str | None, Form()] = None,
    status: Annotated[str, Form()] = "active",
    summary: Annotated[str, Form()] = "",
    decision_status: Annotated[str | None, Form()] = None,
    decision_context: Annotated[str | None, Form(alias="context")] = None,
    decision: Annotated[str | None, Form()] = None,
    rationale: Annotated[str | None, Form()] = None,
    alternatives: Annotated[str | None, Form()] = None,
    consequences: Annotated[str | None, Form()] = None,
    decided_at: Annotated[str | None, Form()] = None,
    effective_at: Annotated[str | None, Form()] = None,
    review_after: Annotated[str | None, Form()] = None,
    applies_to: Annotated[str | None, Form()] = None,
    related_projects: Annotated[str | None, Form()] = None,
    related_runbooks: Annotated[str | None, Form()] = None,
    related_decisions: Annotated[str | None, Form()] = None,
    supersedes: Annotated[str | None, Form()] = None,
    superseded_by: Annotated[str | None, Form()] = None,
    doc_source_type: Annotated[list[str] | None, Form()] = None,
    doc_title: Annotated[list[str] | None, Form()] = None,
    doc_url: Annotated[list[str] | None, Form()] = None,
    doc_published_at: Annotated[list[str] | None, Form()] = None,
    idempotency_key: Annotated[str, Form(max_length=128)] = "",
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    # Fail closed before any kind-specific form field is parsed. The command
    # re-resolves the same rule from current database state and stays the
    # authoritative gate.
    if not access.principal.may_create_root_kind(kind):
        execute_ui_command(
            session,
            context,
            lambda: _raise_command_denial(
                object_id="<catalog-root>",
                permission=Permission.CREATE_CHILD,
            ),
        )
    decision_values = {
        "decision_status": decision_status,
        "context": decision_context,
        "decision": decision,
        "rationale": rationale,
        "alternatives": alternatives,
        "consequences": consequences,
        "decided_at": decided_at,
        "effective_at": effective_at,
        "review_after": review_after,
        "applies_to": applies_to,
        "related_projects": related_projects,
        "related_runbooks": related_runbooks,
        "related_decisions": related_decisions,
        "supersedes": supersedes,
        "superseded_by": superseded_by,
    }
    decision_docs = _decision_submitted_docs(
        doc_source_type,
        doc_title,
        doc_url,
        doc_published_at,
    )
    form: dict[str, Any] = {
        "id": object_id,
        "kind": kind,
        "label": label or "",
        "primary_name": primary_name or hostname or label or "",
        "labels": labels,
        "platform": platform,
        "hostname": hostname or "",
        "device_category": device_category or "",
        "device_manufacturer": device_manufacturer or "",
        "device_model": device_model or "",
        "status": status,
        "summary": summary,
        "idempotency_key": idempotency_key,
        **{key: value or "" for key, value in decision_values.items()},
        "decision_docs": decision_docs or _empty_form()["decision_docs"],
        **safe_runbook_form_values(runbook_form),
        "runbook_rows": {
            table: safe_runbook_form_rows(runbook_form, table) or blank_runbook_rows(table)
            for table in RUNBOOK_TABLES
        },
    }
    try:
        data: dict[str, Any] = {}
        if kind == DECISION_KIND:
            _apply_decision_form_data(data, decision_values, decision_docs)
            _reject_secret_shaped_form_data(data)
        if kind == PROJECT_KIND:
            apply_project_form_data(data, project_form)
            _reject_secret_shaped_form_data(data)
        if kind == RUNBOOK_KIND:
            apply_runbook_form_data(data, runbook_form)
            _reject_secret_shaped_form_data(data)
        ui_schema = get_ui_schema(kind)
        label_values = _split_label_values(labels)
        if label_values:
            data["labels"] = label_values
        if ui_schema.supports_platform:
            if platform and platform not in PLATFORM_TYPES:
                raise ValueError("Unsupported platform")
            if platform:
                data["platform"] = platform
        primary_value = (primary_name or hostname or label or object_id).strip()
        _apply_primary_name(data, ui_schema, primary_value)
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
        if kind == DECISION_KIND:
            form.update(_safe_decision_form_values(decision_values))
            form["decision_docs"] = _safe_decision_form_docs(decision_docs)
        if kind == PROJECT_KIND:
            form.update(safe_project_form_values(project_form))
        if kind == RUNBOOK_KIND:
            form.update(safe_runbook_form_values(runbook_form))
            form["runbook_rows"] = {
                table: safe_runbook_form_rows(runbook_form, table) or blank_runbook_rows(table)
                for table in RUNBOOK_TABLES
            }
        read_model = query_catalog_browse(
            session,
            read_access_from_request(request),
        )
        return templates.TemplateResponse(
            request,
            "index.html",
            context=_index_template_context(
                request,
                read_model,
                q="",
                kind="",
                view="catalog",
                form=form,
                error=(
                    str(exc.detail)
                    if isinstance(exc, HTTPException)
                    else _decision_form_error(request, exc)
                    if kind == DECISION_KIND
                    else _project_form_error(request, exc)
                    if kind == PROJECT_KIND
                    else _runbook_form_error(request, exc)
                    if kind == RUNBOOK_KIND
                    else _safe_error_message(exc)
                ),
                show_create_form=False,
                show_create_root_form=True,
                can_write_enabled=True,
                form_kind=kind,
            ),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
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
        metadata = _relationship_metadata_from_form(
            relation_type,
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
        error = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
        return _render_object_detail(
            request,
            session,
            object_id,
            error=error,
            edit_section="relationship-add",
            can_write_enabled=True,
            relationship_form={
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
            error=str(exc.detail),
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
            error=str(exc.detail),
            edit_section="",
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
    project_form: Annotated[ProjectForm, Depends()],
    submitted_controls: Annotated[frozenset[str], Depends(submitted_project_controls)],
    runbook_form: Annotated[RunbookForm, Depends()],
    label: Annotated[str | None, Form()] = None,
    primary_name: Annotated[str | None, Form()] = None,
    kind: Annotated[str | None, Form()] = None,
    status: Annotated[str | None, Form()] = None,
    platform: Annotated[str | None, Form()] = None,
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
    device_category: Annotated[str | None, Form()] = None,
    device_manufacturer: Annotated[str | None, Form()] = None,
    device_model: Annotated[str | None, Form()] = None,
    service_sources: Annotated[str | None, Form()] = None,
    service_running_version: Annotated[str | None, Form()] = None,
    decision_status: Annotated[str | None, Form()] = None,
    decision_context: Annotated[str | None, Form(alias="context")] = None,
    decision: Annotated[str | None, Form()] = None,
    rationale: Annotated[str | None, Form()] = None,
    alternatives: Annotated[str | None, Form()] = None,
    consequences: Annotated[str | None, Form()] = None,
    decided_at: Annotated[str | None, Form()] = None,
    effective_at: Annotated[str | None, Form()] = None,
    review_after: Annotated[str | None, Form()] = None,
    applies_to: Annotated[str | None, Form()] = None,
    related_projects: Annotated[str | None, Form()] = None,
    related_runbooks: Annotated[str | None, Form()] = None,
    related_decisions: Annotated[str | None, Form()] = None,
    supersedes: Annotated[str | None, Form()] = None,
    superseded_by: Annotated[str | None, Form()] = None,
    doc_source_type: Annotated[list[str] | None, Form()] = None,
    doc_title: Annotated[list[str] | None, Form()] = None,
    doc_url: Annotated[list[str] | None, Form()] = None,
    doc_published_at: Annotated[list[str] | None, Form()] = None,
    data_json: Annotated[str | None, Form()] = None,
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
    submitted_hardware = any(
        value is not None
        for value in (
            hardware_model,
            hardware_cpu_vendor,
            hardware_cpu_name,
            hardware_cpu_cores,
            hardware_memory,
            hardware_gpu,
            hardware_storage,
        )
    )
    submitted_service_information = any(
        value is not None
        for value in (
            service_sources,
            service_running_version,
        )
    )
    submitted_device = any(
        value is not None
        for value in (
            device_category,
            device_manufacturer,
            device_model,
        )
    )
    decision_values = {
        "decision_status": decision_status,
        "context": decision_context,
        "decision": decision,
        "rationale": rationale,
        "alternatives": alternatives,
        "consequences": consequences,
        "decided_at": decided_at,
        "effective_at": effective_at,
        "review_after": review_after,
        "applies_to": applies_to,
        "related_projects": related_projects,
        "related_runbooks": related_runbooks,
        "related_decisions": related_decisions,
        "supersedes": supersedes,
        "superseded_by": superseded_by,
    }
    decision_docs = _decision_submitted_docs(
        doc_source_type,
        doc_title,
        doc_url,
        doc_published_at,
    )
    submitted_decision = any(value is not None for value in decision_values.values()) or any(
        value is not None for value in (doc_source_type, doc_title, doc_url, doc_published_at)
    )
    try:
        existing_object = get_object(session, object_id)
        if existing_object is None:
            raise HTTPException(status_code=404, detail="Catalog object not found")
        target_kind = kind or existing_object.kind
        data = _editable_data_copy(
            existing_object.data if data_json is None else _parse_object_form_data(data_json)
        )
        if existing_object.kind == "credential_reference" and data_json is None:
            # Metadata forms that do not carry a JSON document must not echo
            # unreadable protected content into the shared command gate.
            data.pop("reference", None)
        ui_schema = (
            REFERENCE_UI_SCHEMA
            if target_kind == "credential_reference"
            else get_ui_schema(target_kind)
        )
        primary_value = None
        if primary_name is not None or hostname is not None or label is not None:
            primary_value = (primary_name or hostname or label or "").strip()
            _apply_primary_name(data, ui_schema, primary_value)
        if platform is not None:
            cleaned_platform = platform.strip()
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
            allowed_hardware_fields = {
                str(field["key"])
                for field in schema_field_payload(ui_schema)
                if str(field["key"]).startswith("hardware_")
            }
            _apply_hardware_fields(
                data,
                model=hardware_model if "hardware_model" in allowed_hardware_fields else None,
                cpu_vendor=(
                    hardware_cpu_vendor
                    if "hardware_cpu_vendor" in allowed_hardware_fields
                    else None
                ),
                cpu_name=(
                    hardware_cpu_name if "hardware_cpu_name" in allowed_hardware_fields else None
                ),
                cpu_cores=(
                    hardware_cpu_cores if "hardware_cpu_cores" in allowed_hardware_fields else None
                ),
                memory=hardware_memory if "hardware_memory" in allowed_hardware_fields else None,
                gpu=hardware_gpu if "hardware_gpu" in allowed_hardware_fields else None,
                storage=hardware_storage if "hardware_storage" in allowed_hardware_fields else None,
            )
        if target_kind == DEVICE_OBJECT_KIND and submitted_device:
            allowed_device_fields = {
                str(field["key"])
                for field in schema_field_payload(ui_schema)
                if str(field["key"]).startswith("device_")
            }
            _apply_device_fields(
                data,
                category=device_category if "device_category" in allowed_device_fields else None,
                manufacturer=(
                    device_manufacturer if "device_manufacturer" in allowed_device_fields else None
                ),
                model=device_model if "device_model" in allowed_device_fields else None,
            )
        if target_kind in SERVICE_INFORMATION_OBJECT_KINDS and submitted_service_information:
            allowed_service_information_fields = {
                str(field["key"])
                for field in schema_field_payload(ui_schema)
                if str(field["key"]).startswith("service_")
            }
            _apply_service_information_fields(
                data,
                sources=(
                    service_sources
                    if "service_sources" in allowed_service_information_fields
                    else None
                ),
                running_version=(
                    service_running_version
                    if "service_running_version" in allowed_service_information_fields
                    else None
                ),
            )
        if target_kind == PROJECT_KIND and submitted_project:
            if "agent_instructions" in submitted_controls:
                project_form.values["agent_instructions"] = (
                    project_form.values["agent_instructions"] or ""
                )
            apply_project_form_data(
                data,
                project_form,
                concealed_references=_concealed_project_references(data, access),
                preserve_legacy_sources=project_has_legacy_rows(data, "sources"),
            )
        if target_kind == RUNBOOK_KIND and submitted_runbook:
            apply_runbook_form_data(
                data,
                runbook_form,
                concealed_references=_concealed_runbook_references(data, access),
                preserve_legacy_sources=runbook_has_legacy_rows(data, "sources"),
            )
        if target_kind == DECISION_KIND and submitted_decision:
            _apply_decision_form_data(
                data,
                decision_values,
                decision_docs,
                concealed_references=_concealed_decision_references(data, access),
                preserve_legacy_docs=_decision_has_legacy_docs(data),
            )
        _reject_secret_shaped_form_data(data)
        payload = CatalogObjectIn(
            id=object_id,
            kind=target_kind,
            label=primary_value or label or existing_object.label,
            status=status or existing_object.status or "active",
            summary=existing_object.summary if summary is None else summary or None,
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
    except (HTTPException, json.JSONDecodeError, ValidationError, ValueError) as exc:
        read_model = query_catalog_detail(
            session,
            object_id,
            read_access_from_request(request),
        )
        if read_model is None:
            raise HTTPException(status_code=404, detail="Catalog object not found") from exc
        return _render_object_detail(
            request,
            session,
            object_id,
            read_model=read_model,
            error=(
                str(exc.detail)
                if isinstance(exc, HTTPException)
                else _decision_form_error(request, exc)
                if submitted_decision
                else _project_form_error(request, exc)
                if submitted_project
                else _runbook_form_error(request, exc)
                if submitted_runbook
                else translation_context(request)["t"]("reference_content.metadata_invalid")
                if read_model.catalog_object.kind == "credential_reference"
                else _safe_error_message(exc)
            ),
            edit_section=(
                "decision"
                if submitted_decision
                else "project"
                if submitted_project
                else "runbook"
                if submitted_runbook
                else "device"
                if submitted_device
                else "service-information"
                if submitted_service_information
                else "hardware"
                if submitted_hardware
                else "overview"
            ),
            can_write_enabled=True,
            data_json_override=SAFE_DATA_JSON_FALLBACK,
            form_rows=(
                {
                    "decision_form": [_safe_decision_form_values(decision_values)],
                    "decision_docs": _safe_decision_form_docs(decision_docs),
                }
                if submitted_decision
                else {
                    "project_form": [safe_project_form_values(project_form)],
                    **{
                        f"project_{table}": safe_project_form_rows(project_form, table)
                        for table in PROJECT_TABLES
                    },
                }
                if submitted_project
                else {
                    "runbook_form": [safe_runbook_form_values(runbook_form)],
                    **{
                        f"runbook_{table}": safe_runbook_form_rows(runbook_form, table)
                        for table in RUNBOOK_TABLES
                    },
                }
                if submitted_runbook
                else {
                    "device_fields": [
                        {
                            "category": device_category or "",
                            "manufacturer": device_manufacturer or "",
                            "model": device_model or "",
                        }
                    ]
                }
                if submitted_device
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
            error=_safe_error_message(exc),
            edit_section="installed-software",
            form_rows={"installed_software": submitted_rows},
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
            error=(str(exc.detail) if isinstance(exc, HTTPException) else _safe_error_message(exc)),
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
            error=(str(exc.detail) if isinstance(exc, HTTPException) else _safe_error_message(exc)),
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
            error=(str(exc.detail) if isinstance(exc, HTTPException) else _safe_error_message(exc)),
            edit_section="components",
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(
        url=_detail_redirect_url(request, object_id),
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
        data = _editable_data_copy(existing_object.data)
        network = dict(data.get("network") if isinstance(data.get("network"), Mapping) else {})
        if existing_object.kind in NETWORK_ADDRESS_EDIT_KINDS:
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
        if existing_object.kind in NETWORK_ENDPOINT_EDIT_KINDS:
            data["endpoints"] = _validated_endpoint_rows(
                data.get("endpoints"),
                submitted_rows["network_endpoints"],
                translator,
            )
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
            error=_safe_error_message(exc),
            edit_section="network",
            form_rows=submitted_rows,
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
    submitted_rows = _access_form_rows(form, read_model)
    translator = translation_context(request)["t"]
    allowed_sources = {f"{read_model.catalog_object.kind}:{read_model.catalog_object.id}"}
    changed_objects: dict[str, CatalogObjectOut] = {}
    changed_data: dict[str, dict[str, Any]] = {}
    seen_rows: set[tuple[str, int]] = set()
    try:
        for row_number, row in enumerate(submitted_rows, start=1):
            ref = str(row["source_ref"])
            method_type = str(row["type"]).strip()
            endpoint = str(row["endpoint"]).strip()
            auth_mode = str(row["auth_mode"]).strip()
            if not method_type and not endpoint and not auth_mode:
                continue
            if ref not in allowed_sources or ":" not in ref:
                raise ValueError(translator("validation.access_source_invalid", row=row_number))
            if not method_type:
                raise ValueError(translator("validation.access_type_required", row=row_number))
            if not endpoint:
                raise ValueError(translator("validation.access_endpoint_required", row=row_number))
            try:
                index = int(str(row["index"]))
            except ValueError as exc:
                raise ValueError(
                    translator("validation.access_row_invalid", row=row_number)
                ) from exc
            if index < 0 or (ref, index) in seen_rows:
                raise ValueError(translator("validation.access_row_invalid", row=row_number))
            seen_rows.add((ref, index))
            kind, target_id = ref.split(":", 1)
            target = changed_objects.get(ref) or get_object(session, target_id)
            if target is None or target.kind != kind:
                raise ValueError(translator("validation.access_source_invalid", row=row_number))
            changed_objects[ref] = target
            data = changed_data.setdefault(ref, _editable_data_copy(target.data))
            methods = data.get("access_methods")
            if not isinstance(methods, list):
                methods = []
                data["access_methods"] = methods
            if index > len(methods):
                raise ValueError(translator("validation.access_row_invalid", row=row_number))
            if index == len(methods):
                methods.append({})
            if not isinstance(methods[index], dict):
                methods[index] = {}
            method_payload = {
                **methods[index],
                "type": method_type,
                "endpoint": endpoint,
            }
            if auth_mode:
                method_payload["auth_mode"] = auth_mode
            else:
                method_payload.pop("auth_mode", None)
            methods[index] = method_payload
        payloads: list[CatalogObjectIn] = []
        for ref, data in changed_data.items():
            _reject_secret_shaped_form_data(data)
            target = changed_objects[ref]
            payloads.append(
                CatalogObjectIn(
                    id=target.id,
                    kind=target.kind,
                    label=target.label,
                    status=target.status,
                    summary=target.summary,
                    data=data,
                )
            )
    except (ValidationError, ValueError) as exc:
        return _detail_form_error_response(
            request,
            session,
            object_id,
            error=_safe_error_message(exc),
            edit_section="access",
            form_rows={"access_methods": submitted_rows},
        )
    if len(payloads) > 1:
        raise HTTPException(
            status_code=409,
            detail="One object may be changed per command",
        )
    if payloads:
        execute_ui_command(
            session,
            context,
            lambda: update_catalog_object(
                session,
                context,
                object_id=object_id,
                payload=payloads[0],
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
):
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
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
    return RedirectResponse(url="/", status_code=303)


def _detail_form_error_response(
    request: Request,
    session: Session,
    object_id: str,
    *,
    error: str,
    edit_section: str,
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
        form_rows=form_rows,
        status_code=status_code,
    )


def _grant_error_message(request: Request, exc: HTTPException) -> str:
    """Localize a structured grant-command reason; other errors keep their detail.

    The reason is the same stable ``error_code`` REST and MCP publish, so the
    browser, API, and agent surfaces stay semantically identical.
    """
    code = getattr(exc, "error_code", None)
    if code is None:
        return str(exc.detail)
    translate = translation_context(request)["t"]
    key = f"grant.error.{code}"
    message = translate(key)
    return str(exc.detail) if message == key else message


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
    form.update(
        {
            field_name: ""
            for field_name in (
                "decision_status",
                *DECISION_TEXT_FIELDS,
                *DECISION_TIMESTAMP_FIELDS,
                *DECISION_TEXT_LIST_FIELDS,
                *DECISION_REFERENCE_LIST_FIELDS,
                "superseded_by",
            )
        }
    )
    form["decision_docs"] = [
        {"source_type": "original", "title": "", "url": "", "published_at": ""}
    ]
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


def _concealed_decision_references(
    data: Mapping[str, Any],
    access: ReadAccess,
) -> dict[str, list[str]]:
    concealed: dict[str, list[str]] = {}
    for field_name in DECISION_REFERENCE_LIST_FIELDS:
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


def _reject_secret_shaped_form_data(data: object) -> None:
    violations = find_secret_violations(data)
    if violations:
        raise ValueError("; ".join(violations))


def _safe_error_message(exc: Exception) -> str:
    if isinstance(exc, json.JSONDecodeError):
        return f"data_json is not valid JSON: {exc.msg}"
    if isinstance(exc, ValidationError):
        return "Invalid catalog object payload."
    if isinstance(exc, ValueError):
        return str(exc)
    return "Invalid catalog object payload."


def _decision_form_error(request: Request, exc: Exception) -> str:
    translator = translation_context(request)["t"]
    if isinstance(exc, DecisionIntegrityError):
        return translator("decision.validation.supersession")
    match = re.search(r"data\.([a-z_]+)", str(exc))
    field_name = match.group(1) if match is not None else "decision_status"
    field_label = translator(f"decision.field.{field_name}.label")
    if field_label == f"decision.field.{field_name}.label":
        field_label = translator("decision.panel.title")
    return translator("decision.validation.field", field=field_label)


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
