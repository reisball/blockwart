"""Synthetic, disposable 0034 sources only."""

import json
from shutil import copyfile
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, text
from test_postgresql_compat_regressions import (
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.graph_preflight import PreflightError, validate_input
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import build_alembic_config


@pytest.fixture(scope="module")
def migrated_template(tmp_path_factory):
    path = tmp_path_factory.mktemp("preflight") / "source.db"
    url = f"sqlite:///{path}"
    command.upgrade(build_alembic_config(url), SOURCE_REVISION)
    return path


@pytest.fixture
def sqlite_source(migrated_template, tmp_path):
    path = copyfile(migrated_template, tmp_path / "source.db")
    engine = create_engine(f"sqlite:///{path}")
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def source(request):
    engine = request.getfixturevalue(getattr(request, "param", "sqlite_source"))
    with engine.connect() as conn:
        conn.execute(
            text("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, provenance_json, data_json) VALUES
            ('p','p1','project','Old project','active','{"source_type":"unknown"}','{}'),
            ('q','q1','project','Other project','active','{"source_type":"unknown"}','{}'),
            ('r','r1','runbook','Old runbook','active','{"source_type":"unknown"}','{}')
        """)
        )
        conn.execute(
            text("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, provenance_json, data_json, lifecycle, health)
            VALUES ('h','h1','host','Host','active',
                    '{"source_type":"unknown"}','{}','active','healthy')
        """)
        )
        yield conn


def _record(conn, identity, data, *, instance="p1", previous=None):
    values = {
        "id": identity,
        "instance": instance,
        "kind": data["kind"],
        "raw": json.dumps(data),
        "version": 1 if previous is None else 2,
    }
    conn.execute(
        text("""
        INSERT INTO project_records
        (id, project_instance_id, kind, data_json, version, created_at, updated_at)
        VALUES (:id,:instance,:kind,:raw,:version,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
    """),
        values,
    )
    for version, payload in enumerate([data] if previous is None else [previous, data], 1):
        conn.execute(
            text("""
            INSERT INTO project_record_versions
            (entry_id,version,data_json,author_id,author_label,origin,created_at)
            VALUES (:id,:version,:raw,'u','User','api',CURRENT_TIMESTAMP)
        """),
            {"id": identity, "raw": json.dumps(payload), "version": version},
        )


def _object_data(conn, identity, data):
    conn.execute(
        text("UPDATE catalog_objects SET data_json=:raw WHERE id=:id"),
        {"id": identity, "raw": json.dumps(data)},
    )


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
@pytest.mark.parametrize("identity", ["p", "r"])
def test_legacy_knowledge_cannot_import_retired_links(source, identity):
    data = {"related_decisions": ["decision:old"]}
    _object_data(source, identity, data)
    with pytest.raises(PreflightError) as raised:
        validate_input(source)
    assert "decision:old" not in str(raised.value)
    assert json.loads(source.scalar(
        text("SELECT data_json FROM catalog_objects WHERE id=:key"), {"key": identity}
    )) == data


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
def test_preserves_legacy_and_deleted_project_history(source):
    _object_data(source, "q", {"related_assets": ["host:h"], "notes": "host:not-a-link"})
    _object_data(source, "r", {"applies_to": "legacy free text"})
    old, task, page = (str(uuid4()) for _ in range(3))
    _record(source, old, {"kind": "item", "title": "Gone", "related_objects": ["host:gone"]})
    source.execute(text("DELETE FROM catalog_objects WHERE id='p'"))
    source.execute(
        text("""
        INSERT INTO catalog_objects(id,instance_id,kind,label,status,provenance_json,data_json)
        VALUES ('p','p2','project','Replacement','active','{"source_type":"unknown"}','{}')
    """)
    )
    _record(
        source,
        task,
        {"kind": "item", "title": "Now", "related_objects": ["host:h"]},
        previous={"kind": "item", "title": "Then", "related_objects": ["host:gone"]},
        instance="p2",
    )
    _record(
        source,
        page,
        {
            "kind": "page",
            "title": "Notes",
            "body": "host:gone",
            "relations": [{"relation": "documents", "target_id": task, "target_version": 1}],
        },
        instance="p2",
    )
    source.commit()
    with source.begin() as txn:
        source.execute(
            text(
                "SET TRANSACTION READ ONLY"
                if source.dialect.name == "postgresql"
                else "PRAGMA query_only=ON"
            )
        )
        validate_input(source)
        assert txn.is_active
        assert (
            source.scalar(
                text("SELECT project_instance_id FROM project_records WHERE id=:id"), {"id": old}
            )
            == "p1"
        )
        assert source.scalar(text("SELECT data_json FROM catalog_objects WHERE id='p'")) == "{}"
        if source.dialect.name == "sqlite":
            source.execute(text("PRAGMA query_only=OFF"))


@pytest.mark.parametrize(
    "identity,data",
    [
        ("p", {"related_assets": ["host:private"]}),
        ("p", {"related_assets": ["runbook:r"]}),
        ("p", {"related_projects": ["private"]}),
        ("r", {"supersedes": ["runbook:h"]}),
        ("h", {"related_projects": ["project:private"]}),
        ("h", {"credential_references": ["credential_reference:private"]}),
        ("h", {"auth": {"credential_references": ["credential_reference:private"]}}),
        ("h", {"dependencies": {"upstream": ["host:h"]}}),
    ],
)
def test_bad_declared_reference_is_redacted(source, identity, data):
    _object_data(source, identity, data)
    with pytest.raises(ValueError, match="Invalid graph source") as error:
        validate_input(source)
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE catalog_objects SET label=' ' WHERE id='h'",
        "UPDATE catalog_objects SET instance_id='' WHERE id='h'",
        "UPDATE catalog_objects SET provenance_json='[]' WHERE id='p'",
        "DELETE FROM object_revision_clocks WHERE object_id='p'",
        "INSERT INTO relationships(from_ref,relation_type,to_ref) "
        "VALUES ('host:h','hosts','service:private')",
    ],
)
def test_invalid_catalog(source, sql):
    source.execute(text(sql))
    with pytest.raises(ValueError, match="Invalid graph source") as error:
        validate_input(source)
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "fault",
    [
        "other_project",
        "missing",
        "self",
        "cycle",
        "parent_cycle",
        "forbidden_pin",
        "wrong_type",
        "no_pin",
        "future_pin",
        "catalog_ref",
        "credential",
        "wrong_owner",
        "event",
        "history",
        "kind",
        "shape",
        "duplicate_page_edge",
        "short_code",
    ],
)
def test_invalid_workspace(source, fault):
    a, b = str(uuid4()), str(uuid4())
    edge = {"relation": "depends_on", "target_id": b}
    task = {"kind": "item", "title": "Task", "relations": [edge]}
    other = {"kind": "item", "title": "Other"}
    if fault == "self":
        edge["target_id"] = a
    if fault == "cycle":
        task["item_type"] = "blocker"
        other["relations"] = [{"relation": "blocked_by", "target_id": a}]
    if fault == "parent_cycle":
        task["parent_id"], other["parent_id"] = b, a
    if fault == "forbidden_pin":
        edge["target_version"] = 1
    if fault == "duplicate_page_edge":
        task["kind"] = "page"
        edge.update(relation="documents", target_version=1)
        task["relations"].append(edge)
    if fault == "wrong_type":
        other["kind"] = "page"
    if fault in {"no_pin", "future_pin"}:
        task["kind"] = "page"
        edge["relation"] = "documents"
        if fault == "future_pin":
            edge["target_version"] = 2
    if fault == "catalog_ref":
        task["related_objects"] = ["host:private"]
    if fault == "credential":
        task = {"kind": "access", "title": "Access", "credential_reference": "host:h"}
    if fault == "shape":
        task["relations"] = ["private"]
    if fault == "short_code":
        edge["target_id"] = "TASK-00002"
    _record(source, a, task, instance="h1" if fault == "wrong_owner" else "p1")
    if fault != "missing":
        _record(source, b, other, instance="q1" if fault == "other_project" else "p1")
    if fault == "event":
        source.execute(
            text("""
            INSERT INTO project_record_events
            (id,project_instance_id,record_id,kind,data_json,author_id,author_label,origin,created_at)
            VALUES ('e','q1',:id,'comment','{}','u','User','api',CURRENT_TIMESTAMP)
        """),
            {"id": a},
        )
    if fault == "history":
        source.execute(text("UPDATE project_records SET version=2 WHERE id=:id"), {"id": a})
    if fault == "kind":
        source.execute(text("UPDATE project_records SET kind='page' WHERE id=:id"), {"id": a})
    if fault == "short_code":
        source.execute(
            text("UPDATE project_records SET short_code='TASK-00002' WHERE id=:id"), {"id": b}
        )
    with pytest.raises(ValueError, match="Invalid graph source: project") as error:
        validate_input(source)
    assert "private" not in str(error.value)


