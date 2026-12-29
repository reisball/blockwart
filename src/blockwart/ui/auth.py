from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.api.errors import request_correlation_id
from blockwart.config import Settings
from blockwart.db.session import transaction
from blockwart.services.identity import (
    BROWSER_SESSION_MODE_REMEMBER,
    MAX_PASSWORD_BYTES,
    MIN_PASSWORD_LENGTH,
    IdentityError,
    authenticate_browser_session,
    authenticate_password,
    browser_session_mode,
    consume_login_challenge,
    issue_browser_session,
    issue_login_challenge,
    prune_security_events,
    record_security_event,
    revoke_browser_session,
    verify_browser_csrf,
)
from blockwart.services.login_protection import LoginProtector
from blockwart.services.principal_management import (
    PrincipalManagementError,
    can_change_own_password,
    change_own_password,
)
from blockwart.services.token_failure_buckets import resolve_service_token_source
from blockwart.ui.form_errors import FormRoute, form_error
from blockwart.ui.i18n import translation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
    AUTH_SESSION_COOKIE_NAME,
    LOGIN_CHALLENGE_COOKIE_NAME,
    read_access_from_request,
    require_browser_write_csrf,
)

router = APIRouter(prefix="/auth", tags=["ui"], include_in_schema=False)

# Mounted under the authenticated UI router, not the public sign-in routes.
password_router = APIRouter(prefix="/settings", route_class=FormRoute)

REMEMBER_FORM_FIELD = "remember"
REMEMBER_FORM_VALUE = "on"


async def _remember_session_requested(request: Request) -> bool:
    values = (await request.form()).getlist(REMEMBER_FORM_FIELD)
    return values == [REMEMBER_FORM_VALUE]


