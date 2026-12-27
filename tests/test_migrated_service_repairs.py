"""Operational repairs on 0034 documents pinned by the real graph installer."""

import json

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_endpoint_alias_recovery import _store_stale_alias
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.graph_storage import install_graph_storage
from blockwart.domain.relationships import RelationshipIntegrityError
from blockwart.services.catalog import create_relationship
from blockwart.services.interface_migration import (
    apply_interface_migration_plan,
    build_interface_migration_plan,
)
from blockwart.services.placement_migration import (
    apply_placement_migration_plan,
    build_placement_migration_plan,
)

pytestmark = PG_SKIP


def _migrate(engine, *, unassigned=False):
    with Session(engine) as session:
        service = _store_stale_alias(session)
        if unassigned:
            data = json.loads(service.data_json)
            data["placement"] = {"state": "unassigned", "reason": "Awaiting placement"}
            service.data_json = json.dumps(data)
        session.execute(
            text("""
            INSERT INTO catalog_objects(id, instance_id, kind, label, status,
                                           lifecycle, health, data_json)
            VALUES ('h', 'h1', 'host','Host','active','active','healthy','{}')
        """)
        )
        session.commit()
        before = (service.instance_id, service.revision, service.provenance_json)
    with engine.begin() as conn:
        install_graph_storage(conn)
        assert (
            conn.scalar(text("select graph_type from catalog_objects where id='app'"))
            == "legacy.v02.service"
        )
    return before


def _repair(session):
    plan = build_interface_migration_plan(session)
    assert apply_interface_migration_plan(session, plan) == 1
    assert not build_interface_migration_plan(session).changes


def test_apply_interfaces_promotes_migrated_service(migrated_pg_engine):  # noqa: F811
    instance, revision, provenance = _migrate(migrated_pg_engine)
    with Session(migrated_pg_engine) as session, session.begin():
        _repair(session)
        assert session.execute(
            text("""
            SELECT instance_id,revision,provenance_json,graph_type,
                   graph_properties->'access_methods'->0->>'endpoint'
            FROM catalog_objects WHERE id='app'
        """)
        ).one() == (instance, revision + 1, provenance, "catalog.service", "https://new.example")
        assert (
            session.scalar(
                text("SELECT count(*) FROM audit_events WHERE action='interface_normalize'")
            )
            == 1
        )


def test_placement_plan_requires_interface_repair_first(migrated_pg_engine):  # noqa: F811
    _migrate(migrated_pg_engine)
    with Session(migrated_pg_engine) as session, session.begin():
        plan = build_placement_migration_plan(session)
        assert "interface_normalization_required" in {item.code for item in plan.diagnostics}
        _repair(session)
        assert apply_placement_migration_plan(session, build_placement_migration_plan(session)) == 1


def test_assignment_requires_interface_repair_first(migrated_pg_engine):  # noqa: F811
    _migrate(migrated_pg_engine, unassigned=True)
    links = dict(from_ref="host:h", relation_type="hosts", to_ref="service:app")
    with Session(migrated_pg_engine) as session, session.begin():
        with pytest.raises(RelationshipIntegrityError, match="interfaces"):
            create_relationship(session, **links)
        assert session.scalar(text("SELECT count(*) FROM relationships")) == 0
        _repair(session)
        create_relationship(session, **links)
        assert session.scalar(text("SELECT count(*) FROM relationships")) == 1
        assert "placement" not in session.scalar(
            text("SELECT graph_properties FROM catalog_objects WHERE id='app'")
        )


