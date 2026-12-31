"""Versioned graph declarations derived from Blockwart's domain validators.

These are descriptions, not another write validator. Inverses are query names,
not additional types. The legacy node declarations are read-only pins.
"""

from copy import deepcopy
from dataclasses import replace
from itertools import product

from pydantic import ValidationError

from blockwart.domain.asset_state import is_asset_kind
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    LEGACY_KNOWLEDGE_READ_FIELD_PATHS,
    public_rule_name,
)
from blockwart.domain.relationship_projection import (
    endpoint_predicate_projection,
    metadata_json_schema,
)
from blockwart.domain.relationships import RELATIONSHIP_RULES, allowed_endpoint_pairs
from blockwart.domain.schema_projection import field_projection
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.schemas.project_workspace import (
    ProjectAccessIn,
    ProjectItemIn,
    ProjectPageIn,
    ProjectRepositoryIn,
    RelationIn,
)

# The second registry generation drops a catalog kind and narrows reference
# domains. The generation belongs to the graph, not to object schema_version.
REGISTRY_VERSION = 3

# The 0.2 reader can resolve old access aliases on any built-in kind.
# Keep the historical inventory explicit rather than extending it to new types.
_LEGACY_KINDS = (
    "credential_reference",
    "device",
    "host",
    "network",
    "project",
    "runbook",
    "service",
    "system",
)

# Query directions defined by docs/graph-contract.md, not wire aliases.
_CATALOG_INVERSE = {
    "hosts": "hosted_by",
    "operations_runbook_for": "has_operations_runbook",
    "depends_on": "required_by",
    "supports": "supported_by",
    "feeds": "fed_by",
    "exposes": "exposed_by",
    "documents": "documented_by",
    "uses": "used_by",
    "related_to": "related_from",
    "attached_to": "has_attachment",
    "uplinks_to": "has_downlink",
    "member_of": "has_member",
    "routes_via": "routes_for",
}
_PROJECT_INVERSE = {
    "implements": "implemented_by",
    "applies_to": "has_applicable_requirement",
    "depends_on": "required_by",
    "precedes": "follows",
    "blocked_by": "blocks",
    "supersedes": "superseded_by",
    "informed_by": "informs",
    "documents": "documented_by",
    "evidence_for": "has_evidence",
}

# Additional constraints applied by project_management.validate_record beyond
# RELATION_TYPES. The two dependency relations share one cycle check.
_ACYCLIC_FAMILIES = (("blocked_by", "depends_on"), ("precedes",), ("supersedes",))


class _CatalogV1In(CatalogObjectIn):
    """Classify existing v1 records independently of opt-in write extensions."""

    validate_write_extensions = False


def node_type_key(kind: str, data: dict) -> str:
    """Classify stored properties without rewriting them or exposing rejected values."""
    from blockwart.services.record_integrity import _StoredCatalogObjectIn

    if not isinstance(kind, str) or kind not in BUILTIN_SCHEMAS or not isinstance(data, dict):
        raise ValueError("Invalid catalog node")

    # Identity and provenance are checked separately by the importer. The
    # stored reader can refresh stale endpoint aliases in place, so isolate it.
    payload = {"id": "node", "label": "Node", "kind": kind, "data": data}
    try:
        _StoredCatalogObjectIn.model_validate(deepcopy(payload))
    except ValidationError:
        raise ValueError("Unreadable catalog node") from None
    try:
        _CatalogV1In.model_validate(payload)
    except ValidationError:
        if kind in _LEGACY_KINDS:
            return f"legacy.v02.{kind}"
        raise ValueError("No compatible catalog node declaration") from None
    return f"catalog.{kind}"


def _node(kind: str, *, legacy: bool = False) -> dict:
    schema = BUILTIN_SCHEMAS[kind]
    fields, rules = schema.fields, schema.rules
    if legacy and kind == "network":
        fields = tuple(
            replace(f, required=False) if f.path == "network.category" else f for f in fields
        )
    elif legacy and kind in ("project", "runbook"):
        fields = tuple(f for f in fields if f.path in LEGACY_KNOWLEDGE_READ_FIELD_PATHS)
        rules = ()
    return {
        "read_only": legacy,
        **({"allow_stale_access_aliases": True} if legacy else {}),
        "asset": is_asset_kind(kind),
        "unknown_properties": schema.extra,
        "secret_policy": schema.secret_policy,
        "fields": [field_projection(f) | {"required": f.required} for f in fields],
        "rules": [public_rule_name(rule) for rule in rules],
    }


def _catalog_edge(name: str) -> dict:
    rule = RELATIONSHIP_RULES[name]
    return {
        "pairs": [list(pair) for pair in sorted(allowed_endpoint_pairs(name))],
        "inverse": _CATALOG_INVERSE[name],
        "metadata": metadata_json_schema(name),
        "multiplicity": "unique_source_type_target",
        "allow_self": False,
        "predicate": endpoint_predicate_projection(rule.endpoint_predicate_name),
        "constraints": sorted(rule.graph_rules),
    }


def _project_edge(name: str, sources: set[str], targets: set[str]) -> dict:
    same_type = name == "supersedes"
    pinned = name in {"documents", "informed_by"}
    properties = {}
    if pinned:
        properties["target_version"] = RelationIn.model_json_schema()["properties"][
            "target_version"
        ]
    return {
        "pairs": [
            [source, target]
            for source, target in product(sorted(sources), sorted(targets))
            if not same_type or source == target
        ],
        "inverse": _PROJECT_INVERSE[name],
        "metadata": {"type": "object", "additionalProperties": False, "properties": properties},
        "multiplicity": "unique_source_type_target",
        "allow_self": False,
        "same_project_instance": True,
        "same_type": same_type,
        "acyclic_family": next((list(f) for f in _ACYCLIC_FAMILIES if name in f), []),
        "target_version": "pin_existing_until_refreshed" if pinned else "forbidden",
    }


def _row(domain: str, namespace: str, name: str, definition: dict) -> dict:
    return {
        "domain": domain,
        "name": name,
        "type_key": f"{namespace}.{name}",
        "version": REGISTRY_VERSION,
        "definition": definition,
    }


def builtin_types() -> list[dict]:
    """Return fresh, deterministic JSON rows for the built-in type registry."""
    from blockwart.services.project_management import RELATION_TYPES

    rows = [_row("node", "catalog", kind, _node(kind)) for kind in sorted(BUILTIN_SCHEMAS)]
    rows.extend(_row("node", "legacy.v02", k, _node(k, legacy=True)) for k in _LEGACY_KINDS)
    rows.extend(_row("edge", "catalog", n, _catalog_edge(n)) for n in sorted(RELATIONSHIP_RULES))

    for model in (ProjectItemIn, ProjectPageIn, ProjectAccessIn, ProjectRepositoryIn):
        # Exclude command-only input such as new_credential_reference.
        schema = model.model_json_schema(mode="serialization")
        kind = schema["properties"]["kind"]["const"]
        references = {}
        if "related_objects" in schema["properties"]:
            references["related_objects[]"] = sorted(BUILTIN_SCHEMAS)
        if "credential_reference" in schema["properties"]:
            references["credential_reference"] = ["credential_reference"]
        definition = {"json_schema": schema, "catalog_references": references}
        rows.append(_row("record", "project", kind, definition))

    rows.extend(
        _row("project_edge", "project", name, _project_edge(name, *endpoints))
        for name, endpoints in sorted(RELATION_TYPES.items())
    )
    return rows
