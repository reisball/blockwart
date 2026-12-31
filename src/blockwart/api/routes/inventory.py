"""Same visible equipment and individual endpoints as the browser inventory."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from blockwart.api.deps import get_session
from blockwart.api.security import require_api_read_access
from blockwart.schemas.inventory import InventoryPage, InventoryPageQuery
from blockwart.services.home_inventory import home_inventory
from blockwart.services.read_access import ReadAccess

router = APIRouter()


@router.get("/inventory")
def get_inventory(
    query: Annotated[InventoryPageQuery, Query()],
    session: Annotated[Session, Depends(get_session)],
    access: Annotated[ReadAccess, Depends(require_api_read_access)],
) -> InventoryPage:
    """Visible documentation only. Endpoint filters match the same row, never peers."""
    rows = home_inventory(session, access, **query.criteria())[query.inventory]
    page = rows[query.offset : query.offset + query.limit]
    end = query.offset + len(page)
    return InventoryPage(
        inventory=query.inventory,
        total=len(rows),
        count=len(page),
        next_offset=end if end < len(rows) else None,
        results=page,
    )
