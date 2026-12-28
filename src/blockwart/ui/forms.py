"""Shared browser form parsing and textarea projections."""

from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import FormData


async def _read_form(request: Request) -> FormData:
    return await request.form()


ParsedForm = Annotated[FormData, Depends(_read_form)]


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def line_field_text(raw: object) -> str:
    if not isinstance(raw, list):
        return ""
    return "\n".join(item for item in raw if isinstance(item, str))


def unchanged_text_list(value: str | None, original: object) -> bool:
    """Compare the textarea projection before splitting away multiline entry boundaries."""
    return bool(value) and normalize_newlines(value) == normalize_newlines(
        line_field_text(original)
    )
