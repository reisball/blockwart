"""Read-only domain checks for a frozen, structurally verified 0034 source."""

import json
import re
from collections import defaultdict
from contextlib import contextmanager
from graphlib import TopologicalSorter
from uuid import UUID

from sqlalchemy import Connection, select, text
from sqlalchemy.orm import Session

from blockwart.db.graph_storage import _validate_source
from blockwart.db.graph_types import _ACYCLIC_FAMILIES
from blockwart.domain.object_schema import BUILTIN_SCHEMAS, _resolve_values
from blockwart.domain.relationships import (
    EndpointDescriptor,
    dependency_relationships_from_data,
    iter_typed_reference_strings,
    resolve_reference,
    validate_relationship,
)
from blockwart.models import CatalogObject, ProjectRecord
from blockwart.schemas.project_workspace import RECORD_ADAPTER
from blockwart.schemas.v1 import MAX_OBJECT_ID_LENGTH, OBJECT_ID_PATTERN
from blockwart.services.commands import CommandError
from blockwart.services.project_management import RELATION_TYPES, _requirement_at_revision
from blockwart.services.record_integrity import read_catalog_record_data

_NODES = "catalog_nodes_and_relationships"
_CATALOG = "catalog_identity_and_references"
_PROJECTS = "project_records_and_history"


class PreflightError(ValueError):
    """Only public identifiers and schema-derived locations, never rejected input."""

    def __init__(self, stage: str, object_id: str | None, field: str | None):
        super().__init__(f"Invalid graph source: {stage.replace('_', ' ')}")
        self.stage = stage
        self.object_id = None
        self.field = None
        if (
            isinstance(object_id, str)
            and len(object_id) <= MAX_OBJECT_ID_LENGTH
            and re.fullmatch(OBJECT_ID_PATTERN, object_id)
        ):
            self.object_id = object_id
            self.field = field


@contextmanager
def _checking(stage: str, object_id: str | None = None, field: str | None = None):
    try:
        yield
    except PreflightError:
        raise
    except (ValueError, CommandError, TypeError, KeyError, AttributeError, RecursionError):
        # Domain errors and Pydantic diagnostics can include protected input.
        raise PreflightError(stage, object_id, field) from None


def validate_input(conn: Connection, *, verify_pins: bool = False) -> None:
    """Reject ambiguous live bindings without echoing payloads or changing the transaction."""
    with _checking(_NODES):
        # Use the same stored-data pins and collection checks as the DDL step.
        pins = _validate_source(conn)
        if verify_pins:
            # Only upgrades have pins. A readable legacy fallback must not be
            # repinned as a current, writable declaration it no longer meets.
            stored = dict(conn.execute(text("SELECT id, graph_type FROM catalog_objects")).all())
            if any(stored[p["id"]] != p["key"] for p in pins):
                raise ValueError("incompatible catalog pin")
        legacy = {p["id"] for p in pins if p["key"].startswith("legacy.")}
    with Session(bind=conn, autoflush=False, join_transaction_mode="rollback_only") as session:
        with _checking(_CATALOG):
            endpoints, instances = _catalog(session, legacy)
        with _checking(_PROJECTS):
            _projects(session, endpoints, instances)


def _catalog(session, legacy):
    endpoints = {}
    instances = {}
    clocks = dict(
        session.execute(text("SELECT object_id, revision FROM object_revision_clocks")).all()
    )
    for row in session.scalars(select(CatalogObject)):
        record = read_catalog_record_data(row)
        if (
            record.record_state != "valid"
            or not row.label.strip()
            or not row.instance_id.strip()
            or row.id in endpoints
            or row.instance_id in instances
            or row.revision < 1
            or clocks.get(row.id) != row.revision
        ):
            raise ValueError
        endpoints[row.id] = EndpointDescriptor(row.kind, record.data)
        instances[row.instance_id] = (row.kind, row.id)

    for identity, endpoint in endpoints.items():
        data = endpoint.data
        for path, kinds in _reference_paths(endpoint).items():
            for field, value in _references(endpoint, path, identity in legacy):
                with _checking(_CATALOG, identity, field):
                    ref = resolve_reference(value, endpoints, location=path)
                    if ref.kind not in kinds:
                        raise ValueError
        with _checking(_CATALOG, identity, "data.dependencies"):
            for edge in dependency_relationships_from_data(
                owner_ref=f"{endpoint.kind}:{identity}", data=data
            ):
                validate_relationship(**edge, endpoints=endpoints)
    return endpoints, instances


def _reference_paths(endpoint):
    paths = {
        field.path: field.reference_kinds
        for field in BUILTIN_SCHEMAS[endpoint.kind].fields
        if field.reference_kinds
    }
    # Responsibility grants read all three paths even on covered kinds
    # where they are extension fields rather than declared service fields.
    if endpoint.kind in {"host", "system", "service", "runbook"}:
        credentials = frozenset({"credential_reference"})
        paths["credential_references[]"] = credentials
        if isinstance(endpoint.data.get("auth"), dict):
            paths["auth.credential_references[]"] = credentials
        if isinstance(endpoint.data.get("access_methods"), list):
            paths["access_methods[].credential_references[]"] = credentials
    return paths


