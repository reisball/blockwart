"""The retired catalog contract must never reappear or consume a project decision."""

import gzip
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.cli import database as cli
from blockwart.db import graph_storage, migrations
from blockwart.db.graph_types import builtin_types
from blockwart.db.graph_upgrade import RetiredDataError
from blockwart.domain.object_schema import BUILTIN_SCHEMAS
from blockwart.domain.references import TypedReference
from blockwart.domain.ui_schema import ui_schema_payload
from blockwart.mcp.server import describe_schema_payload
from blockwart.release.target import check_target
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.schemas.project_workspace import ProjectItemIn


def test_catalog_retirement_does_not_remove_project_items():
    assert "decision" not in BUILTIN_SCHEMAS
    assert "decision" not in ui_schema_payload()
    assert "related_decisions" not in json.dumps(describe_schema_payload())
    assert all(
        row["type_key"] not in {"catalog.decision", "legacy.v02.decision"}
        for row in builtin_types()
    )
    with pytest.raises(ValidationError):
        CatalogObjectIn.model_validate({"kind": "decision", "id": "test", "label": "Old"})
    with pytest.raises(ValueError):
        TypedReference.parse("decision:test")
    assert ProjectItemIn(kind="item", title="Choice", item_type="decision").item_type == "decision"
    with pytest.raises(SystemExit) as exc:
        cli.main(["decisions"])
    assert exc.value.code == 2


# Serialized by the previous package (b34ef8ea) with no application or user data:
# gzip.compress(json.dumps(sorted(builtin_types(), key=lambda row: row["type_key"]),
#     sort_keys=True, separators=(",", ":")).encode(), mtime=0)
_PREVIOUS = Path(__file__).parent / "fixtures" / "graph_registry_0034_v1.json.gz"
_PROVENANCE = json.dumps({"manual_override": False, "source_type": "unknown"})