@pytest.mark.parametrize("operation", ["interfaces", "placements"])
def test_service_plan_rejects_later_revision(migrated_pg_engine, operation):  # noqa: F811
    from blockwart.services.interface_migration import InterfaceMigrationError
    from blockwart.services.placement_migration import PlacementMigrationError

    _migrate(migrated_pg_engine)
    if operation == "placements":
        with Session(migrated_pg_engine) as repair_session, repair_session.begin():
            _repair(repair_session)
    with Session(migrated_pg_engine) as session, session.begin():
        if operation == "placements":
            plan = build_placement_migration_plan(session)
            apply, error = apply_placement_migration_plan, PlacementMigrationError
        else:
            plan = build_interface_migration_plan(session)
            apply, error = apply_interface_migration_plan, InterfaceMigrationError
        assert plan.changes and not any(
            item.code == "interface_normalization_required" for item in plan.diagnostics
        )
        with migrated_pg_engine.begin() as writer:
            writer.execute(text("UPDATE catalog_objects SET label='Renamed' WHERE id='app'"))
        with pytest.raises(error, match="changed after planning"):
            apply(session, plan)


@pytest.mark.parametrize("kind", ["network", "project", "decision", "runbook"])
def test_interfaces_reports_nonpromotable_row_but_repairs_service(
    migrated_pg_engine,  # noqa: F811
    kind,
    capsys,
    monkeypatch,
):
    from blockwart.cli import database
    from blockwart.models import CatalogObject

    engine = migrated_pg_engine
    with Session(engine) as session, session.begin():
        session.add(
            CatalogObject(
                id="blocked",
                label="Legacy",
                kind=kind,
                status="active",
                lifecycle="active" if kind == "network" else None,
                health="unknown" if kind == "network" else None,
                data_json=json.dumps(
                    {
                        "schema_version": 1,
                        "access_methods": [
                            {"type": "admin_web", "endpoint": "https://router.example"}
                        ],
                    }
                ),
            )
        )
    instance, revision, _ = _migrate(engine)
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", engine.url.render_as_string(hide_password=False))

    def snapshot():
        with engine.connect() as conn:
            return dict(
                conn.execute(
                    text("""
                SELECT id, row_to_json(c) FROM catalog_objects c ORDER BY id
            """)
                ).all()
            )

    before = snapshot()
    assert before["blocked"]["graph_type"] == f"legacy.v02.{kind}"
    for args, changes in [([], 1), (["--apply"], 1), ([], 0)]:
        result = database.main([*args, "interfaces"])
        output = capsys.readouterr()
        assert result == 1, output.out
        assert "database_interfaces_ok" not in output.out
        assert "database_interfaces_attention" in output.out
        assert "code=canonical_record_required location=catalog_objects[blocked].data" in output.out
        assert "router.example" not in output.out + output.err
        assert f"changed={changes} " in output.out and "blocked=1" in output.out
        if not args and changes:
            assert snapshot() == before
    after = snapshot()
    assert after["blocked"] == before["blocked"]
    assert after["app"]["instance_id"] == instance
    assert after["app"]["revision"] == revision + 1
    assert after["app"]["graph_type"] == "catalog.service"
    assert (
        after["app"]["graph_properties"]["access_methods"][0]["endpoint"] == "https://new.example"
    )
    with Session(engine) as session:
        assert session.scalars(
            text("SELECT object_id FROM audit_events WHERE action='interface_normalize'")
        ).all() == ["app"]
        assert not build_placement_migration_plan(session).diagnostics


@pytest.mark.parametrize("operation", ["interfaces", "placements"])
def test_plan_rechecks_retained_objects_under_lock(alembic_database, operation):
    from test_interface_migration import _legacy_service

    from blockwart.models import CatalogObject
    from blockwart.services.interface_migration import InterfaceMigrationError
    from blockwart.services.placement_migration import PlacementMigrationError

    with alembic_database.sessions() as session, session.begin():
        session.add(_legacy_service())
    with alembic_database.sessions() as session:
        retained = session.get(CatalogObject, "legacy")
        if operation == "interfaces":
            plan = build_interface_migration_plan(session)
            apply, error = apply_interface_migration_plan, InterfaceMigrationError
        else:
            plan = build_placement_migration_plan(session)
            apply, error = apply_placement_migration_plan, PlacementMigrationError
        assert len(plan.changes) == 1
        with alembic_database.engine.begin() as writer:
            writer.execute(text("UPDATE catalog_objects SET label='Renamed' WHERE id='legacy'"))
        assert retained.label != "Renamed"
        with pytest.raises(error, match="changed after planning"):
            apply(session, plan)
