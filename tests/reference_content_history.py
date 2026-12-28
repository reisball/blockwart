"""Synthetic reference audit payloads, including pre-boundary encodings."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from blockwart.db.graph_history import GRAPH_AUDIT, graph_installed
from blockwart.models import AuditEvent, CatalogObject


def insert_reference_history(
    session: Session,
    *,
    object_id: str,
    action: str,
    actor: str,
    summary: str,
    details: dict,
) -> int:
    """Preserve the exact envelope (even missing versions) for a single known participant."""
    table = AuditEvent.__table__
    fields = {}
    if graph_installed(session):
        table = GRAPH_AUDIT
        fields = {
            "object_instance_id": session.get_one(CatalogObject, object_id).instance_id,
            "peer_instance_ids": [],
        }
    return session.execute(
        table.insert()
        .values(
            object_id=object_id,
            action=action,
            actor=actor,
            summary=summary,
            details_json=json.dumps(details),
            **fields,
        )
        .returning(table.c.id)
    ).scalar_one()
