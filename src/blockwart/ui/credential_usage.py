"""Resolve specific credential links against the authorized catalog projection."""

import json
from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

from blockwart.domain.asset_state import is_asset_kind
from blockwart.domain.auth import ObjectVisibility
from blockwart.models import CatalogObject, ProjectRecord
from blockwart.services.queries import CatalogBrowseReadModel, RelationshipReadModel


def credential_usage(
    session: Session, browse: CatalogBrowseReadModel, relationships: list[RelationshipReadModel]
) -> dict[str, list[dict[str, str]]]:
    """Only show links when both endpoints are readable, never discovery stubs."""
    readable = {
        f"{item.kind}:{item.id}": item
        for item in browse.all_objects
        if item.visibility == ObjectVisibility.DETAIL
    }
    usage: dict[str, set[str]] = {
        ref: set() for ref, item in readable.items() if item.kind == "credential_reference"
    }
    for rel in relationships:
        source, target = rel["from_ref"], rel["to_ref"]
        if source in usage and target in readable:
            usage[source].add(target)
        if target in usage and source in readable:
            usage[target].add(source)

    # Workspace records live outside the catalog projection. Join only current
    # instances of readable projects, without the access preview's row limit.
    project_ids = [item.id for item in readable.values() if item.kind == "project"]
    if usage and project_ids:
        records = (
            select(CatalogObject.id, ProjectRecord.data_json)
            .join(ProjectRecord, ProjectRecord.project_instance_id == CatalogObject.instance_id)
            .where(
                CatalogObject.kind == "project",
                CatalogObject.id.in_(project_ids),
                ProjectRecord.kind.in_(("access", "repository")),
            )
        )
        for project_id, raw in session.execute(records):
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                continue
            credential = record.get("credential_reference") if isinstance(record, Mapping) else None
            if isinstance(credential, str) and credential in usage:
                usage[credential].add(f"project:{project_id}")

    for ref, item in readable.items():
        data = item.data if isinstance(item.data, Mapping) else {}
        # Only count schema-defined paths, not links embedded in free-form metadata.
        sources = []
        if item.kind in {"host", "system", "device", "service", "runbook"}:
            sources.append(data)
        if item.kind == "service" and isinstance(auth := data.get("auth"), Mapping):
            sources.append(auth)
        if is_asset_kind(item.kind) and isinstance(methods := data.get("access_methods"), list):
            sources.extend(method for method in methods if isinstance(method, Mapping))
        for source in sources:
            references = source.get("credential_references")
            if isinstance(references, list):
                for credential in references:
                    if isinstance(credential, str) and credential in usage:
                        usage[credential].add(ref)

        if ref in usage and isinstance(data.get("used_by"), Mapping):
            for kind in ("service", "system", "runbook"):
                targets = data["used_by"].get(f"{kind}s")
                if isinstance(targets, list):
                    for target in targets:
                        if (
                            isinstance(target, str)
                            and target in readable
                            and readable[target].kind == kind
                        ):
                            usage[ref].add(target)

    return {
        credential: [
            {"label": browse.display_names[readable[ref].id], "url": f"/objects/{readable[ref].id}"}
            for ref in sorted(targets)
        ]
        for credential, targets in usage.items()
    }
