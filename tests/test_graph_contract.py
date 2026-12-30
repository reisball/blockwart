"""Frozen input to the 0.3 migration, not a second runtime registry."""

import json
from pathlib import Path

import pytest

from blockwart.domain import references
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    FieldSpec,
    ObjectSchemaError,
    TypeSchema,
    validate_fields,
)
from blockwart.domain.relationships import (
    RELATIONSHIP_RULES,
    RelationshipIntegrityError,
    RelationshipRule,
    allowed_endpoint_pairs,
    validate_relationship_request,
)
from blockwart.services.grant_reach import AUTHORITY_RELATION_TYPES
from blockwart.services.project_management import RELATION_TYPES

FIXTURES = Path(__file__).parent / "fixtures"


def inventory():
    return {
        "catalog_references": {
            kind: {
                f.path: sorted(f.reference_kinds)
                for f in schema.fields
                if f.field_type == "reference"
            }
            for kind, schema in BUILTIN_SCHEMAS.items()
        },
        "catalog_edges": {
            name: {
                "pairs": sorted(f"{a}:{b}" for a, b in allowed_endpoint_pairs(name)),
                "predicate": rule.endpoint_predicate_name,
                "constraints": sorted(rule.graph_rules),
                "metadata": {
                    f.name: [
                        f.json_type,
                        f.required,
                        f.max_length,
                        sorted(f.enum_values),
                        f.item_model.__name__ if f.item_model else None,
                    ]
                    for f in rule.metadata_fields
                },
            }
            for name, rule in RELATIONSHIP_RULES.items()
        },
        # Semantic rules in validate_record, exercised in the project baselines.
        "project_constraints": {
            "acyclic_families": [["blocked_by", "depends_on"], ["precedes"], ["supersedes"]],
            "same_type": ["supersedes"],
            "target_version": ["documents", "informed_by"],
            "allow_self": False,
        },
        "project_edges": {
            name: [sorted(left), sorted(right)] for name, (left, right) in RELATION_TYPES.items()
        },
    }


def test_legacy_graph_inventory():
    expected = json.loads((FIXTURES / "graph_v02.json").read_text(encoding="utf-8"))
    # The 0.2 fixture is immutable. No Project relation or surviving catalog
    # pair may change as part of retiring the standalone catalog kind.
    refs = expected["catalog_references"]
    del refs["decision"]
    for kind in ("device", "host", "system", "service", "project", "runbook"):
        assert refs[kind].pop("related_decisions[]") == ["decision"]
    for relation in ("documents", "related_to", "uses"):
        edge = expected["catalog_edges"][relation]
        edge["pairs"] = [p for p in edge["pairs"] if "decision" not in p.split(":")]
    assert inventory() == expected
    assert set(AUTHORITY_RELATION_TYPES) == {"hosts", "operations_runbook_for"}


def test_new_kind_is_data_not_a_new_table():
    declaration = json.loads((FIXTURES / "graph_license.json").read_text(encoding="utf-8"))
    schema = TypeSchema(
        declaration["kind"], tuple(FieldSpec(**field) for field in declaration["fields"])
    )
    assert schema.kind not in BUILTIN_SCHEMAS
    validate_fields({"product": "Example", "seats": 4}, schema.fields)
    for invalid in ({}, {"product": "Example", "seats": 0}, {"product": "x" * 81}):
        with pytest.raises(ObjectSchemaError):
            validate_fields(invalid, schema.fields)
    pairs = declaration["edge"]["pairs"]
    assert [schema.kind, "service"] in pairs
    assert ["service", schema.kind] not in pairs
    assert [schema.kind, "credential_reference"] not in pairs


def test_example_endpoint_contract(monkeypatch):
    # Exercise the command validator with a test-only declaration. No database
    # or shipped registry accepts these names in 0.2.
    spec = json.loads((FIXTURES / "graph_license.json").read_text(encoding="utf-8"))
    kind, edge = spec["kind"], spec["edge"]
    name = edge["type"]
    assert spec["key"] == f"example.{kind}" and edge["key"] == f"example.{name}"
    assert spec["version"] == edge["version"] == 1
    assert edge["metadata"] == [] and edge["multiplicity"] == "unique_source_type_target"
    assert name not in RELATIONSHIP_RULES
    rule = RelationshipRule(
        relation_type=name,
        from_kinds=frozenset(a for a, _ in edge["pairs"]),
        to_kinds=frozenset(b for _, b in edge["pairs"]),
        description="License coverage",
    )
    monkeypatch.setattr(
        references, "VALID_REFERENCE_KINDS", references.VALID_REFERENCE_KINDS | {kind}
    )
    monkeypatch.setitem(RELATIONSHIP_RULES, name, rule)
    assert allowed_endpoint_pairs(name) == {(kind, "service"), (kind, "system")}
    for target in ("system", "service"):
        assert (
            validate_relationship_request(
                from_ref=f"{kind}:license",
                relation_type=name,
                to_ref=f"{target}:app",
            )
            == {}
        )
    for source, target in (("service", kind), (kind, "credential_reference")):
        with pytest.raises(RelationshipIntegrityError) as exc:
            validate_relationship_request(
                from_ref=f"{source}:first",
                relation_type=name,
                to_ref=f"{target}:second",
            )
        assert exc.value.code == "invalid_relationship_direction"
