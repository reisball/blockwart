"""Frozen input to the 0.3 migration, not a second runtime registry."""

import json
from pathlib import Path

import pytest

from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    FieldSpec,
    ObjectSchemaError,
    TypeSchema,
    validate_fields,
)
from blockwart.domain.relationships import RELATIONSHIP_RULES, allowed_endpoint_pairs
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
        "project_edges": {
            name: [sorted(left), sorted(right)] for name, (left, right) in RELATION_TYPES.items()
        },
    }


def test_legacy_graph_inventory():
    expected = json.loads((FIXTURES / "graph_v02.json").read_text(encoding="utf-8"))
    assert inventory() == expected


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
