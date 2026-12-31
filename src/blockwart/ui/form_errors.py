"""Translate browser form failures without rendering command or validator details."""

from json import JSONDecodeError

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import ValidationError

from blockwart.domain.auth import Permission
from blockwart.domain.object_schema import ObjectSchemaError
from blockwart.domain.placement import PlacementParentConflict
from blockwart.services.identity import MIN_PASSWORD_LENGTH
from blockwart.ui.i18n import translation_context
from blockwart.ui.rendering import templates
from blockwart.ui.security import read_access_from_request


class LocalizedFormError(ValueError):
    """A row validation message already formatted by the UI translator."""


# Older commands have no reason code. Only exact known messages select a translation.
_MESSAGES = {
    "relationship reference is invalid": "validation.reference",
    "Invalid object reference": "validation.reference",
    "Relationship target does not exist": "validation.target",
    "Unsupported platform": "validation.platform",
    "Invalid network assignment": "profile.invalid_link",
    "Invalid network profile": "profile.invalid_role",
    "Unsupported relation type": "validation.relation",
    "Unsupported relationship direction": "validation.direction",
    "Invalid primary attachment value": "validation.attachment",
    "An authorized placement parent is required": "validation.parent",
    "Parent reference does not match the authorized object": "validation.parent",
    "Device creation requires an attachment parent": "validation.device_parent",
    "Child creation requires the hosts placement relation": "validation.child_parent",
    "Object data must be a JSON object.": "validation.json_object",
    "catalog object id already exists": "validation.duplicate",
    "comment body must not be blank": "validation.empty_comment",
    "Catalog data contains secret-like content": "validation.secret",
    "comment body contains secret-like content": "validation.secret",
    "an equivalent direct grant already exists": "validation.duplicate_grant",
    "object revision changed": "validation.object_revision",
    "placement parent replaced": "validation.parent_replaced",
    "grant principal state changed": "admin.assignments.state_changed",
    "Platform admin permission denied": "validation.admin_denied",
    "Catalog owner administration requires dual platform-admin and catalog-owner role": (
        "validation.dual_role"
    ),
    "at least one active platform admin is required": "validation.last_admin",
    "at least one active catalog owner is required": "validation.last_owner",
    "deactivating the principal would orphan object access": "validation.orphan",
    "initial password is required": "validation.password_required",
    "service accounts do not use passwords": "validation.service_password",
    "principal login already exists": "validation.duplicate_login",
    "service token name already exists": "validation.duplicate_token",
    "login must contain 3-128 lowercase letters, digits, dots, dashes, or underscores": (
        "validation.login"
    ),
    "display name must contain 1-255 characters": "validation.display_name",
    f"password must contain at least {MIN_PASSWORD_LENGTH} characters": (
        "validation.password_length"
    ),
    "password is too long": "validation.password_long",
    "principal is inactive": "validation.inactive",
    "a catalog role cannot be assigned to an inactive principal": "validation.inactive",
    "project creation cannot be assigned to an inactive principal": "validation.inactive",
}
_STATUS_KEYS = {
    403: "validation.denied",
    404: "validation.not_found",
    409: "validation.conflict",
    412: "validation.revision",
    428: "validation.revision",
}


def form_error(request: Request, exc: Exception, *, fallback: str = "validation.payload") -> str:
    translate = translation_context(request)["t"]
    if isinstance(exc, LocalizedFormError):
        return str(exc)
    if isinstance(exc, JSONDecodeError):
        return translate("validation.json")
    if isinstance(exc, ValidationError):
        for error in exc.errors(include_input=False, include_url=False):
            cause = error.get("ctx", {}).get("error")
            if (
                isinstance(cause, ObjectSchemaError)
                and cause.rule == "require_installed_software_fields"
            ):
                return translate("validation.missing")
        return translate(fallback, minimum=MIN_PASSWORD_LENGTH)
    if isinstance(exc, HTTPException):
        if code := getattr(exc, "error_code", None):
            key = f"grant.error.{code}"
            message = translate(key)
            if message != key:
                return message
        if isinstance(exc.__cause__, PlacementParentConflict):
            parent = exc.__cause__.parent_ref
            access = read_access_from_request(request)
            if access.policy.can(Permission.DISCOVER, parent.partition(":")[2]):
                return translate("validation.existing_parent", parent=parent)
        fallback = _STATUS_KEYS.get(exc.status_code, fallback)
        detail = exc.detail
    else:
        detail = str(exc)
    key = _MESSAGES.get(detail, fallback) if isinstance(detail, str) else fallback
    return translate(key, minimum=MIN_PASSWORD_LENGTH)


class FormRoute(APIRoute):
    """Handle pre-dispatch validation only on catalog and admin form submissions."""

    def get_route_handler(self):
        handler = super().get_route_handler()
        if "POST" not in self.methods:
            return handler

        async def submit(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                missing = any(error["type"] == "missing" for error in exc.errors())
                key = "validation.missing" if missing else "validation.invalid"
                # Validation can fail before the handler has an authorized page
                # context. Offer a fresh GET, never a link to a write endpoint
                # or a URL derived from the rejected payload or query string.
                return templates.TemplateResponse(
                    request,
                    "form_error.html",
                    context={
                        **translation_context(request),
                        "message_key": key,
                        "language_url": lambda lang: f"/?lang={lang}",
                    },
                    status_code=422,
                )
            except HTTPException as exc:
                # A few writes (e.g. network edits) run outside the form's render-on-error
                # block. Preserve their HTTP status and JSON detail envelope.
                if exc.status_code not in {409, 412, 422, 428}:
                    raise
                raise HTTPException(
                    exc.status_code, form_error(request, exc), headers=exc.headers
                ) from exc

        return submit
