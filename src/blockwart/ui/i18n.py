from __future__ import annotations

import json
import re
from collections.abc import Callable
from functools import cache, lru_cache
from importlib.resources import files
from typing import Any
from urllib.parse import urlencode

from fastapi import Request
from starlette.responses import Response

DEFAULT_LOCALE = "en"
LOCALE_COOKIE = "blockwart-language"
LOCALE_COOKIE_MAX_AGE = 365 * 24 * 60 * 60


@lru_cache(maxsize=1)
def supported_locales() -> tuple[str, ...]:
    locale_dir = files("blockwart.ui").joinpath("locales")
    return tuple(
        sorted(
            resource.name.removesuffix(".json")
            for resource in locale_dir.iterdir()
            if resource.is_file() and resource.name.endswith(".json")
        )
    )


@cache
def load_catalog(locale: str) -> dict[str, str]:
    selected = locale if locale in supported_locales() else DEFAULT_LOCALE
    resource = files("blockwart.ui").joinpath(
        "locales",
        f"{selected}.json",
    )
    raw_catalog = json.loads(resource.read_text(encoding="utf-8"))
    if not isinstance(raw_catalog, dict):
        raise ValueError(f"Locale catalog {selected!r} must be a JSON object")
    return {
        str(key): str(value)
        for key, value in raw_catalog.items()
    }


def validate_locale_catalogs() -> None:
    fallback_keys = set(load_catalog(DEFAULT_LOCALE))
    if not fallback_keys:
        raise ValueError("The default locale catalog must not be empty")
    for locale in supported_locales():
        keys = set(load_catalog(locale))
        missing = sorted(fallback_keys - keys)
        extra = sorted(keys - fallback_keys)
        if missing or extra:
            raise ValueError(
                f"Locale catalog {locale!r} does not match {DEFAULT_LOCALE!r}: "
                f"missing={missing}, extra={extra}"
            )


def resolve_locale(request: Request) -> str:
    candidates = [
        request.query_params.get("lang", ""),
        request.cookies.get(LOCALE_COOKIE, ""),
        *_accepted_languages(request.headers.get("accept-language", "")),
    ]
    supported = set(supported_locales())
    for candidate in candidates:
        normalized = candidate.strip().lower().replace("_", "-")
        if normalized in supported:
            return normalized
        base = normalized.split("-", 1)[0]
        if base in supported:
            return base
    return DEFAULT_LOCALE


def translation_context(
    request: Request, *, edit_section: str | None = None, language_path: str | None = None
) -> dict[str, Any]:
    locale = resolve_locale(request)
    catalog = load_catalog(locale)
    fallback = load_catalog(DEFAULT_LOCALE)

    def translate(key: str, **values: object) -> str:
        message = catalog.get(key, fallback.get(key, key))
        return message.format(**values) if values else message

    translator: Callable[..., str] = translate
    return {
        "locale": locale,
        "supported_locales": supported_locales(),
        "language_url": lambda selected: _language_url(
            request, selected, edit_section, path=language_path
        ),
        "t": translator,
    }


async def persist_locale_cookie(request: Request, call_next: Any) -> Response:
    response = await call_next(request)
    requested = _normalized_supported_locale(request.query_params.get("lang", ""))
    if requested is not None:
        response.set_cookie(
            key=LOCALE_COOKIE,
            value=requested,
            max_age=LOCALE_COOKIE_MAX_AGE,
            httponly=False,
            samesite="lax",
            path="/",
        )
    return response


def _accepted_languages(value: str) -> list[str]:
    weighted: list[tuple[float, str]] = []
    for item in value.split(","):
        language, separator, weight = item.strip().partition(";")
        if not language or language == "*":
            continue
        quality = 1.0
        if separator:
            # RFC 9110 §12.4.2: a qvalue is 0..1 with at most three fractional digits.
            match = re.fullmatch(r"[qQ]=(0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", weight.strip())
            if not match:
                continue
            quality = float(match[1])
            if quality == 0:
                continue
        weighted.append((quality, language))
    return [
        language
        for _, language in sorted(
            weighted,
            key=lambda item: item[0],
            reverse=True,
        )
    ]


def _normalized_supported_locale(value: str) -> str | None:
    normalized = value.strip().lower().replace("_", "-")
    supported = set(supported_locales())
    if normalized in supported:
        return normalized
    base = normalized.split("-", 1)[0]
    return base if base in supported else None


def _language_url(
    request: Request, locale: str, edit_section: str | None = None, *, path: str | None = None
) -> str:
    selected = _normalized_supported_locale(locale) or DEFAULT_LOCALE
    items = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key != "lang" and not (key == "edit" and edit_section is not None)
    ]
    # Object details resolve the requested editor against the current actor first.
    if edit_section and "edit" in request.query_params:
        items.append(("edit", edit_section))
    items.append(("lang", selected))
    query = urlencode(items)
    return f"{path or request.url.path}?{query}"
