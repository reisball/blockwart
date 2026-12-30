from collections.abc import Generator

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from sqlalchemy.orm import Session


def get_session(request: Request) -> Generator[Session, None, None]:
    with request.app.state.session_factory() as session:
        yield session


def reject_removed_search_filters(request: Request) -> None:
    # FastAPI ignores undeclared query parameters. Reject only these former
    # filters so an old client cannot unknowingly fetch a broader result.
    errors = [
        {"loc": ("query", name), "type": "extra_forbidden"}
        for name in ("decision_status", "applies_to")
        if name in request.query_params
    ]
    if errors:
        raise RequestValidationError(errors)