def _references(endpoint, path, legacy):
    # The 0.2 knowledge reader allows free-form scalars and structured
    # entries in declared link fields. Do not scan unrelated prose.
    loose = legacy and endpoint.kind in {"project", "runbook"} and "." not in path
    if loose and path.endswith("[]"):
        raw = endpoint.data.get(path.removesuffix("[]"))
        if not isinstance(raw, list):
            for ref in iter_typed_reference_strings(raw):
                yield f"data.{path.removesuffix('[]')}", ref
            return
    # Resolved paths contain declared schema keys and numeric indices only.
    # Do not include arbitrary keys inside a legacy structured entry.
    for field, value in _resolve_values(endpoint.data, path):
        # A bare public ID in a list is ambiguous; never guess its kind.
        # Legacy prose and structured entries may contain real typed links.
        if loose and not (isinstance(value, str) and re.fullmatch(OBJECT_ID_PATTERN, value)):
            for ref in iter_typed_reference_strings(value):
                yield field, ref
        else:
            yield field, value


def _projects(session, endpoints, instances):
    records = {}
    groups = defaultdict(dict)
    for row in session.scalars(select(ProjectRecord)):
        if (
            str(UUID(row.id)) != row.id
            or row.id in records
            or not row.project_instance_id.strip()
            or row.version < 1
            or row.requirement_revision < 1
            or (
                row.project_instance_id in instances
                and instances[row.project_instance_id][0] != "project"
            )
        ):
            raise ValueError
        data = json.loads(row.data_json)
        if RECORD_ADAPTER.validate_python(data, strict=True).kind != row.kind:
            raise ValueError
        records[row.id] = row
        groups[row.project_instance_id][row.id] = data

    # Every save appends an immutable version, including the first one.
    # History may mention removed objects: never resolve its public references.
    revisions = defaultdict(int)
    for entry, version, raw in session.execute(
        text(
            "SELECT entry_id, version, data_json FROM project_record_versions "
            "ORDER BY entry_id, version"
        )
    ):
        row = records[entry]
        if version != revisions[entry] + 1 or version > row.version:
            raise ValueError
        if version == row.version and json.loads(raw) != groups[row.project_instance_id][entry]:
            raise ValueError
        revisions[entry] = version
    if any(revisions[key] != row.version for key, row in records.items()):
        raise ValueError
    for instance, key in session.execute(
        text("SELECT project_instance_id, record_id FROM project_record_events")
    ):
        if records[key].project_instance_id != instance:
            raise ValueError

    for instance, graph in groups.items():
        # Deleting a project in 0.2 retains its records, versions and events.
        # A replacement with the same public ID is NOT their owner.
        if instance in instances:
            _workspace(session, graph, records, endpoints, instances[instance][1])


def _workspace(session, graph, records, endpoints, project_id):
    # validate_record is a write command validator: it would fill missing pins,
    # check present-day assignment eligibility and rescan the project per row.
    # Use its relation registry and historical criterion lookup on stored data.
    types = {
        key: data.get("item_type", "task") if data["kind"] == "item" else data["kind"]
        for key, data in graph.items()
    }
    hierarchy = TopologicalSorter()
    families = {family: TopologicalSorter() for family in _ACYCLIC_FAMILIES}
    for key, data in graph.items():
        # The record key has already passed canonical UUID validation.
        for index, value in enumerate(data.get("related_objects", [])):
            with _checking(_PROJECTS, project_id, f"records[{key}].related_objects[{index}]"):
                resolve_reference(value, endpoints, location="related_objects")
        credential = data.get("credential_reference")
        if credential:
            with _checking(_PROJECTS, project_id, f"records[{key}].credential_reference"):
                ref = resolve_reference(credential, endpoints, location="credential_reference")
                if ref.kind != "credential_reference":
                    raise ValueError
        for github in data.get("github_references", []):
            if types[github["repository_id"]] != "repository":
                raise ValueError
        parent = data.get("parent_id")
        if parent:
            if graph[parent]["kind"] != "item":
                raise ValueError
            if types[key] in {"use_case", "requirement_group", "requirement"}:
                if types[parent] != "use_case" and not (
                    types[key] != "use_case" and types[parent] == "requirement_group"
                ):
                    raise ValueError
            hierarchy.add(key, parent)
        seen = set()
        for edge in data.get("relations", []):
            name, target = edge["relation"], edge["target_id"]
            if (name, target) in seen:
                raise ValueError
            seen.add((name, target))
            left, right = RELATION_TYPES[name]
            if key == target or types[key] not in left or types[target] not in right:
                raise ValueError
            if name == "supersedes" and types[key] != types[target]:
                raise ValueError
            version = edge.get("target_version")
            if name in {"documents", "informed_by"}:
                if version is None or version > records[target].version:
                    raise ValueError
            elif version is not None:
                raise ValueError
            for family, dag in families.items():
                if name in family:
                    dag.add(key, target)

        evidence = data.get("evidence")
        if evidence:
            target = evidence["requirement_id"]
            revision = evidence["requirement_revision"]
            if types[target] != "requirement" or revision > records[target].requirement_revision:
                raise ValueError
            criteria = _requirement_at_revision(session, records[target], revision)
            if not set(evidence["criteria"]) <= {c["id"] for c in criteria}:
                raise ValueError

    # prepare detects cycles without recursive walks; families are independent.
    for dag in (hierarchy, *families.values()):
        dag.prepare()
