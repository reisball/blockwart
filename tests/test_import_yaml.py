"""Contract checks through the public reviewed-document readers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from blockwart.services import knowledge_planning, source_coverage_manifest
from blockwart.services.decision_migration import (
    DecisionMigrationError,
    load_decision_migration_mapping,
)
from blockwart.services.network_classification import (
    NetworkClassificationError,
    load_network_classification_evidence,
)
from blockwart.services.project_migration import (
    ProjectMigrationError,
    load_project_migration_mapping,
)
from blockwart.services.runbook_migration import (
    RunbookMigrationError,
    load_runbook_migration_mapping,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.mark.parametrize(
    ("reader", "example"),
    [
        (knowledge_planning.load_manifest, "knowledge-plan"),
        (source_coverage_manifest.load_manifest, "source-coverage"),
    ],
)
def test_yaml_manifests_match_valid_json_examples(tmp_path: Path, reader, example: str) -> None:
    source = EXAMPLES / example / "manifest.json"
    path = tmp_path / "manifest.yaml"
    document = json.loads(source.read_text(encoding="utf-8"))
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    assert reader(path) == reader(source)


def test_yaml_mapping_readers_accept_valid_documents(tmp_path: Path) -> None:
    path = tmp_path / "mapping.yaml"
    path.write_text("schema_version: 1\nnetworks: []\n", encoding="utf-8")
    assert load_network_classification_evidence(path) == {}
    path.write_text("version: 1\ndecisions: []\n", encoding="utf-8")
    assert load_decision_migration_mapping(path) == {}
    path.write_text("version: 1\nprojects: []\n", encoding="utf-8")
    assert load_project_migration_mapping(path) == {}
    path.write_text("version: 1\nrunbooks: []\n", encoding="utf-8")
    assert load_runbook_migration_mapping(path) == {}


@pytest.mark.parametrize(
    ("reader", "error", "diagnostic"),
    [
        (
            knowledge_planning.load_manifest,
            knowledge_planning.KnowledgePlanError,
            "invalid_manifest",
        ),
        (
            source_coverage_manifest.load_manifest,
            source_coverage_manifest.SourceCoverageManifestError,
            "invalid_manifest",
        ),
        (
            load_network_classification_evidence,
            NetworkClassificationError,
            "network mapping file is invalid",
        ),
        (
            load_decision_migration_mapping,
            DecisionMigrationError,
            "decision migration mapping is unreadable",
        ),
        (
            load_project_migration_mapping,
            ProjectMigrationError,
            "project migration mapping is unreadable",
        ),
        (
            load_runbook_migration_mapping,
            RunbookMigrationError,
            "runbook migration mapping is unreadable",
        ),
    ],
)
@pytest.mark.parametrize(
    "document",
    [
        "example: 1\nexample: 2\n",
        "nested: {example: 1, example: 2}\n",
        "nested: {<<: {example: 1}, example: 2}\n",
        "? [example]\n: value\n",
        "example: [\n",
    ],
)
def test_yaml_reader_reports_parse_errors_before_schema_validation(
    tmp_path: Path, reader, error, diagnostic: str, document: str
) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text(document, encoding="utf-8")
    with pytest.raises(error) as caught:
        reader(path)
    assert str(caught.value) == diagnostic
    assert isinstance(caught.value.__cause__, yaml.YAMLError)
