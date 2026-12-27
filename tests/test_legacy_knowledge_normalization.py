"""Normalize knowledge imported from real pre-graph 0034 rows."""

import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_postgresql_compat_regressions import (
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.graph_history import GRAPH_AUDIT
from blockwart.db.graph_storage import install_graph_storage
from blockwart.models import AuditEvent, CatalogObject
from blockwart.services import decision_migration, project_migration, runbook_migration


@pytest.fixture(
    params=[
        ("project", project_migration, {"category": "implementation", "project_status": "planned"}),
        ("decision", decision_migration, {"decision_status": "proposed"}),
        ("runbook", runbook_migration, {"runbook_status": "draft", "approval_required": False}),
    ],
    ids=["project", "decision", "runbook"],
)
def legacy_case(request, migrated_pg_engine):  # noqa: F811
    kind, service, patch = request.param
    before = {"schema_version": 1, "notes": "Preserve legacy notes."}
    with Session(migrated_pg_engine) as session, session.begin():
        session.add(
            CatalogObject(
                id="legacy",
                kind=kind,
                label="Original label",
                summary="Original summary",
                status="inactive",
                provenance_json='{"source_type": "manual", "manual_override": true}',
                data_json=json.dumps(before),
                revision=7,
            )
        )
    fingerprint = getattr(service, f"{kind}_data_sha256")(before)
    mapping = {"legacy": {"expected_data_sha256": fingerprint, "data_patch": patch}}
    build = getattr(service, f"build_{kind}_migration_plan")
    apply = getattr(service, f"apply_{kind}_migration_plan")
    return migrated_pg_engine, kind, before | patch, mapping, build, apply


@pytest.mark.parametrize("graph", [False, True], ids=["0034", "graph"])
def test_normalization_preserves_identity_metadata_and_audit(legacy_case, graph):
    engine, kind, expected, mapping, build, apply = legacy_case
    pin = text("SELECT graph_type FROM catalog_objects")
    if graph:
        with engine.begin() as conn:
            install_graph_storage(conn)
            assert conn.scalar(pin) == f"legacy.v02.{kind}"

    with Session(engine) as session, session.begin():
        row = session.get(CatalogObject, "legacy")
        metadata = {
            c.name: getattr(row, c.name)
            for c in CatalogObject.__table__.columns
            if c.name not in {"data_json", "revision", "updated_at"}
        }
        plan = build(session, mapping)
        assert not plan.diagnostics and len(plan.changes) == 1
        assert apply(session, plan) == 1

    with Session(engine) as session:
        row = session.get(CatalogObject, "legacy")
        assert json.loads(row.data_json) == expected
        assert row.revision == 8
        assert {k: getattr(row, k) for k in metadata} == metadata
        if graph:
            assert session.scalar(pin) == f"catalog.{kind}"
            assert session.scalar(select(GRAPH_AUDIT.c.object_instance_id)) == row.instance_id
        audit = session.scalars(select(AuditEvent)).one()
        assert audit.action == f"{kind}_normalize"
        assert audit.actor == f"{kind}-migration"
        details = json.loads(audit.details_json)
        assert details["object_ref"] == f"{kind}:legacy"
        if kind == "runbook":
            assert details["plan_digest"] == plan.plan_digest


@pytest.mark.parametrize("replace", [False, True], ids=["revision", "instance"])
def test_normalization_rejects_stale_plan_with_identical_data(legacy_case, replace):
    engine, kind, _, mapping, build, apply = legacy_case
    with engine.begin() as conn:
        install_graph_storage(conn)
    with Session(engine) as session:
        cached = session.get(CatalogObject, "legacy")
        plan = build(session, mapping)
        assert not plan.diagnostics and len(plan.changes) == 1
        with Session(engine) as writer, writer.begin():
            row = writer.get(CatalogObject, "legacy")
            if replace:
                writer.delete(row)
                writer.flush()
                writer.add(
                    CatalogObject(
                        id="legacy",
                        kind=kind,
                        label="More recent label",
                        status="active",
                        data_json=cached.data_json,
                        revision=cached.revision,
                    )
                )
            else:
                row.label = "More recent label"
                row.revision += 1
        with pytest.raises(RuntimeError, match="changed after planning"):
            apply(session, plan)
        assert not session.scalar(select(GRAPH_AUDIT.c.id))
    with Session(engine) as session:
        assert session.get(CatalogObject, "legacy").label == "More recent label"
