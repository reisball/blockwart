"""Read the cached multi-value form before FastAPI dispatches a sync handler."""

from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import FormData


async def _read_form(request: Request) -> FormData:
    return await request.form()


ParsedForm = Annotated[FormData, Depends(_read_form)]