def test_evidence_keeps_requirement_revision_distinct_from_current_shape(source):
    requirement = str(uuid4())
    initial = {
        "kind": "item",
        "title": "Design",
        "item_type": "requirement",
        "criteria": [{"id": "old", "description": "Original criterion"}],
    }
    now = {**initial, "criteria": [{"id": "new", "description": "Replacement criterion"}]}
    _record(source, requirement, now, previous=initial)
    source.execute(text("UPDATE project_records SET requirement_revision=2"))
    evidence = {
        "kind": "item",
        "title": "Observation",
        "item_type": "evidence",
        "evidence": {
            "requirement_id": requirement,
            "requirement_revision": 1,
            "criteria": ["old"],
            "outcome": "pass",
            "subject": "Design",
            "scope": "Example",
            "source_url": "https://example.org",
            "observed_at": "2026-10-23T10:00:00Z",
        },
    }
    _record(source, str(uuid4()), evidence)
    validate_input(source)
    evidence["evidence"]["criteria"] = ["new"]
    _record(source, str(uuid4()), evidence)
    with pytest.raises(ValueError, match="Invalid graph source: project"):
        validate_input(source)


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
@pytest.mark.parametrize("identity,field", [("p", "related_assets"), ("r", "applies_to")])
def test_legacy_mixed_list_validates_only_typed_links(source, identity, field):
    data = {field: ["entire fleet", "host:h"]}
    _object_data(source, identity, data)
    validate_input(source)
    assert source.scalar(
        text("SELECT data_json FROM catalog_objects WHERE id=:id"), {"id": identity}
    ) == json.dumps(data)
    for invalid in ("host:missing", "project:q"):
        _object_data(source, identity, {field: ["entire fleet", invalid]})
        with pytest.raises(ValueError, match="Invalid graph source"):
            validate_input(source)


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
@pytest.mark.parametrize("kind", ["access", "repository"])
def test_empty_optional_workspace_credential_is_absent(source, kind):
    data = {"kind": kind, "title": "Access", "credential_reference": ""}
    if kind == "repository":
        data.update(owner="example", name="repo")
    _record(source, str(uuid4()), data)
    validate_input(source)
    _record(source, str(uuid4()), {**data, "credential_reference": "credential_reference:missing"})
    with pytest.raises(ValueError, match="Invalid graph source: project"):
        validate_input(source)


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
def test_audit_record_uuid_is_not_evidence_for_replacement_project(source):
    from blockwart.db.graph_migration import _unbound_audit

    key = str(uuid4())
    _record(source, key, {"kind": "item", "title": "Original task"})
    source.execute(
        text("""
        INSERT INTO audit_events(object_id, action, actor, summary, details_json)
        VALUES ('p','project_record_save','u','saved',:data)
    """),
        {"data": json.dumps({"event": "project_record_save", "version": 1, "record_id": key})},
    )
    assert _unbound_audit(source) == 0
    source.execute(text("DELETE FROM catalog_objects WHERE id='p'"))
    assert _unbound_audit(source) == 1
    source.execute(
        text("""
        INSERT INTO catalog_objects(id,instance_id,kind,label,status,provenance_json,data_json)
        VALUES ('p','p2','project','Replacement','active','{"source_type":"unknown"}','{}')
    """)
    )
    assert _unbound_audit(source) == 1
    assert source.scalar(text("SELECT project_instance_id FROM project_records")) == "p1"


