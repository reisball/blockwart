"""The version-three declarations cover the frozen input without loading it at runtime."""

import json
from copy import deepcopy
from itertools import product
from pathlib import Path
from typing import get_args

import pytest

from blockwart.db.graph_types import builtin_types, node_type_key
from blockwart.domain.object_schema import (
    BUILTIN_SCHEMAS,
    LEGACY_KNOWLEDGE_READ_FIELD_PATHS,
    public_rule_name,
)
from blockwart.domain.schema_projection import field_projection, minimal_object_data
from blockwart.schemas.project_workspace import ItemType, RecordKind, RelationIn

INVENTORY = json.loads((Path(__file__).parent / "fixtures/graph_v02.json").read_text())
LEGACY = {"network", "project", "runbook"}


@pytest.fixture(scope="module")
def definitions():
    return {row["type_key"]: row["definition"] for row in builtin_types()}


def test_complete_deterministic_registry():
    rows = builtin_types()
    assert rows == json.loads(json.dumps(rows, allow_nan=False)) == builtin_types()
    expected = {
        ("node", "catalog"): set(INVENTORY["catalog_references"]) - {"decision"},
        ("node", "legacy.v02"): LEGACY
        | {"host", "system", "service", "device", "credential_reference"},
        ("edge", "catalog"): set(INVENTORY["catalog_edges"]),
        ("record", "project"): set(get_args(RecordKind)),
        ("project_edge", "project"): set(INVENTORY["project_edges"]),
    }
    assert len(rows) == sum(map(len, expected.values()))
    for row in rows:
        assert set(row) == {"domain", "name", "type_key", "version", "definition"}
        assert row["version"] == 3
        assert isinstance(row["definition"], dict)
        namespace, name = row["type_key"].rsplit(".", 1)
        assert name == row["name"]
        expected[row["domain"], namespace].remove(name)
    rows[0]["definition"]["fields"].clear()
    assert builtin_types()[0]["definition"]["fields"]


@pytest.mark.parametrize("kind", BUILTIN_SCHEMAS)
def test_current_catalog_types_and_reference_paths(definitions, kind):
    node = definitions[f"catalog.{kind}"]
    schema = BUILTIN_SCHEMAS[kind]
    assert not node["read_only"]
    assert node["unknown_properties"] == "allow"
    assert node["rules"] == [public_rule_name(rule) for rule in schema.rules]
    assert node["fields"] == [field_projection(f) | {"required": f.required} for f in schema.fields]
    assert {
        f["path"]: f["reference_kinds"] for f in node["fields"] if f["type"] == "reference"
    } == {
        path: targets for path, targets in INVENTORY["catalog_references"][kind].items()
        if path != "related_decisions[]"
    }
    assert node_type_key(kind, minimal_object_data(kind)) == f"catalog.{kind}"


@pytest.mark.parametrize("kind", sorted(LEGACY))
def test_legacy_read_pins_do_not_upgrade_or_rewrite_data(definitions, kind):
    data = {"schema_version": 1, "extension": {"missing": None}}
    before = deepcopy(data)
    key = node_type_key(kind, data)
    assert key == f"legacy.v02.{kind}"
    assert data == before
    node = definitions[key]
    assert node["read_only"]
    fields = {f["path"]: f for f in node["fields"]}
    if kind == "network":
        assert not fields["network.category"]["required"]
        assert fields["network.category"]["requirement"] == "optional"
        assert "router" in fields["network.category"]["enum"]
    else:
        assert set(fields) == LEGACY_KNOWLEDGE_READ_FIELD_PATHS
        assert node["rules"] == []


def test_retired_catalog_objects_never_get_a_legacy_pin(definitions):
    assert "catalog.decision" not in definitions and "legacy.v02.decision" not in definitions
    with pytest.raises(ValueError, match="Invalid catalog node"):
        node_type_key("decision", {"decision_status": "historical"})


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("other", {}),
        ("project", []),
        ("network", {"network": {"category": "invalid"}}),
        ("runbook", {"schema_version": 2}),
        ("decision", {"health": None}),
        ("project", {"dependencies": []}),
        ("device", {}),
        ("project", {"password": "do-not-echo"}),
    ],
)
def test_incompatible_rows_are_not_given_legacy_pins(kind, data):
    with pytest.raises(ValueError) as exc:
        node_type_key(kind, data)
    assert "do-not-echo" not in str(exc.value)


def test_catalog_edge_inventory(definitions):
    for name, spec in INVENTORY["catalog_edges"].items():
        edge = definitions[f"catalog.{name}"]
        assert edge["inverse"] and not edge["allow_self"]
        assert edge["multiplicity"] == "unique_source_type_target"
        assert sorted(f"{a}:{b}" for a, b in edge["pairs"]) == [
            pair for pair in spec["pairs"] if "decision" not in pair.split(":")
        ]
        assert edge["constraints"] == spec["constraints"]
        assert edge["predicate"]["name"] == spec["predicate"]
        metadata = edge["metadata"]
        assert not metadata["additionalProperties"]
        assert {
            key: [
                field["type"],
                key in metadata.get("required", []),
                field.get("maxLength"),
                field.get("enum", []),
                field.get("items", {}).get("title"),
            ]
            for key, field in metadata["properties"].items()
        } == spec["metadata"]
    assert definitions["catalog.hosts"]["inverse"] == "hosted_by"
    assert definitions["catalog.related_to"]["inverse"] == "related_from"


def test_project_records_describe_stored_fields_not_commands(definitions):
    item = definitions["project.item"]["json_schema"]
    assert item["properties"]["item_type"]["enum"] == list(get_args(ItemType))
    assert item["properties"]["relations"]["maxItems"] == 100
    assert "requirement_revision" in item["$defs"]["EvidenceIn"]["required"]
    assert "body" in definitions["project.page"]["json_schema"]["properties"]
    assert (
        "new_credential_reference" not in definitions["project.access"]["json_schema"]["properties"]
    )
    for name in ("repository", "access"):
        assert definitions[f"project.{name}"]["catalog_references"] == {
            "credential_reference": ["credential_reference"]
        }


def test_project_edge_inventory_and_semantic_restrictions(definitions):
    rules = INVENTORY["project_constraints"]
    version = RelationIn.model_json_schema()["properties"]["target_version"]
    for name, endpoints in INVENTORY["project_edges"].items():
        edge = definitions[f"project.{name}"]
        assert edge["inverse"] and edge["same_project_instance"]
        assert edge["multiplicity"] == "unique_source_type_target"
        assert edge["allow_self"] == rules["allow_self"]
        assert edge["same_type"] == (name in rules["same_type"])
        assert edge["pairs"] == [
            [a, b] for a, b in product(*endpoints) if not edge["same_type"] or a == b
        ]
        assert edge["acyclic_family"] == next(
            (family for family in rules["acyclic_families"] if name in family), []
        )
        pinned = name in rules["target_version"]
        assert edge["metadata"]["properties"] == ({"target_version": version} if pinned else {})
        assert edge["target_version"] == ("pin_existing_until_refreshed" if pinned else "forbidden")
    assert definitions["project.precedes"]["inverse"] == "follows"
