"""On-demand research references, independent of ordinary workspace relations."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.db.session import read_only_transaction, transaction
from blockwart.schemas.research_links import LinkDirection, ResearchLinkIn
from blockwart.services.commands import CommandNotFound, CommandValidationFailed
from blockwart.services.pagination import InvalidCursor
from blockwart.services.research_links import (
    ResearchUpgradeRequired,
    list_research_links,
    save_research_link,
)
from blockwart.ui.forms import ParsedForm
from blockwart.ui.i18n import translation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import (
    AUTH_CSRF_COOKIE_NAME,
    read_access_from_request,
    require_browser_write_csrf,
)
from blockwart.ui.write_commands import execute_ui_command, ui_write_context

router = APIRouter(prefix="/projects/{object_id}/workspace/research-links")


@router.get("/{record_id}")
def research_links_ui(
    request: Request,
    object_id: str,
    record_id: str,
    session: Annotated[Session, Depends(get_session)],
    direction: LinkDirection = "incoming",
    version: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    translations = translation_context(request)
    try:
        page = list_research_links(
            session,
            read_access_from_request(request),
            object_id=object_id,
            record_id=record_id,
            direction=direction,
            version=version,
            cursor=cursor,
            limit=limit,
        )
    except ResearchUpgradeRequired as exc:
        raise HTTPException(409, translations["t"]("research.links.upgrade")) from exc
    except CommandNotFound as exc:
        raise HTTPException(404, "Resource not found") from exc
    except InvalidCursor as exc:
        raise HTTPException(400, translations["t"]("research.links.invalid_cursor")) from exc
    except CommandValidationFailed as exc:
        raise HTTPException(422, translations["t"]("research.links.invalid")) from exc
    return templates.TemplateResponse(
        request,
        "research_links.html",
        {
            "project_id": object_id,
            "record_id": record_id,
            "direction": direction,
            "version": version,
            "limit": limit,
            "page": page,
            **translations,
        },
    )


@router.post("", dependencies=[Depends(require_browser_write_csrf)])
def save_research_link_ui(
    request: Request,
    form: ParsedForm,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
):
    context = ui_write_context(request, read_access_from_request(request))
    translations = translation_context(request)
    try:
        action = form["action"]
        if action not in ("preview", "apply"):
            raise ValueError("Invalid action")
        payload = ResearchLinkIn(
            kind="research_link",
            relation=form["relation"],
            source_project_id=form["source_project_id"],
            source_record_id=form["source_record_id"],
            source_version=int(str(form["source_version"])),
            home_record_id=form.get("home_record_id"),
            new_task_title=form.get("new_task_title"),
            preview=action == "preview",
        )
        etag = str(form["if_match"])
        key = str(form["idempotency_key"])
        if not key.strip():
            raise ValueError("Missing idempotency key")
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, translations["t"]("research.links.invalid")) from exc

    def command():
        with read_only_transaction(session) if payload.preview else transaction(session):
            return save_research_link(
                session,
                context,
                object_id=object_id,
                payload=payload,
                expected_revision=etag,
                idempotency_key=key,
                idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
            )

    try:
        result = execute_ui_command(session, context, command, owns_transactions=True)
    except CommandValidationFailed as exc:
        raise HTTPException(422, translations["t"]("research.links.invalid")) from exc
    if not payload.preview:
        return RedirectResponse(
            f"/projects/{object_id}/workspace/research-links/"
            f"{result.home.record_id}?direction=outgoing",
            status_code=303,
        )
    return templates.TemplateResponse(
        request,
        "research_link_preview.html",
        {
            "project_id": object_id,
            "preview": result,
            "fields": payload.model_dump(exclude={"kind", "preview"}, exclude_none=True),
            "etag": etag,
            "idempotency_key": key,
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **translations,
        },
    )