@pytest.mark.parametrize("source", ["sqlite_source", "migrated_pg_engine"], indirect=True)
def test_audit_record_edits_use_record_version_not_payload_version(source):
    from sqlalchemy.orm import Session

    from blockwart.db.graph_migration import _unbound_audit
    from blockwart.services.audit import add_audit_event

    key = str(uuid4())
    _record(
        source,
        key,
        {"kind": "item", "title": "Edited"},
        previous={"kind": "item", "title": "Original"},
    )
    with Session(source) as session:
        for version in (1, 2):
            add_audit_event(
                session,
                object_id="p",
                action="project_record_save",
                actor="u",
                details={"record_id": key, "kind": "item", "version": version},
            )
        session.flush()
        assert _unbound_audit(source) == 0
        source.execute(text("UPDATE catalog_objects SET instance_id='p2' WHERE id='p'"))
        assert _unbound_audit(source) == 2


def test_location_uses_schema_not_arbitrary_legacy_keys(source):
    _object_data(source, "p", {"related_assets": [{"private key": "host:private"}]})
    with pytest.raises(PreflightError) as error:
        validate_input(source)
    assert error.value.stage == "catalog_identity_and_references"
    assert error.value.object_id == "p"
    assert error.value.field == "data.related_assets[0]"
    assert "private" not in str(error.value)


def test_location_only_uses_public_ids(source):
    _object_data(source, "p", {"related_assets": ["host:private"]})
    source.execute(text("UPDATE catalog_objects SET id='private value' WHERE id='p'"))
    with pytest.raises(PreflightError) as error:
        validate_input(source)
    assert error.value.object_id is error.value.field is None
    assert "private" not in str(error.value)


def test_workspace_location_uses_validated_owner_and_record_id(source):
    key = str(uuid4())
    _record(source, key, {"kind": "item", "title": "Private", "related_objects": ["host:gone"]})
    with pytest.raises(PreflightError) as error:
        validate_input(source)
    assert error.value.stage == "project_records_and_history"
    assert error.value.object_id == "p"
    assert error.value.field == f"records[{key}].related_objects[0]"
    assert "gone" not in str(error.value)
