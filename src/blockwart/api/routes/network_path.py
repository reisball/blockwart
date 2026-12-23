"""Shared documented path read for the v1 and agent APIs."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.api.security import require_api_read_access
from blockwart.schemas.v1 import V1NetworkPathOut
from blockwart.services.queries import query_network_path
from blockwart.services.read_access import ReadAccess

router = APIRouter()


@router.get(
    "/objects/{object_id}/network-path",
    response_model=V1NetworkPathOut,
    response_model_exclude_unset=True,
)
def get_network_path(
    object_id: str,
    session: Annotated[Session, Depends(get_session)],
    access: Annotated[ReadAccess, Depends(require_api_read_access)],
    destination: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=45,
            description="Unscoped IPv4 or IPv6 address. Omit for a direct route inventory.",
        ),
    ] = None,
) -> V1NetworkPathOut:
    """Return visible memberships and the source's documented longest-prefix routes.

    Equal matches are ambiguous. This is not a live reachability check.
    """
    try:
        path = query_network_path(session, object_id, access, destination=destination)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Destination must be an unscoped IPv4 or IPv6 address."
        ) from exc
    if path is None:
        raise HTTPException(status_code=404, detail="Catalog object not found")
    return V1NetworkPathOut.model_validate(path)
