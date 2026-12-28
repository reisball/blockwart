from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

from blockwart.domain.knowledge_links import project_links
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    RUNBOOK_CHANGE_FALLBACK_VALUES,
    RUNBOOK_RISK_LEVELS,
    RUNBOOK_STATUS_VALUES,
    SOURCE_TYPE_VALUES,
)
from blockwart.domain.references import TypedReference
from blockwart.domain.supersession import validate_projected_supersession

RunbookStatus = Literal[
    "draft",
    "approved",
    "active",
    "deprecated",
    "superseded",
    "retired",
]
RunbookRisk = Literal["read-only", "safe-change", "disruptive", "destructive"]

RUNBOOK_STATUSES: tuple[RunbookStatus, ...] = tuple(
    cast(RunbookStatus, value) for value in RUNBOOK_STATUS_VALUES
)
RUNBOOK_RISKS: tuple[RunbookRisk, ...] = tuple(
    cast(RunbookRisk, value) for value in sorted(RUNBOOK_RISK_LEVELS)
)
RUNBOOK_RELATED_OBJECT_MAX_LENGTH = 192
RUNBOOK_RELATED_OBJECT_PATTERN = (
    r"^(host|system|network|device|service|credential_reference|runbook|decision|project):[^:]+$"
)


class RunbookIntegrityError(ValueError):
    """A canonical Runbook supersession link violates graph integrity."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class RunbookReference:
    path: str
    value: str
    parsed: TypedReference


def runbook_reference_paths() -> tuple[str, ...]:
    """Derive every Runbook reference path from the canonical object schema."""
    return tuple(
        field.path
        for field in BUILTIN_SCHEMAS["runbook"].fields
        if field.field_type == "reference"
    )


def iter_runbook_references(data: Mapping[str, Any]) -> Iterable[RunbookReference]:
    for declared_path in runbook_reference_paths():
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
            yield RunbookReference(path=path, value=value, parsed=parsed)


def authorized_runbook_data(
    data: Mapping[str, Any],
    *,
    can_discover: Callable[[str], bool],
) -> dict[str, Any]:
    """Remove typed links whose targets are concealed from the reader."""
    return project_links(data, runbook_reference_paths(), can_discover)


def runbook_matches_filters(
    data: Mapping[str, Any],
    *,
    runbook_status: RunbookStatus | None,
    runbook_risk: RunbookRisk | None,
    related_object: str | None,
) -> bool:
    if runbook_status is not None and data.get("runbook_status") != runbook_status:
        return False
    if runbook_risk is not None and data.get("risk_level") != runbook_risk:
        return False
    if related_object is not None and related_object not in {
        reference.value for reference in iter_runbook_references(data)
    }:
        return False
    return True


def validate_runbook_integrity(
    rows: Iterable[Any],
    *,
    object_id: str,
    data: Mapping[str, Any],
) -> None:
    """Reject Runbook supersession self-links and cycles before persistence."""
    validate_projected_supersession(
        rows, kind="runbook", projected={object_id: data}, error=RunbookIntegrityError,
    )


def validate_runbook_related_object_filter(value: str) -> TypedReference:
    try:
        parsed = TypedReference.parse(value)
    except ValueError as exc:
        raise ValueError("runbook_related_object must be a kind:id reference") from exc
    allowed = {
        kind
        for field in BUILTIN_SCHEMAS["runbook"].fields
        if field.field_type == "reference"
        for kind in field.reference_kinds
    }
    if parsed.kind not in allowed:
        raise ValueError("runbook_related_object must be a kind:id reference")
    return parsed


def runbook_contract_projection() -> dict[str, Any]:
    return {
        "runbook_status": {"values": list(RUNBOOK_STATUS_VALUES)},
        "risk_level": {"values": sorted(RUNBOOK_RISK_LEVELS)},
        "change_fallback": {"values": list(RUNBOOK_CHANGE_FALLBACK_VALUES)},
        "reference_paths": list(runbook_reference_paths()),
        "commands": {
            "paths": [
                "data.steps[].command",
                "data.rollback[].command",
                "data.recovery[].command",
            ],
            "normalization": "none",
            "round_trip": "exact",
            "inert": True,
            "shell_execution": False,
            "placeholder_expansion": False,
            "credential_resolution": False,
            "network_retrieval": False,
            "deployment": False,
            "expected_effect_path": "sibling expected_effect",
            "verification_path": "data.verification[]",
        },
        "procedures": {
            "rollback": "reverses a change",
            "recovery": "restores a safe or healthy state when reversal is insufficient",
            "distinct": True,
        },
        "external_sources": {
            "path": "data.sources[]",
            "source_type_values": list(SOURCE_TYPE_VALUES),
            "http_only": True,
            "embedded_credentials_allowed": False,
            "secret_query_parameters_allowed": False,
            "live_fetch": False,
            "full_text_import": False,
        },
        "supersession": {
            "direction": "superseded runbook to successor",
            "self_reference_allowed": False,
            "cycles_allowed": False,
            "superseded_requires": "data.superseded_by",
        },
        "knowledge_layers": {
            "fields": "current reviewed operating and recovery truth",
            "comments": "review and observation chronology",
            "audit": "material canonical-field changes without comment bodies",
            "external_docs": "sources only; never fetched or executed",
            "executor": False,
        },
        "legacy_reads": {
            "missing_runbook_status": "readable",
            "writes": "must satisfy the canonical schema",
        },
    }
