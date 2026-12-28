"""Server-rendered explicit safe actions. No secret fetching on GET."""
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.services.credential_safe import SafeAction, operate
from blockwart.ui.i18n import translation_context
from blockwart.ui.object_detail import _detail_navigation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import (
    read_access_from_request,
    require_browser_read_access,
    require_browser_write_csrf,
)
from blockwart.ui.write_commands import execute_ui_command, ui_write_context

router = APIRouter(dependencies=[Depends(require_browser_read_access)], include_in_schema=False)


@router.post("/objects/{object_id}/safe", response_class=HTMLResponse,
             dependencies=[Depends(require_browser_write_csrf)])
def safe_action(request: Request, object_id: str,
                session: Annotated[Session, Depends(get_session)],
                action: Annotated[str, Form()],
                fields_json: Annotated[str, Form()] = "",
                preset: Annotated[str, Form()] = "other",
                version: Annotated[str, Form()] = "",
                cas: Annotated[str, Form()] = "",
                operation_id: Annotated[str, Form()] = ""):
    def render(*, result=None, error=None, status=200):
        return templates.TemplateResponse(request, "credential_safe_result.html", {
            **translation_context(request), "action": action,
            "safe_back_href": _detail_navigation_context(request, object_id)["safe_back_href"],
            "result": result, "error": error,
        }, status_code=status)

    context = ui_write_context(request, read_access_from_request(request))
    try:
        payload = SafeAction(action=action, preset=preset,
                             operation_id=operation_id or None,
                             fields=json.loads(fields_json) if fields_json else None,
                             version=int(version) if version else None,
                             cas=int(cas) if cas else None)
    except (ValueError, RecursionError):
        # Never pass parser errors, submitted names or values to the template.
        return render(error="safe.invalid_fields" if action == "write" else "safe.invalid",
                      status=422)
    try:
        result = execute_ui_command(session, context, lambda: operate(
            session, context, request.app.state.settings, object_id, payload,
        ), owns_transactions=True)
    except HTTPException as exc:
        error = {
            403: "safe.denied",
            404: "safe.missing",
            409: "safe.conflict",
            422: "safe.invalid_fields" if action == "write" else "safe.invalid",
            428: "safe.cas_required",
            503: "safe.unavailable",
        }.get(exc.status_code)
        if error is None:
            raise
        if exc.status_code == 409 and exc.detail == "Source version is deleted":
            error = "safe.deleted_source"
        return render(error=error, status=exc.status_code)
    return render(result=result)
