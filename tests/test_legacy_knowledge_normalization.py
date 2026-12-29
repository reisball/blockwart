"""Normalize knowledge imported from real pre-graph 0034 rows."""

import json

import pytest
import yaml
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_postgresql_compat_regressions import (
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.cli import database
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


def _normalization_state(engine, kind):
    with Session(engine) as session:
        return (
            session.execute(
                select(CatalogObject.id, CatalogObject.data_json, CatalogObject.revision)
                .where(CatalogObject.kind == kind)
                .order_by(CatalogObject.id)
            ).all(),
            session.scalars(
                select(AuditEvent.id).where(AuditEvent.action == f"{kind}_normalize")
            ).all(),
            session.scalars(select(GRAPH_AUDIT.c.id)).all(),
        )


@pytest.mark.parametrize("change", ["delete", "replace", "unchanged"])
def test_normalization_rechecks_and_locks_batch_references(legacy_case, change):
    engine, kind, expected, mapping, build, apply = legacy_case
    field = "related_assets" if kind == "project" else "applies_to"
    mapping["second"] = {
        **mapping["legacy"],
        "data_patch": {**mapping["legacy"]["data_patch"], field: ["system:demo"]},
    }

    def asset(kind):
        return CatalogObject(
            id="demo",
            kind=kind,
            label="Demo",
            status="active",
            lifecycle="active",
            health="unknown",
            data_json='{"schema_version": 1}',
        )

    with Session(engine) as setup, setup.begin():
        setup.add(asset("system"))
        setup.add(
            CatalogObject(
                id="second",
                kind=kind,
                label="Another record",
                status="active",
                data_json=setup.get(CatalogObject, "legacy").data_json,
                revision=3,
            )
        )
    with engine.begin() as conn:
        install_graph_storage(conn)

    with Session(engine) as session, session.begin():
        cached = session.get(CatalogObject, "demo")
        plan = build(session, mapping)
        assert not plan.diagnostics and len(plan.changes) == 2
        if change != "unchanged":
            with Session(engine) as writer, writer.begin():
                writer.delete(writer.get(CatalogObject, "demo"))
                if change == "replace":
                    writer.flush()
                    writer.add(asset("host"))
            assert cached.kind == "system"
            before = _normalization_state(engine, kind)
            with pytest.raises(RuntimeError, match="changed after planning"):
                apply(session, plan)
        else:
            assert apply(session, plan) == 2
            with Session(engine) as writer, pytest.raises(OperationalError) as error:
                writer.execute(
                    text(
                        "SELECT id FROM catalog_objects WHERE id = 'demo' FOR NO KEY UPDATE NOWAIT"
                    )
                )
            assert error.value.orig.pgcode == "55P03"  # lock_not_available

    after = _normalization_state(engine, kind)
    if change != "unchanged":
        assert after == before
    else:
        rows, audits, graph_audits = after
        assert [(json.loads(data), rev) for _, data, rev in rows] == [
            (expected, 8),
            (expected | {field: ["system:demo"]}, 4),
        ]
        assert len(audits) == len(graph_audits) == 2


@pytest.mark.parametrize("duplicate", ["patch", "field"])
def test_reviewed_yaml_rejects_duplicate_keys_before_preview_or_apply(
    legacy_case, duplicate, tmp_path, capsys
):
    engine, kind, expected, mapping, _, _ = legacy_case
    with engine.begin() as conn:
        install_graph_storage(conn)
    before = _normalization_state(engine, kind)
    path = tmp_path / "mapping.yaml"
    entry = {"object_id": "legacy", **mapping["legacy"]}
    valid = yaml.safe_dump({"version": 1, f"{kind}s": [entry]}, sort_keys=False)
    key = "data_patch" if duplicate == "patch" else f"{kind}_status"
    indent = "  " if duplicate == "patch" else "    "
    marker = f"{indent}{key}:"
    assert valid.count(marker) == 1
    path.write_text(valid.replace(marker, f"{marker} invalid\n{marker}"))
    common = [
        "--database-url",
        engine.url.render_as_string(hide_password=False),
        "--mapping",
        str(path),
        f"{kind}s",
    ]
    for options in ([], ["--apply"]):
        assert database.main(common + options) == 1
        assert f"database_{kind}s_error=failed" in capsys.readouterr().err
        assert _normalization_state(engine, kind) == before

    path.write_text(valid)
    assert database.main(common) == 0
    assert _normalization_state(engine, kind) == before
    assert database.main([*common, "--apply"]) == 0
    rows, audits, graph_audits = _normalization_state(engine, kind)
    assert json.loads(rows[0].data_json) == expected
    assert rows[0].revision == 8
    assert len(audits) == len(graph_audits) == 1