@pytest.fixture
def previous(migrated_pg_engine, monkeypatch):  # noqa: F811
    """Recreate genuine v1 pins. Restore all code before testing the upgrade."""
    engine = migrated_pg_engine
    with monkeypatch.context() as old, engine.begin() as conn:
        old.setattr(graph_storage, "REGISTRY_VERSION", 1)
        old.setattr(
            graph_storage,
            "builtin_types",
            lambda: json.loads(gzip.decompress(_PREVIOUS.read_bytes())),
        )
        old.setattr(
            graph_storage,
            "_LINK_INDEXES",
            graph_storage._LINK_INDEXES.replace(
                "'related_projects',", "'related_decisions', 'related_projects',"
            ),
        )
        graph_storage.install_graph_storage(conn)
        conn.execute(
            text("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, lifecycle, health, data_json, provenance_json)
            VALUES ('h','h1','host','Host','active','active','healthy','{}',:p),
                   ('s','s1','service','Service','active','active','healthy','{}',:p),
                   ('p','p1','project','Project','active',NULL,NULL,:project,:p)
        """),
            {
                "p": _PROVENANCE,
                "project": json.dumps(
                    {
                        "schema_version": 1,
                        "project_status": "planned",
                        "category": "other",
                        "objective": "Test",
                    }
                ),
            },
        )
        conn.exec_driver_sql("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            VALUES ('host:h','hosts','service:s')
        """)
        current = {
            "kind": "item",
            "title": "Keep",
            "item_type": "decision",
            "related_objects": ["host:h"],
        }
        conn.execute(
            text("""
            INSERT INTO project_records
              (id,project_instance_id,kind,data_json,version,created_at,updated_at)
            VALUES ('00000000-0000-0000-0000-000000000022','p1','item',:current,2,now(),now())
        """),
            {"current": json.dumps(current)},
        )
        conn.execute(
            text("""
            INSERT INTO project_record_versions
            (entry_id,version,data_json,author_id,author_label,origin,created_at)
            SELECT id,n,CASE WHEN n=1 THEN :history ELSE data_json END,'writer','Writer','api',now()
              FROM project_records CROSS JOIN generate_series(1,2) n
        """),
            {"history": json.dumps({**current, "related_objects": ["decision:past"]})},
        )
    return engine


def _snapshot(engine, *, domain_only=False):
    with engine.connect() as conn:
        tables = [
            "catalog_objects",
            "object_revision_clocks",
            "relationships",
            "project_records",
            "project_record_versions",
            "audit_events",
        ]
        if not domain_only:
            tables.append("graph_types")
        expression = "to_jsonb(t)-'graph_version'" if domain_only else "to_jsonb(t)"
        return {
            table: conn.exec_driver_sql(f"SELECT {expression} FROM {table} AS t ORDER BY 1")
            .scalars()
            .all()
            for table in tables
        }


def _url(engine):
    return engine.url.render_as_string(hide_password=False)


@PG_SKIP
def test_existing_graph_upgrade_retains_identity_history_and_guards(previous):
    with pytest.raises(ValueError, match="unrecognized graph declaration"):
        check_target(_url(previous), graph_storage.SOURCE_REVISION)
    before = _snapshot(previous, domain_only=True)
    for _ in range(2):
        assert migrations.upgrade_database(_url(previous)) == graph_storage.SOURCE_REVISION
        assert _snapshot(previous, domain_only=True) == before
    assert check_target(_url(previous), graph_storage.SOURCE_REVISION) == "compatible"
    with previous.begin() as conn:
        graph_storage.check_graph_types(conn)
        assert not conn.scalar(text("SELECT EXISTS (SELECT FROM graph_types WHERE version=1)"))
        assert conn.scalar(
            text("SELECT graph_catalog_links(CAST(:data AS jsonb))"),
            {"data": json.dumps({"related_decisions": [], "related_projects": ["project:p"]})},
        ) == {"related_projects": ["project:p"]}
        for table in ("catalog_objects", "project_records", "relationships"):
            assert conn.exec_driver_sql(
                f"SELECT DISTINCT graph_version FROM {table}"
            ).scalars().all() == [2]
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.exec_driver_sql(f"UPDATE {table} SET graph_version=1")
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.exec_driver_sql("DELETE FROM graph_types")
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.execute(
                text("""
                INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json)
                VALUES ('new','new1','decision','Old','active','{}')
            """)
            )


@PG_SKIP
@pytest.mark.parametrize("reason", ["kind", "property", "project_ref", "drift"])
def test_unresolved_data_or_unknown_registry_aborts_before_conversion(previous, reason):
    with previous.begin() as conn:
        if reason == "kind":
            conn.execute(
                text("""
                INSERT INTO catalog_objects
                  (id, instance_id, kind, label, status, data_json, provenance_json)
                VALUES ('old','old1','decision','Original','active','{}',:p)
            """),
                {"p": _PROVENANCE},
            )
            conn.exec_driver_sql("""
                INSERT INTO relationships (from_ref, relation_type, to_ref)
                VALUES ('decision:old','documents','host:h')
            """)
        elif reason == "property":
            conn.execute(
                text("UPDATE catalog_objects SET data_json=:d WHERE id='h'"),
                {"d": json.dumps({"related_decisions": []})},
            )
        elif reason == "project_ref":
            conn.execute(
                text("UPDATE project_records SET data_json=replace(data_json,:a,:b)"),
                {"a": "host:h", "b": "decision:old"},
            )
        else:
            conn.exec_driver_sql("""
                INSERT INTO graph_types SELECT domain,name,type_key,99,definition
                FROM graph_types LIMIT 1
            """)
    before = _snapshot(previous)
    with pytest.raises(
        migrations.DatabaseMigrationError if reason == "drift" else RetiredDataError
    ):
        migrations.upgrade_database(_url(previous))
    assert _snapshot(previous) == before


@PG_SKIP
def test_failure_after_conversion_rolls_back_pins_and_triggers(previous, monkeypatch):
    before = _snapshot(previous)

    def interrupted(conn):
        graph_storage.check_graph_types(conn)
        raise ValueError("simulated failure after repin")

    with monkeypatch.context() as failure:
        failure.setattr(migrations, "check_research_links", interrupted)
        with pytest.raises(migrations.DatabaseMigrationError) as error:
            migrations.upgrade_database(_url(previous))
        assert str(error.value.__cause__) == "simulated failure after repin"
    assert _snapshot(previous) == before
    assert migrations.upgrade_database(_url(previous)) == graph_storage.SOURCE_REVISION