@router.get("", response_class=HTMLResponse)
def auth_page(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse:
    settings = _settings(request)
    session_value = request.cookies.get(AUTH_SESSION_COOKIE_NAME)
    principal = authenticate_browser_session(
        session,
        value=session_value,
    )
    csrf_cookie = request.cookies.get(AUTH_CSRF_COOKIE_NAME)
    csrf_valid = (
        verify_browser_csrf(
            session,
            session_value=session_value,
            csrf_token=csrf_cookie,
        )
        if principal is not None
        else None
    )
    if principal is not None and csrf_valid is not None:
        return _auth_response(
            request,
            principal=principal,
            csrf_token=csrf_cookie,
        )

    protector = _login_protector(request)
    if not protector.allow_challenge(source=_request_source(request)):
        return _rate_limited_response(request, settings=settings)
    with transaction(session):
        if protector.security_event_prune_due():
            prune_security_events(
                session,
                retention_days=settings.auth_security_event_retention_days,
                max_rows=settings.auth_security_event_max_rows,
            )
        challenge = issue_login_challenge(
            session,
            ttl_seconds=settings.auth_login_challenge_ttl_seconds,
        )
    response = _auth_response(
        request,
        login_challenge=challenge.value,
    )
    _set_login_challenge_cookie(
        response,
        settings=settings,
        value=challenge.value,
    )
    if session_value is not None:
        _delete_identity_cookies(response, settings=settings)
    return response


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    remember: Annotated[bool, Depends(_remember_session_requested)],
    login: Annotated[str, Form(max_length=128)],
    password: Annotated[str, Form(max_length=1024)],
    login_challenge: Annotated[str, Form(max_length=512)],
    session: Annotated[Session, Depends(get_session)],
):
    settings = _settings(request)
    protector = _login_protector(request)
    source = _request_source(request)
    request_id = request_correlation_id(request)
    challenge_cookie = request.cookies.get(LOGIN_CHALLENGE_COOKIE_NAME)
    with protector.acquire_password_attempt(source=source, login=login) as attempt:
        if not attempt.allowed:
            return _password_attempt_denied(request, session, event_due=attempt.event_due)

        with transaction(session):
            challenge_valid = consume_login_challenge(
                session,
                cookie_value=challenge_cookie,
                form_value=login_challenge,
            )
            if not challenge_valid:
                record_security_event(
                    session,
                    event_type="login_csrf",
                    outcome="denied",
                    channel="ui",
                    request_id=request_id,
                    details={"reason": "invalid_challenge"},
                )
                replacement = (
                    issue_login_challenge(
                        session,
                        ttl_seconds=settings.auth_login_challenge_ttl_seconds,
                    )
                    if protector.allow_challenge(source=source)
                    else None
                )
                principal = None
                issued_session = None

        if challenge_valid:
            with transaction(session):
                principal = authenticate_password(
                    session,
                    login=login,
                    password=password,
                    for_browser_session=True,
                    channel="ui",
                    request_id=request_id,
                )
                replacement = (
                    issue_login_challenge(
                        session,
                        ttl_seconds=settings.auth_login_challenge_ttl_seconds,
                    )
                    if (
                        principal is None
                        and protector.allow_challenge(source=source)
                    )
                    else None
                )
                issued_session = (
                    issue_browser_session(
                        session,
                        principal_id=principal.id,
                        ttl_seconds=(
                            settings.auth_remember_session_ttl_seconds
                            if remember
                            else settings.auth_session_ttl_seconds
                        ),
                        remember=remember,
                        channel="ui",
                        request_id=request_id,
                    )
                    if principal is not None
                    else None
                )

    if issued_session is not None:
        response = RedirectResponse(url="/", status_code=303)
        max_age = (
            issued_session.ttl_seconds
            if issued_session.mode == BROWSER_SESSION_MODE_REMEMBER
            else None
        )
        response.set_cookie(
            key=AUTH_SESSION_COOKIE_NAME,
            value=issued_session.value,
            max_age=max_age,
            httponly=True,
            secure=True,
            samesite="strict",
            path="/",
        )
        response.set_cookie(
            key=AUTH_CSRF_COOKIE_NAME,
            value=issued_session.csrf_token,
            max_age=max_age,
            httponly=True,
            secure=True,
            samesite="strict",
            path="/",
        )
        response.delete_cookie(
            key=LOGIN_CHALLENGE_COOKIE_NAME,
            path="/auth",
            httponly=True,
            secure=True,
            samesite="strict",
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    if replacement is None:
        return _rate_limited_response(request, settings=settings)
    i18n = translation_context(request)
    response = _auth_response(
        request,
        login_challenge=replacement.value,
        error=(
            i18n["t"]("auth.csrf_failed")
            if not challenge_valid
            else i18n["t"]("auth.login_failed")
        ),
        status_code=403 if not challenge_valid else 401,
    )
    _set_login_challenge_cookie(
        response,
        settings=settings,
        value=replacement.value,
    )
    return response


@router.post("/logout")
def logout(
    request: Request,
    csrf_token: Annotated[str, Form(max_length=256)],
    session: Annotated[Session, Depends(get_session)],
) -> RedirectResponse:
    settings = _settings(request)
    request_id = request_correlation_id(request)
    session_value = request.cookies.get(AUTH_SESSION_COOKIE_NAME)
    csrf_cookie = request.cookies.get(AUTH_CSRF_COOKIE_NAME)
    csrf_matches_cookie = (
        csrf_cookie is not None
        and csrf_cookie != ""
        and hmac.compare_digest(csrf_cookie, csrf_token)
    )
    with transaction(session):
        principal = (
            verify_browser_csrf(
                session,
                session_value=session_value,
                csrf_token=csrf_token,
            )
            if csrf_matches_cookie
            else None
        )
        if principal is None:
            record_security_event(
                session,
                event_type="browser_logout_csrf",
                outcome="denied",
                channel="ui",
                request_id=request_id,
                details={"reason": "invalid_csrf"},
            )
        else:
            mode = browser_session_mode(session, value=session_value)
            revoke_browser_session(
                session,
                value=session_value,
                channel="ui",
                request_id=request_id,
                reason="logout",
            )
            record_security_event(
                session,
                event_type="browser_logout",
                outcome="success",
                channel="ui",
                principal_id=principal.id,
                request_id=request_id,
                details={"session_mode": mode},
            )
    if principal is None:
        raise HTTPException(status_code=403, detail="CSRF validation failed")
    response = RedirectResponse(url="/", status_code=303)
    _delete_identity_cookies(response, settings=settings)
    response.headers["Cache-Control"] = "no-store"
    return response


def _password_form(
    request: Request,
    session: Session,
    *,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    i18n = translation_context(request)
    access = read_access_from_request(request)
    if not can_change_own_password(session, access):
        raise HTTPException(403, i18n["t"]("settings.password.unavailable"))
    return templates.TemplateResponse(
        request,
        "change_password.html",
        context={
            "login": access.principal.login,
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            "minimum": MIN_PASSWORD_LENGTH,
            "maximum": MAX_PASSWORD_BYTES,
            "error": error,
            **i18n,
        },
        status_code=status_code,
    )


@password_router.get("/password", response_class=HTMLResponse)
def password_page(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> HTMLResponse:
    return _password_form(request, session)


@password_router.post(
    "/password",
    response_class=HTMLResponse,
    dependencies=[Depends(require_browser_write_csrf)],
)
def change_password_from_ui(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    current_password: Annotated[str, Form(max_length=MAX_PASSWORD_BYTES)],
    new_password: Annotated[str, Form(max_length=MAX_PASSWORD_BYTES)],
):
    access = read_access_from_request(request)
    translate = translation_context(request)["t"]
    settings = _settings(request)
    with _login_protector(request).acquire_password_attempt(
        source=_request_source(request), login=access.principal.login
    ) as attempt:
        if not attempt.allowed:
            return _password_attempt_denied(request, session, event_due=attempt.event_due)
        try:
            with transaction(session):
                changed = change_own_password(
                    session,
                    access,
                    current_password=current_password,
                    new_password=new_password,
                    request_id=request_correlation_id(request),
                )
        except IdentityError as exc:
            error = form_error(request, exc, fallback="validation.invalid")
            return _password_form(request, session, error=error, status_code=422)
        except PrincipalManagementError:
            return _password_form(
                request, session, error=translate("validation.revision"), status_code=412
            )
    if not changed:
        return _password_form(
            request, session, error=translate("settings.password.incorrect"), status_code=403
        )
    response = RedirectResponse(url="/auth?notice=password-changed", status_code=303)
    _delete_identity_cookies(response, settings=settings)
    return response


def _auth_response(
    request: Request,
    *,
    principal=None,
    csrf_token: str | None = None,
    login_challenge: str | None = None,
    error: str | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    i18n = translation_context(request, language_path=request.url_for("auth_page").path)
    response = templates.TemplateResponse(
        request,
        "auth.html",
        context={
            "title": i18n["t"]("auth.title"),
            "principal": principal,
            "csrf_token": csrf_token,
            "login_challenge": login_challenge,
            "error": error,
            **i18n,
        },
        status_code=status_code,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


def _password_attempt_denied(
    request: Request,
    session: Session,
    *,
    event_due: bool,
) -> HTMLResponse:
    if event_due:
        with transaction(session):
            record_security_event(
                session,
                event_type="password_authentication_throttled",
                outcome="denied",
                channel="ui",
                request_id=request_correlation_id(request),
                details={"reason": "rate_limited"},
            )
    return _rate_limited_response(request, settings=_settings(request))


def _rate_limited_response(
    request: Request,
    *,
    settings: Settings,
) -> HTMLResponse:
    i18n = translation_context(request)
    response = _auth_response(
        request,
        error=i18n["t"]("auth.rate_limited"),
        status_code=429,
    )
    response.headers["Retry-After"] = str(settings.auth_login_rate_window_seconds)
    return response


def _set_login_challenge_cookie(
    response: HTMLResponse,
    *,
    settings: Settings,
    value: str,
) -> None:
    response.set_cookie(
        key=LOGIN_CHALLENGE_COOKIE_NAME,
        value=value,
        max_age=settings.auth_login_challenge_ttl_seconds,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/auth",
    )


def _delete_identity_cookies(
    response,
    *,
    settings: Settings,
) -> None:
    for name in (AUTH_SESSION_COOKIE_NAME, AUTH_CSRF_COOKIE_NAME):
        response.delete_cookie(
            key=name,
            path="/",
            httponly=True,
            secure=True,
            samesite="strict",
        )


def _settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    if not isinstance(settings, Settings):
        raise RuntimeError("Blockwart settings are not initialized")
    return settings


def _login_protector(request: Request) -> LoginProtector:
    protector = getattr(request.app.state, "login_protector", None)
    if not isinstance(protector, LoginProtector):
        raise RuntimeError("Blockwart login protection is not initialized")
    return protector


def _request_source(request: Request) -> str:
    return resolve_service_token_source(
        direct_peer=request.client.host if request.client is not None else None,
        forwarded_for=request.headers.getlist("X-Forwarded-For"),
        trusted_proxy_cidrs=_settings(request).auth_trusted_proxy_cidrs,
    )
