from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.api.errors import request_correlation_id
from blockwart.db.session import DatabaseTransactionError, transaction
from blockwart.domain.auth import (
    REFERENCE_CONTENT_ROLES,
    CatalogRole,
    GrantScope,
    Permission,
    PlatformRole,
    PrincipalType,
    Role,
    permissions_for_role,
)
from blockwart.domain.timestamps import format_rfc3339_utc
from blockwart.models import CatalogObject
from blockwart.schemas.admin import (
    SERVICE_TOKEN_MAX_TTL_SECONDS,
    SERVICE_TOKEN_MIN_TTL_SECONDS,
)
from blockwart.services.commands import (
    CommandAuthorizationDenied,
    CommandConflict,
    CommandNotFound,
    WriteContext,
    revision_etag,
)
from blockwart.services.grant_management import (
    actor_can_manage_owner_grants,
    preview_grant_scope,
)
from blockwart.services.grant_reach import RESPONSIBILITY_KINDS
from blockwart.services.identity import IdentityError, utc_now
from blockwart.services.ownership import object_owner_coverage
from blockwart.services.pagination import InvalidCursor
from blockwart.services.policy import EffectiveGrant, _add_responsibility_reference_metadata
from blockwart.services.principal_management import (
    CatalogOwnerDenied,
    ManagedPrincipalConflict,
    ManagedPrincipalNotFound,
    ManagedPrincipalPreconditionFailed,
    ManagedPrincipalPreconditionRequired,
    PlatformAdminDenied,
    PlatformAdminReauthenticationDenied,
    PrincipalAdminDetail,
    PrincipalTokenView,
    create_managed_principal,
    create_managed_principal_grant,
    issue_managed_service_token,
    query_principal_detail,
    query_principal_page,
    query_principals,
    reauthenticate_platform_admin,
    record_catalog_owner_denial,
    record_failed_platform_admin_reauthentication,
    reset_managed_human_password,
    revoke_managed_principal_grant,
    revoke_managed_service_token,
    set_managed_catalog_role,
    set_managed_project_creator,
    update_managed_principal,
    update_managed_principal_grant,
)
from blockwart.services.read_access import read_access_for_principal
from blockwart.ui.form_errors import FormRoute, form_error
from blockwart.ui.i18n import translation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
    read_access_from_request,
    require_browser_read_access,
    require_browser_write_csrf,
)
from blockwart.ui.write_commands import execute_ui_command, ui_write_context

router = APIRouter(
    route_class=FormRoute,
    prefix="/admin/principals",
    tags=["ui"],
    include_in_schema=False,
    dependencies=[Depends(require_browser_read_access)],
)


