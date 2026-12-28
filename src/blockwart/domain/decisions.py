from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

from blockwart.domain.asset_state import ASSET_KINDS
from blockwart.domain.knowledge_links import project_links
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
)
from blockwart.domain.object_schema import (
    DECISION_STATUS_VALUES as OBJECT_SCHEMA_DECISION_STATUS_VALUES,
)
from blockwart.domain.references import TypedReference
from blockwart.domain.supersession import validate_projected_supersession

DecisionStatus = Literal[
    "proposed",
    "accepted",
    "superseded",
    "deprecated",
    "rejected",
]
DECISION_STATUS_VALUES: tuple[DecisionStatus, ...] = tuple(
    cast(DecisionStatus, value) for value in OBJECT_SCHEMA_DECISION_STATUS_VALUES
)
DECISION_SOURCE_TYPE_VALUES = tuple(
    sorted(
        next(
            field.enum_values
            for field in BUILTIN_SCHEMAS["decision"].fields
            if field.path == "docs[].source_type"
        )
    )
)
APPLIES_TO_PATTERN = r"^(host|system|network|device|service):[^:]+$"
APPLIES_TO_MAX_LENGTH = 192


class DecisionIntegrityError(ValueError):
    """A canonical Decision link violates catalog or graph integrity."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class DecisionReference:
    path: str
    value: str
    parsed: TypedReference


def decision_reference_paths() -> tuple[str, ...]:
    """Derive every Decision reference path from the canonical object schema."""
    return tuple(
        field.path
        for field in BUILTIN_SCHEMAS["decision"].fields
        if field.field_type == "reference"
    )


def iter_decision_references(data: Mapping[str, Any]) -> Iterable[DecisionReference]:
    for declared_path in decision_reference_paths():
        key = declared_path.removesuffix("[]")
        raw = data.get(key)
        values = raw if declared_path.endswith("[]") and isinstance(raw, list) else [raw]
        for index, value in enumerate(values):
            if not isinstance(value, str):
                continue
            try:
                parsed = TypedReference.parse(value)
            except ValueError:
                continue
            path = f"data.{key}[{index}]" if declared_path.endswith("[]") else f"data.{key}"
            yield DecisionReference(path=path, value=value, parsed=parsed)


def project_authorized_decision_data(
    data: Mapping[str, Any],
    *,
    can_discover: Callable[[str], bool],
) -> dict[str, Any]:
    """Remove typed links whose targets are concealed from the reader."""
    return project_links(data, decision_reference_paths(), can_discover)


def decision_matches_filters(
    data: Mapping[str, Any],
    *,
    decision_status: DecisionStatus | None,
    applies_to: str | None,
) -> bool:
    if decision_status is not None and data.get("decision_status") != decision_status:
        return False
    if applies_to is not None:
        references = data.get("applies_to")
        if not isinstance(references, list) or applies_to not in references:
            return False
    return True


def validate_decision_integrity(
    rows: Iterable[Any],
    *,
    object_id: str,
    data: Mapping[str, Any],
) -> None:
    """Validate supersession self-references and cycles for one projected write.

    Existing legacy rows are read tolerantly. Only well-formed canonical link
    values participate in the graph, and unrelated historical defects do not
    block a write. The projected object itself is always checked fail closed.
    """
    validate_projected_supersession(
        rows, kind="decision", projected={object_id: data}, error=DecisionIntegrityError,
    )


def decision_contract_projection() -> dict[str, Any]:
    return {
        "decision_status": {"values": list(DECISION_STATUS_VALUES)},
        "reference_paths": list(decision_reference_paths()),
        "external_sources": {
            "path": "data.docs[]",
            "source_type_values": list(DECISION_SOURCE_TYPE_VALUES),
            "http_only": True,
            "embedded_credentials_allowed": False,
            "secret_query_parameters_allowed": False,
            "live_fetch": False,
        },
        "supersession": {
            "direction": "superseded decision to successor",
            "self_reference_allowed": False,
            "cycles_allowed": False,
            "superseded_requires": "data.superseded_by",
        },
        "legacy_reads": {
            "missing_decision_status": "readable",
            "writes": "must satisfy the canonical schema",
        },
    }


def validate_applies_to_filter(value: str) -> TypedReference:
    try:
        parsed = TypedReference.parse(value)
    except ValueError as exc:
        raise ValueError("applies_to must be an asset kind:id reference") from exc
    if parsed.kind not in ASSET_KINDS:
        raise ValueError("applies_to must be an asset kind:id reference")
    return parsed
