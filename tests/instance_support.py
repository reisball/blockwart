"""Re-create synthetic objects with the same public ID and access, not identity."""

from uuid import uuid4

from sqlalchemy import delete
from sqlalchemy.orm import Session

from blockwart.models import CatalogObject, ObjectGrant


def replace_instance(
    session: Session, object_id: str, *, instance_id: str | None = None
) -> int:
    """Preserve old instance-scoped history and explicitly re-grant the same roles."""
    obj = session.get(CatalogObject, object_id)
    assert obj is not None
    values = {c.name: getattr(obj, c.name) for c in CatalogObject.__table__.columns}
    grants = ObjectGrant.__table__
    assignments = session.execute(
        delete(grants).where(grants.c.object_id == object_id).returning(*grants.c)
    ).mappings().all()
    session.delete(obj)
    session.flush()
    values["instance_id"] = instance_id or uuid4().hex
    session.add(CatalogObject(**values))
    session.flush()
    if assignments:
        session.execute(grants.insert(), [dict(g) for g in assignments])
    return len(assignments)