@router.get("", response_class=HTMLResponse)
def principal_list_page(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    q: str = "",
    principal_type: str = "",
    active: str = "",
    limit: int = 100,
    cursor: str | None = None,
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        resolved_type = PrincipalType(principal_type) if principal_type else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid principal type") from exc
    if active not in {"", "active", "inactive"}:
        raise HTTPException(status_code=422, detail="Invalid active filter")
    resolved_active = {"active": True, "inactive": False}.get(active)
    if limit < 1 or limit > 100 or (cursor is not None and len(cursor) > 2048):
        raise HTTPException(status_code=422, detail="Invalid principal page")
    try:
        page = _execute_admin_ui(
            session,
            lambda: query_principal_page(
                session,
                access,
                query=q,
                principal_type=resolved_type,
                active=resolved_active,
                limit=limit,
                cursor=cursor,
            ),
            write=False,
        )
    except InvalidCursor as exc:
        raise HTTPException(status_code=400, detail="Invalid cursor") from exc
    next_url = None
    if page.next_cursor is not None:
        params = {
            "q": q,
            "principal_type": principal_type,
            "active": active,
            "limit": limit,
            "cursor": page.next_cursor,
        }
        next_url = f"/admin/principals?{urlencode(params)}"
    return templates.TemplateResponse(
        request,
        "principals.html",
        context={
            "title": "Blockwart · Principals",
            "items": page.items,
            "q": q,
            "principal_type_filter": principal_type,
            "active_filter": active,
            "next_url": next_url,
            "principal_types": tuple(PrincipalType),
            "platform_roles": tuple(PlatformRole),
            "catalog_roles": tuple(CatalogRole),
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **translation_context(request),
        },
    )


@router.post("", response_class=HTMLResponse, dependencies=[Depends(require_browser_write_csrf)])
def create_principal_from_ui(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    principal_type: Annotated[str, Form(max_length=32)],
    login: Annotated[str, Form(max_length=128)],
    display_name: Annotated[str, Form(max_length=255)],
    initial_password: Annotated[str, Form(max_length=1024)] = "",
    platform_role: Annotated[str, Form(max_length=32)] = "",
    current_admin_password: Annotated[str, Form(max_length=1024)] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        with transaction(session):
            reauthenticate_platform_admin(
                session,
                access,
                password=current_admin_password,
                channel="ui",
                request_id=request_correlation_id(request),
            )
            result = create_managed_principal(
                session,
                access,
                principal_type=PrincipalType(principal_type),
                login=login,
                display_name=display_name,
                password=initial_password or None,
                platform_role=PlatformRole(platform_role) if platform_role else None,
                channel="ui",
                request_id=request_correlation_id(request),
            )
    except PlatformAdminReauthenticationDenied as exc:
        with transaction(session):
            record_failed_platform_admin_reauthentication(session, exc)
        return _principal_list_error(
            request,
            session,
            error=translation_context(request)["t"]("validation.admin_denied"),
            status_code=403,
        )
    except (IdentityError, ValueError, ManagedPrincipalConflict, PlatformAdminDenied) as exc:
        return _principal_list_error(
            request, session, error=form_error(request, exc, fallback="validation.invalid")
        )
    return RedirectResponse(
        url=f"/admin/principals/{result.principal.id}",
        status_code=303,
    )


@router.get("/{principal_id}", response_class=HTMLResponse)
def principal_detail_page(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse:
    return _render_principal_detail(request, session, principal_id)


@router.post(
    "/{principal_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_principal_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    display_name: Annotated[str, Form(max_length=255)],
    active: Annotated[Literal["active", "inactive"], Form()],
    # A required bounded sequence preserves an explicit blank while rejecting omission/repetition.
    platform_role_values: Annotated[
        list[Literal["", "admin"]],
        Form(alias="platform_role", min_length=1, max_length=1),
    ],
    if_match: Annotated[str, Form()] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    platform_role = platform_role_values[0]
    try:
        result = _execute_admin_ui(
            session,
            lambda: update_managed_principal(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                display_name=display_name,
                active=active == "active",
                platform_role=PlatformRole(platform_role) if platform_role else None,
                channel="ui",
                request_id=request_correlation_id(request),
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    if result.principal.id == access.principal.id and result.principal.platform_role is None:
        return RedirectResponse(url="/settings", status_code=303)
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


@router.post(
    "/{principal_id}/password",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def reset_principal_password_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    new_password: Annotated[str, Form(max_length=1024)],
    current_admin_password: Annotated[str, Form(max_length=1024)],
    if_match: Annotated[str, Form()],
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        _execute_admin_ui(
            session,
            lambda: reset_managed_human_password(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                new_password=new_password,
                actor_password=current_admin_password,
                channel="ui",
                request_id=request_correlation_id(request),
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


@router.post(
    "/{principal_id}/catalog-role",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def set_principal_catalog_role_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    current_admin_password: Annotated[str, Form(max_length=1024)],
    if_match: Annotated[str, Form()],
    catalog_role: Annotated[str, Form(max_length=32)] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        role = CatalogRole(catalog_role) if catalog_role else None
    except ValueError:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=translation_context(request)["t"]("admin.catalog_role.invalid"),
            status_code=422,
        )
    try:
        _execute_admin_ui(
            session,
            lambda: set_managed_catalog_role(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                catalog_role=role,
                actor_password=current_admin_password,
                channel="ui",
                request_id=request_correlation_id(request),
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


@router.post(
    "/{principal_id}/project-creator",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def set_principal_project_creator_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    current_admin_password: Annotated[str, Form(max_length=1024)],
    if_match: Annotated[str, Form()],
    project_creator: Annotated[Literal["0", "1"], Form()],
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        _execute_admin_ui(
            session,
            lambda: set_managed_project_creator(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                project_creator=project_creator == "1",
                actor_password=current_admin_password,
                channel="ui",
                request_id=request_correlation_id(request),
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


type RotationExpiry = Literal["keep", "none", "replace"]


def _rotation_target(
    request: Request, session: Session, principal_id: str, name: str
) -> tuple[PrincipalAdminDetail, PrincipalTokenView]:
    access = read_access_from_request(request)
    detail = _execute_admin_ui(
        session,
        lambda: query_principal_detail(session, access, principal_id=principal_id),
        write=False,
    )
    token = next((item for item in detail.service_tokens if item.name == name), None)
    if token is None:
        raise HTTPException(status_code=404, detail="Service token not found")
    return detail, token


def _rotation_deadline(
    token: PrincipalTokenView, expiry: RotationExpiry, expires_at: datetime | None
) -> datetime | None:
    if expiry == "replace":
        # datetime-local is explicitly labelled UTC. Only new deadlines have TTL bounds.
        if expires_at is None or expires_at.tzinfo is not None:
            raise ValueError
        seconds = (expires_at - utc_now()).total_seconds()
        if not SERVICE_TOKEN_MIN_TTL_SECONDS <= seconds <= SERVICE_TOKEN_MAX_TTL_SECONDS:
            raise ValueError
        return expires_at
    if expires_at is not None:
        raise ValueError
    if expiry == "keep" and token.expires_at is not None:
        # The admin projection is RFC 3339 UTC with microseconds; storage is naive UTC.
        return datetime.fromisoformat(token.expires_at).replace(tzinfo=None)
    return None


@router.post(
    "/{principal_id}/tokens/preview",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def preview_principal_token_rotation(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    name: Annotated[str, Form(max_length=128)],
    if_match: Annotated[str, Form()],
    audience: Annotated[Literal["api", "mcp"], Form()],
    expiry: Annotated[RotationExpiry, Form()],
    expires_at: Annotated[datetime | None, Form()] = None,
) -> HTMLResponse:
    detail, token = _rotation_target(request, session, principal_id, name)
    if detail.principal.etag != if_match:
        return _render_principal_detail(
            request, session, principal_id, status_code=412,
            error=translation_context(request)["t"]("validation.revision"),
        )
    try:
        deadline = _rotation_deadline(token, expiry, expires_at)
        if deadline is not None and deadline <= utc_now():
            raise ValueError
    except ValueError:
        return _render_principal_detail(
            request, session, principal_id, status_code=422,
            error=translation_context(request)["t"]("admin.token.invalid_expiry"),
        )
    return templates.TemplateResponse(
        request,
        "token_rotation.html",
        context={
            "principal": detail.principal,
            "token": token,
            "audience": audience,
            "expiry": expiry,
            "deadline": format_rfc3339_utc(deadline),
            "expires_at": expires_at,
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            "idempotency_key": f"ui-token-{uuid4()}",
            **translation_context(request),
        },
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post(
    "/{principal_id}/tokens",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def issue_principal_token_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    name: Annotated[str, Form(max_length=128)],
    current_admin_password: Annotated[str, Form(max_length=1024)],
    if_match: Annotated[str, Form()],
    idempotency_key: Annotated[str, Form(max_length=128)],
    rotate: Annotated[Literal["0", "1"], Form()],
    audience: Annotated[Literal["api", "mcp"] | None, Form()] = None,
    expiry: Annotated[RotationExpiry | None, Form()] = None,
    expires_at: Annotated[datetime | None, Form()] = None,
    expires_in_seconds: Annotated[
        int | None,
        Form(
            ge=SERVICE_TOKEN_MIN_TTL_SECONDS,
            le=SERVICE_TOKEN_MAX_TTL_SECONDS,
        ),
    ] = None,
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        if rotate == "1" and expires_in_seconds is None:
            # Never trust a hidden copy of the old expiry. The write below checks
            # the same principal revision and refuses stale confirmations.
            _, token = _rotation_target(request, session, principal_id, name)
            expires_at = _rotation_deadline(token, expiry or "keep", expires_at)
            request_expiry = expiry or "keep"
            if expiry == "replace" and expires_at is not None:
                request_expiry = expires_at.isoformat()
        else:
            if expiry is not None or expires_at is not None:
                raise ValueError
            if expires_in_seconds is not None:
                expires_at = utc_now() + timedelta(seconds=expires_in_seconds)
            request_expiry = f"ttl:{expires_in_seconds}" if expires_in_seconds else "none"
        result = _execute_admin_ui(
            session,
            lambda: issue_managed_service_token(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                name=name,
                audience=audience,
                expires_at=expires_at,
                actor_password=current_admin_password,
                channel="ui",
                request_id=request_correlation_id(request),
                rotate=rotate == "1",
                idempotency_key=idempotency_key,
                idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
                idempotency_request_expiry=request_expiry,
            ),
        )
    except (OverflowError, ValueError):
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=translation_context(request)["t"]("validation.token_expiry"),
            status_code=422,
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    response = _render_principal_detail(
        request,
        session,
        principal_id,
        one_time_token=(
            result.issued_token.value if result.issued_token is not None else None
        ),
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post(
    "/{principal_id}/tokens/revoke",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def revoke_principal_token_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    name: Annotated[str, Form(max_length=128)],
    if_match: Annotated[str, Form()],
) -> HTMLResponse:
    access = read_access_from_request(request)
    try:
        _execute_admin_ui(
            session,
            lambda: revoke_managed_service_token(
                session,
                access,
                principal_id=principal_id,
                expected_revision=if_match,
                name=name,
                channel="ui",
                request_id=request_correlation_id(request),
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


# Presets resolve to a single ordinary grant, never a new authority.
_GRANT_PRESETS = {
    "read_tree": (Role.VIEWER, GrantScope.SUBTREE),
    "rename": (Role.RENAMER, GrantScope.SELF),
}


def _preview_roles(
    session: Session,
    context: WriteContext,
    *,
    object_id: str,
    role: Role | str,
    scope: GrantScope | str,
    stored: bool = False,
) -> dict[str, Role]:
    """Project a single assignment, independent of whether the account is active."""
    try:
        preview = preview_grant_scope(session, context, object_id=object_id, role=role, scope=scope)
    except CommandConflict as exc:
        # Malformed legacy grants confer nothing but must remain removable.
        if stored and exc.code in {
            "invalid_reference_content_grant", "invalid_responsibility_grant",
        }:
            return {}
        raise
    assert preview.role is not None
    roles = {item.id: preview.role for item in preview.affected_objects}
    if preview.scope == GrantScope.RESPONSIBILITY:
        # Owner reach deliberately excludes credential references. Reuse the policy's
        # metadata projection with one prospective source, not a persisted grant.
        sources = [
            EffectiveGrant(0, preview.object_id, item.id, preview.role, preview.scope)
            for item in preview.affected_objects
        ]
        metadata = defaultdict(list)
        _add_responsibility_reference_metadata(session, sources, defaultdict(set), metadata)
        roles.update((key, grants[0].role) for key, grants in metadata.items())
    return roles


def _manageable_objects(session: Session, ids: frozenset[str]):
    return session.execute(
        select(CatalogObject.id, CatalogObject.kind, CatalogObject.label, CatalogObject.revision)
        .where(CatalogObject.id.in_(ids))
        .order_by(CatalogObject.kind, func.lower(CatalogObject.label), CatalogObject.id)
    ).all() if ids else []


@router.post(
    "/{principal_id}/grants/preview",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def preview_principal_grant(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    operation: Annotated[Literal["create", "update", "revoke"], Form()],
    object_id: Annotated[str, Form(max_length=128)],
    grant_id: Annotated[int | None, Form()] = None,
    if_match: Annotated[str, Form()] = "",
    role: Annotated[str, Form(max_length=32)] = "",
    scope: Annotated[str, Form(max_length=16)] = "",
    preset: Annotated[str, Form(max_length=32)] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    detail = _execute_admin_ui(
        session,
        lambda: query_principal_detail(session, access, principal_id=principal_id),
        write=False,
    )

    def error(status: int, key: str) -> HTMLResponse:
        return _render_principal_detail(
            request, session, principal_id, status_code=status,
            error=translation_context(request)["t"](key),
        )

    if not access.policy.can(Permission.MANAGE_ACCESS, object_id):
        return error(404, "validation.not_found")
    previous = None
    if operation != "create":
        previous = next((
            grant for grant in detail.direct_grants
            if grant.grant_id == grant_id and grant.object_id == object_id
        ), None)
        if previous is None:
            return error(404, "validation.not_found")

    # Pin the anchor before refreshing visibility and computing reach. The
    # request policy can predate a child already covered by this revision.
    anchor_revision = previous.object_revision if previous else session.scalar(
        select(CatalogObject.revision).where(CatalogObject.id == object_id)
    )
    access = read_access_for_principal(session, access.principal)
    request.state.read_access = access  # Error pages must use the same permissions.
    manageable = access.policy.authorized_ids(Permission.MANAGE_ACCESS)
    if anchor_revision is None or object_id not in manageable:
        return error(404, "validation.not_found")

    if previous:
        if if_match != previous.object_etag:
            return error(412, "validation.object_revision")
    elif not detail.principal.active:
        return error(409, "validation.inactive")

    if preset:
        if operation != "create" or preset not in _GRANT_PRESETS:
            return error(422, "validation.grant")
        role, scope = _GRANT_PRESETS[preset]
    if operation == "revoke":
        role = scope = ""
    context = ui_write_context(request, access)
    if role == Role.OWNER or (previous and previous.role == Role.OWNER):
        if not actor_can_manage_owner_grants(context, object_id=object_id):
            return error(403, "grant.error.owner_required_to_manage_owner_grants")
        if object_owner_coverage(session, object_id, lock=False).ownerless:
            return error(403, "grant.error.object_has_no_owner_use_adoption_flow")

    # Effective access is empty for inactive accounts. Compare assignments instead,
    # including the reach that would return on reactivation.
    before, after = {}, {}
    try:
        if previous:
            before = _preview_roles(
                session, context, object_id=object_id,
                role=previous.role, scope=previous.scope, stored=True,
            )
        if operation != "revoke":
            after = _preview_roles(
                session, context, object_id=object_id, role=role, scope=scope,
            )
    except (ValueError, CommandConflict):
        return error(422, "validation.grant")
    except CommandAuthorizationDenied:
        return error(403, "validation.denied")
    except CommandNotFound:
        return error(404, "validation.not_found")

    # Never render an unfiltered preview, even a total or an omitted count.
    visible = manageable.intersection({object_id} | before.keys() | after.keys())
    objects = _manageable_objects(session, visible)
    anchor = next((item for item in objects if item.id == object_id), None)
    if anchor is None:
        return error(404, "validation.not_found")
    if anchor.revision != anchor_revision:
        return error(412, "validation.object_revision")
    return templates.TemplateResponse(
        request,
        "principal_grant_preview.html",
        context={
            "principal": detail.principal,
            "global_authorities": detail.global_authorities,
            "anchor": anchor,
            "etag": revision_etag(anchor_revision),
            "previous": previous,
            "operation": operation,
            "role": role,
            "scope": scope,
            "reach": [(item, before.get(item.id), after.get(item.id)) for item in objects],
            "permissions": {
                r: tuple(p for p in Permission if p in permissions_for_role(r)) for r in Role
            },
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **translation_context(request),
        },
        headers={"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post(
    "/{principal_id}/grants",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def create_principal_grant_from_ui(
    request: Request,
    principal_id: str,
    session: Annotated[Session, Depends(get_session)],
    object_id: Annotated[str, Form(max_length=128)],
    role: Annotated[str, Form(max_length=32)],
    scope: Annotated[str, Form(max_length=16)],
    if_match: Annotated[str, Form()],
    # Creation always requires an active account, including direct submissions.
    principal_state: Annotated[Literal["active"], Form()] = "active",
) -> HTMLResponse:
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    try:
        _execute_admin_ui(session, lambda: query_principals(session, access), write=False)
        execute_ui_command(
            session,
            context,
            lambda: create_managed_principal_grant(
                session,
                context,
                principal_id=principal_id,
                object_id=object_id,
                role=Role(role),
                scope=GrantScope(scope),
                expected_revision=if_match,
                expected_principal_state=principal_state,
            ),
        )
    except (HTTPException, ValueError) as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


@router.post(
    "/{principal_id}/grants/{grant_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def update_principal_grant_from_ui(
    request: Request,
    principal_id: str,
    grant_id: int,
    session: Annotated[Session, Depends(get_session)],
    object_id: Annotated[str, Form(max_length=128)],
    role: Annotated[str, Form(max_length=32)],
    scope: Annotated[str, Form(max_length=16)],
    if_match: Annotated[str, Form()],
    principal_state: Annotated[str, Form(max_length=8)] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    try:
        _execute_admin_ui(session, lambda: query_principals(session, access), write=False)
        execute_ui_command(
            session,
            context,
            lambda: update_managed_principal_grant(
                session,
                context,
                principal_id=principal_id,
                object_id=object_id,
                grant_id=grant_id,
                role=Role(role),
                scope=GrantScope(scope),
                expected_revision=if_match,
                expected_principal_state=principal_state,
            ),
        )
    except (HTTPException, ValueError) as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.grant"),
            status_code=exc.status_code if isinstance(exc, HTTPException) else 422,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


@router.post(
    "/{principal_id}/grants/{grant_id}/revoke",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def revoke_principal_grant_from_ui(
    request: Request,
    principal_id: str,
    grant_id: int,
    session: Annotated[Session, Depends(get_session)],
    object_id: Annotated[str, Form(max_length=128)],
    if_match: Annotated[str, Form()],
    principal_state: Annotated[str, Form(max_length=8)] = "",
) -> HTMLResponse:
    access = read_access_from_request(request)
    context = ui_write_context(request, access)
    try:
        _execute_admin_ui(session, lambda: query_principals(session, access), write=False)
        execute_ui_command(
            session,
            context,
            lambda: revoke_managed_principal_grant(
                session,
                context,
                principal_id=principal_id,
                object_id=object_id,
                grant_id=grant_id,
                expected_revision=if_match,
                expected_principal_state=principal_state,
            ),
        )
    except HTTPException as exc:
        return _render_principal_detail(
            request,
            session,
            principal_id,
            error=form_error(request, exc, fallback="validation.invalid"),
            status_code=exc.status_code,
        )
    return RedirectResponse(url=f"/admin/principals/{principal_id}", status_code=303)


def _render_principal_detail(
    request: Request,
    session: Session,
    principal_id: str,
    *,
    error: str | None = None,
    one_time_token: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    access = read_access_from_request(request)
    detail = _execute_admin_ui(
        session,
        lambda: query_principal_detail(session, access, principal_id=principal_id),
        write=False,
    )
    manageable_ids = access.policy.authorized_ids(Permission.MANAGE_ACCESS)
    manageable_objects = _manageable_objects(session, manageable_ids)
    context = ui_write_context(request, access)
    owner_targets = {
        key for key in manageable_ids if actor_can_manage_owner_grants(context, object_id=key)
    }
    response = templates.TemplateResponse(
        request,
        "principal_detail.html",
        context={
            "title": f"Blockwart · {detail.principal.login}",
            "detail": detail,
            "manageable_objects": manageable_objects,
            "roles": tuple(Role),
            "scopes": tuple(GrantScope),
            "presets": _GRANT_PRESETS,
            "owner_targets": owner_targets,
            "reference_roles": REFERENCE_CONTENT_ROLES,
            "responsibility_kinds": RESPONSIBILITY_KINDS,
            "has_reference": any(o.kind == "credential_reference" for o in manageable_objects),
            "has_responsibility": any(
                o.id in owner_targets and o.kind in RESPONSIBILITY_KINDS
                for o in manageable_objects
            ),
            "platform_roles": tuple(PlatformRole),
            "catalog_roles": tuple(CatalogRole),
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            "idempotency_key": f"ui-token-{uuid4()}",
            "error": error,
            "one_time_token": one_time_token,
            **translation_context(request),
        },
        status_code=status_code,
    )
    response.headers["ETag"] = detail.principal.etag
    return response


def _principal_list_error(
    request: Request,
    session: Session,
    *,
    error: str,
    status_code: int = 422,
) -> HTMLResponse:
    access = read_access_from_request(request)
    items = _execute_admin_ui(
        session,
        lambda: query_principals(session, access),
        write=False,
    )
    return templates.TemplateResponse(
        request,
        "principals.html",
        context={
            "title": "Blockwart · Principals",
            "items": items,
            "q": "",
            "principal_type_filter": "",
            "active_filter": "",
            "next_url": None,
            "principal_types": tuple(PrincipalType),
            "platform_roles": tuple(PlatformRole),
            "catalog_roles": tuple(CatalogRole),
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            "error": error,
            **translation_context(request),
        },
        status_code=status_code,
    )


def _execute_admin_ui[T](
    session: Session,
    command: Callable[[], T],
    *,
    write: bool = True,
) -> T:
    try:
        if not write:
            return command()
        with transaction(session):
            return command()
    except PlatformAdminReauthenticationDenied as exc:
        with transaction(session):
            record_failed_platform_admin_reauthentication(session, exc)
        raise HTTPException(status_code=403, detail="Platform admin permission denied") from exc
    except PlatformAdminDenied as exc:
        raise HTTPException(status_code=403, detail="Platform admin permission denied") from exc
    except CatalogOwnerDenied as exc:
        with transaction(session):
            record_catalog_owner_denial(session, exc)
        raise HTTPException(
            status_code=403,
            detail=(
                "Catalog owner administration requires dual "
                "platform-admin and catalog-owner role"
            ),
        ) from exc
    except ManagedPrincipalNotFound as exc:
        raise HTTPException(status_code=404, detail="Principal not found") from exc
    except ManagedPrincipalPreconditionRequired as exc:
        raise HTTPException(status_code=428, detail=str(exc)) from exc
    except ManagedPrincipalPreconditionFailed as exc:
        raise HTTPException(status_code=412, detail=str(exc)) from exc
    except (ManagedPrincipalConflict, IdentityError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DatabaseTransactionError as exc:
        cause = str(exc.__cause__ or "")
        if "last active platform admin" in cause:
            raise HTTPException(
                status_code=409,
                detail="at least one active platform admin is required",
            ) from exc
        if "last active catalog owner" in cause:
            raise HTTPException(
                status_code=409,
                detail="at least one active catalog owner is required",
            ) from exc
        raise
