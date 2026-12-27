from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.db.graph_types import node_type_key
from blockwart.domain.interfaces import (
    InterfaceDiagnostic,
    normalize_interface_data,
)
from blockwart.models import CatalogObject
from blockwart.services.audit import add_audit_event
from blockwart.services.catalog import has_legacy_pin, normalize_catalog_document

CANONICAL_RECORD_REQUIRED = "canonical_record_required"


class InterfaceMigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class InterfaceObjectChange:
    object_id: str
    instance_id: str
    revision: int
    kind: str
    before: dict[str, Any]
    after: dict[str, Any]
    diagnostics: tuple[InterfaceDiagnostic, ...]


@dataclass(frozen=True)
class InterfaceMigrationPlan:
    scanned_objects: int
    changes: tuple[InterfaceObjectChange, ...]
    diagnostics: tuple[InterfaceDiagnostic, ...]

    @property
    def changed_objects(self) -> int:
        return len(self.changes)

    @property
    def blocked_objects(self) -> int:
        return sum(item.code == CANONICAL_RECORD_REQUIRED for item in self.diagnostics)

    @property
    def diagnostic_counts(self) -> dict[str, int]:
        return dict(sorted(Counter(item.code for item in self.diagnostics).items()))


def build_interface_migration_plan(session: Session) -> InterfaceMigrationPlan:
    rows = list(
        session.scalars(
            select(CatalogObject).order_by(CatalogObject.kind, CatalogObject.id)
        ).all()
    )
    changes: list[InterfaceObjectChange] = []
    diagnostics: list[InterfaceDiagnostic] = []
    for row in rows:
        try:
            before = json.loads(row.data_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise InterfaceMigrationError(
                f"catalog object {row.id} has invalid data_json"
            ) from exc
        if not isinstance(before, dict):
            raise InterfaceMigrationError(
                f"catalog object {row.id} data_json is not an object"
            )
        result = normalize_interface_data(
            before,
            kind=row.kind,
            object_id=row.id,
            allow_legacy=True,
        )
        diagnostics.extend(result.diagnostics)
        if result.data == before:
            continue
        # Fixing an alias cannot supply missing category or knowledge metadata.
        # Only schedule a legacy conversion the graph writer can actually apply.
        if (
            has_legacy_pin(session, row)
            and node_type_key(row.kind, result.data) != f"catalog.{row.kind}"
        ):
            diagnostics.append(
                InterfaceDiagnostic(
                    CANONICAL_RECORD_REQUIRED,
                    f"catalog_objects[{row.id}].data",
                    "Normalize this record before applying interface changes to it",
                )
            )
            continue
        changes.append(
            InterfaceObjectChange(
                object_id=row.id,
                instance_id=row.instance_id,
                revision=row.revision,
                kind=row.kind,
                before=before,
                after=result.data,
                diagnostics=result.diagnostics,
            )
        )
    return InterfaceMigrationPlan(
        scanned_objects=len(rows),
        changes=tuple(changes),
        diagnostics=tuple(sorted(diagnostics)),
    )


def apply_interface_migration_plan(
    session: Session,
    plan: InterfaceMigrationPlan,
) -> int:
    changed_at = datetime.now(UTC).replace(tzinfo=None)
    for change in plan.changes:
        row = session.get(
            CatalogObject, change.object_id, with_for_update=True, populate_existing=True
        )
        if row is None:
            raise InterfaceMigrationError(
                f"catalog object {change.object_id} disappeared after planning"
            )
        try:
            current = json.loads(row.data_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise InterfaceMigrationError(
                f"catalog object {change.object_id} changed after planning"
            ) from exc
        if (
            row.kind != change.kind
            or row.instance_id != change.instance_id
            or row.revision != change.revision
            or current != change.before
        ):
            raise InterfaceMigrationError(
                f"catalog object {change.object_id} changed after planning"
            )
        document = json.dumps(
            change.after,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )
        normalize_catalog_document(session, row, document, changed_at)
        add_audit_event(
            session,
            object_id=row.id,
            action="interface_normalize",
            actor="interface-migration",
            details={
                "object_ref": f"{row.kind}:{row.id}",
                "diagnostic_count": len(change.diagnostics),
            },
        )
    session.flush()
    return len(plan.changes)
