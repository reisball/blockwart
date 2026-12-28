"""On-demand research references, independent of ordinary workspace relations."""

import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.db.session import read_only_transaction, transaction
from blockwart.domain.auth import Permission
from blockwart.domain.project_research import read_page
from blockwart.schemas.research_links import CitationVersions, LinkDirection, ResearchLinkIn
from blockwart.services.commands import CommandNotFound, CommandValidationFailed, revision_etag
from blockwart.services.pagination import InvalidCursor
from blockwart.services.project_workspace import read_project, record_history
from blockwart.services.read_access import read_access_for_principal
from blockwart.services.research_links import (
    ResearchUpgradeRequired,
    list_research_links,
    research_destination_tag,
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


@router.get("")
def pending_citations_ui(
    request: Request,
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    return _links_page(request, object_id, session, None, "outgoing", None, cursor, limit)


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
    return _links_page(request, object_id, session, record_id, direction, version, cursor, limit)


def _links_page(request, object_id, session, record_id, direction, version, cursor, limit):
    translations = translation_context(request)
    access = read_access_from_request(request)
    try:
        project = read_project(session, access, object_id)
        page = list_research_links(
            session,
            access,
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
            "can_review": direction == "outgoing"
            and access.policy.can(Permission.WRITE, object_id),
            "etag": revision_etag(project.revision),
            "destination_tag": research_destination_tag(project),
            "idempotency_key": f"ui-review-{uuid4().hex}",
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **translations,
        },
    )


_SOURCE_FIELDS = ("source_project_id", "source_record_id", "source_version")
_REFERENCE = re.compile(
    r"/projects/([a-z0-9_-]{1,255})/workspace/record/([0-9a-f-]{36})\?version=([1-9][0-9]{0,9})"
)


def _source_fields(form, reference):
    """Resolve only a local inspection path. Never fetch a pasted URL."""
    if reference:
        match = _REFERENCE.fullmatch(reference)
        if not match or any(form.get(key) for key in _SOURCE_FIELDS):
            raise ValueError("Choose one source")
        project, record, version = match.groups()
    else:
        project, record, version = (form[key] for key in _SOURCE_FIELDS)
    return {
        "source_project_id": project,
        "source_record_id": record,
        "source_version": int(str(version)),
    }


def _inspect_versions(session, access, endpoint, previous):
    """Read only the exact preview versions through the authorized history projection."""
    versions = {endpoint.version, endpoint.current_version}
    if previous is not None:
        versions.add(previous)
    views = []
    for number in sorted(versions):
        history = record_history(
            session, access, object_id=endpoint.project_id, record_id=endpoint.record_id,
            version_number=number,
        )
        if not history.items:
            raise CommandNotFound("Record version not found")
        pinned = history.items[0]
        research = read_page(pinned.data)
        views.append((pinned, research.model_dump() if research else None))
    return views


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
        reference = str(form.get("source_reference", "")).strip()
        payload = ResearchLinkIn(
            kind="research_link",
            relation=form["relation"],
            **_source_fields(form, reference),
            home_record_id=form.get("home_record_id"),
            new_task_title=form.get("new_task_title"),
            preview=action == "preview",
        )
        # A historical pin may deliberately differ from the current revision in the preview.
        expected_source_version = None
        if not payload.preview:
            expected_source_version = int(
                str(form.get("source_current_version", payload.source_version))
            )
        supersedes = None
        if "supersedes_home_version" in form or "supersedes_source_version" in form:
            supersedes = CitationVersions(
                home_version=form["supersedes_home_version"],
                source_version=form["supersedes_source_version"],
            )
        etag = str(form["if_match"])
        destination_tag = str(form.get("destination_tag", ""))
        key = str(form["idempotency_key"])
        if not key.strip():
            raise ValueError("Missing idempotency key")
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, translations["t"]("research.links.invalid")) from exc

    def command():
        with read_only_transaction(session) if payload.preview else transaction(session):
            result = save_research_link(
                session,
                context,
                object_id=object_id,
                payload=payload,
                supersedes=supersedes,
                expected_source_version=expected_source_version,
                expected_destination_tag=destination_tag,
                expected_revision=etag,
                idempotency_key=key,
                idempotency_ttl_seconds=request.app.state.settings.idempotency_ttl_seconds,
            )
            if not payload.preview:
                return result, None, None
            # Recheck visibility of related objects under the command's locks.
            access = read_access_for_principal(session, context.principal)
            source = _inspect_versions(
                session, access, result.source, supersedes.source_version if supersedes else None,
            )
            home = []
            if result.home:
                home = _inspect_versions(
                    session, access, result.home, supersedes.home_version if supersedes else None,
                )
            return result, home, source

    try:
        result, home_versions, source_versions = execute_ui_command(
            session, context, command, owns_transactions=True
        )
    except HTTPException as exc:
        if exc.status_code == 412:
            raise HTTPException(412, translations["t"]("research.links.stale")) from exc
        raise
    except CommandValidationFailed as exc:
        raise HTTPException(422, translations["t"]("research.links.invalid")) from exc
    if not payload.preview:
        return RedirectResponse(
            f"/projects/{object_id}/workspace/research-links/"
            f"{result.home.record_id}?direction=outgoing",
            status_code=303,
        )
    exclude = {"kind", "preview"}
    if reference:
        exclude.update(_SOURCE_FIELDS)
    fields = payload.model_dump(exclude=exclude, exclude_none=True)
    fields["destination_tag"] = destination_tag
    if "source_reference" in form:
        fields["source_reference"] = reference
    if result.source.current_version != result.source.version:
        fields["source_current_version"] = result.source.current_version
    return templates.TemplateResponse(
        request,
        "research_link_preview.html",
        {
            "project_id": object_id,
            "preview": result,
            "home_versions": home_versions,
            "source_versions": source_versions,
            "supersedes": supersedes,
            "fields": fields,
            "etag": etag,
            "idempotency_key": key,
            "csrf_token": request.cookies.get(AUTH_CSRF_COOKIE_NAME, ""),
            **translations,
        },
    )
