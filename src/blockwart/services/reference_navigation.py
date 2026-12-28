"""Direct credential uses for the catalog. No history, locators or Safe calls."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import JSON, cast, select
from sqlalchemy.orm import Session

from blockwart.domain.auth import ObjectVisibility
from blockwart.models import CatalogObject, ProjectRecord
from blockwart.schemas.catalog import CatalogObjectReadOut
from blockwart.services.queries import CatalogDetailReadModel
from blockwart.services.reference_content import REFERENCE_KIND


@dataclass(frozen=True, slots=True)
class MetadataLink:
    kind: str
    id: str
    label: str


def _references(data: Mapping[str, Any]) -> set[str]:
    """Only direct credential lists, never arbitrary strings from the document."""
    sources = [data, data.get("auth")]
    methods = data.get("access_methods")
    if isinstance(methods, list):
        sources.extend(methods)
    return {
        value
        for source in sources
        if isinstance(source, Mapping)
        and isinstance(values := source.get("credential_references"), list)
        for value in values
        if isinstance(value, str) and value.startswith(f"{REFERENCE_KIND}:")
    }


def service_references(
    service: CatalogObjectReadOut, objects: Sequence[CatalogObjectReadOut]
) -> list[MetadataLink]:
    if service.visibility != ObjectVisibility.DETAIL or service.kind != "service":
        return []
    refs = _references(service.data)
    return [
        MetadataLink(obj.kind, obj.id, obj.label)
        for obj in objects
        if obj.kind == REFERENCE_KIND
        and obj.visibility == ObjectVisibility.DETAIL
        and f"{obj.kind}:{obj.id}" in refs
    ]


def reference_consumers(session: Session, detail: CatalogDetailReadModel) -> list[MetadataLink]:
    """One result per readable consumer, in the authorized catalog's browse order."""
    reference = detail.catalog_object
    if reference.visibility != ObjectVisibility.DETAIL or reference.kind != REFERENCE_KIND:
        return []
    ref = f"{REFERENCE_KIND}:{reference.id}"
    readable = [obj for obj in detail.all_objects if obj.visibility == ObjectVisibility.DETAIL]
    project_ids = [obj.id for obj in readable if obj.kind == "project"]
    consumers = {
        edge["from_ref"]
        for edge in detail.relationship_groups.get("inbound", ())
        if edge["relation_type"] == "uses"
    }
    if project_ids:
        # Match current records on the live project instance, not just the
        # five-row preview. Do not fetch accounts, URLs or record bodies.
        matches = (
            select(CatalogObject.id)
            .join(ProjectRecord, ProjectRecord.project_instance_id == CatalogObject.instance_id)
            .where(
                CatalogObject.id.in_(project_ids),
                CatalogObject.kind == "project",
                ProjectRecord.kind.in_(("access", "repository")),
                cast(ProjectRecord.data_json, JSON)["credential_reference"].as_string() == ref,
            )
            .distinct()
        )
        consumers.update(f"project:{key}" for key in session.scalars(matches))
    # A declared usage is also a link, but scope alone is not proof of use.
    used_by = reference.data.get("used_by")
    if isinstance(used_by, Mapping):
        for kind in ("service", "system", "runbook"):
            values = used_by.get(f"{kind}s")
            if isinstance(values, list):
                consumers.update(
                    value
                    for value in values
                    if isinstance(value, str) and value.startswith(f"{kind}:")
                )
    return [
        MetadataLink(obj.kind, obj.id, obj.label)
        for obj in readable
        if f"{obj.kind}:{obj.id}" in consumers
        or (
            obj.kind in {"host", "system", "network", "device", "service", "runbook"}
            and ref in _references(obj.data)
        )
    ]
