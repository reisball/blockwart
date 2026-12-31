"""Cross-build regression: generated registry declarations are an on-disk contract."""

import gzip
import hashlib
import json
import sys
from io import StringIO
from pathlib import Path

import pytest
from sqlalchemy import text
from test_postgresql_compat_regressions import (
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)
from test_retired_catalog_kind import _snapshot, _url

from blockwart.cli.auth import main as auth
from blockwart.cli.seed import main as seed
from blockwart.config import Settings
from blockwart.db import graph_storage, migrations
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness


def test_registry_generation_covers_exact_wire_definitions():
    # Fields come from multiple schemas. Changing them requires a versioned
    # transition and a restore test, even when the Alembic head stays put.
    rows = sorted(graph_storage.builtin_types(), key=lambda row: row["type_key"])
    payload = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(payload).hexdigest() == (
        "cc4f789a025dd2750ad43ffa0ce4277e8ae4b7d41e552db320e5b05fb2834236"
    )


# Unmodified builtin_types() of the two historical packages; generation recipe
# matches test_retired_catalog_kind. No database or customer data is included.
@pytest.fixture(params=["44e90ec8", "b71306ca"])
def registry2(request, migrated_pg_engine, monkeypatch):  # noqa: F811
    fixture = Path(__file__).parent / "fixtures" / f"graph_registry_{request.param}.json.gz"
    rows = json.loads(gzip.decompress(fixture.read_bytes()))
    with monkeypatch.context() as old, migrated_pg_engine.begin() as conn:
        old.setattr(graph_storage, "REGISTRY_VERSION", 2)
        old.setattr(graph_storage, "builtin_types", lambda: rows)
        graph_storage.install_graph_storage(conn)
    return migrated_pg_engine


def test_explicit_upgrade_required_even_at_same_alembic_revision(registry2, monkeypatch):
    url = _url(registry2)
    settings = Settings(_env_file=None, database_url=url)
    db = ["--database-url", url]
    monkeypatch.setattr(sys, "stdin", StringIO("synthetic-owner-for-upgrade-test\n"))
    assert auth([
        *db, "bootstrap-owner", "--login", "example-owner", "--display-name",
        "Example Owner", "--catalog-owner", "--password-stdin",
    ]) == 0
    template = Path(__file__).resolve().parents[1] / "seeds" / "first-host.example.yaml"
    assert seed([*db, "--seed", str(template), "--owner-login", "example-owner"]) == 0
    before = _snapshot(registry2)
    assert migrations.check_database_revision(url) == graph_storage.SOURCE_REVISION
    with pytest.raises(DatabaseReadinessError) as err:
        check_database_readiness(settings)
    assert err.value.code == "graph_migration_required"
    assert _snapshot(registry2) == before
    for _ in range(2):
        assert migrations.upgrade_database(url) == graph_storage.SOURCE_REVISION
        assert set(check_database_readiness(settings).checks.values()) == {"ok"}
        with registry2.connect() as conn:
            assert conn.scalars(text("SELECT DISTINCT version FROM graph_types")).all() == [3]


def test_upgrade_preserves_pinned_data_and_rolls_back_atomically(registry2, monkeypatch):
    with registry2.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, lifecycle, health, data_json, provenance_json)
            VALUES ('h','h1','host','Host','active','active','healthy','{}','{}'),
                   ('s','s1','service','Service','active','active','healthy',
                    '{"endpoints":[{"type":"web","id":"public","url":"https://cdn.example.test/",
                                    "exposure":"public"},
                                   {"type":"web","id":"private","url":"http://origin.example.test/",
                                    "exposure":"lan"}],
                      "publications":[{"public_endpoint_id":"public",
                                       "backend_endpoint_id":"private","tls":"terminate"}]}','{}'),
                   ('p','p1','project','Project','active',NULL,NULL,
                    '{"schema_version":1,"project_status":"planned",
                      "category":"other","objective":"Test"}','{}')
        """)
        conn.exec_driver_sql("""
            INSERT INTO project_records
              (id,project_instance_id,kind,data_json,version,created_at,updated_at)
            VALUES ('00000000-0000-0000-0000-000000000022','p1','item',
                    '{"kind":"item","title":"Keep","item_type":"decision",
                      "related_objects":["host:h"]}',1,now(),now())
        """)
        conn.exec_driver_sql("""
            INSERT INTO project_record_versions
              (entry_id,version,data_json,author_id,author_label,origin,created_at)
            SELECT id,version,data_json,'writer','Writer','api',now() FROM project_records
        """)
        conn.exec_driver_sql("""
            INSERT INTO relationships (from_ref, relation_type, to_ref)
            VALUES ('host:h','hosts','service:s')
        """)
    before = _snapshot(registry2)
    content = _snapshot(registry2, domain_only=True)
    url = _url(registry2)

    def interrupted(conn):
        graph_storage.check_graph_types(conn)
        raise ValueError("after registry upgrade")

    with monkeypatch.context() as fault:
        fault.setattr(migrations, "check_research_links", interrupted)
        with pytest.raises(migrations.DatabaseMigrationError) as error:
            migrations.upgrade_database(url)
        assert str(error.value.__cause__) == "after registry upgrade"
    assert _snapshot(registry2) == before
    for _ in range(2):
        migrations.upgrade_database(url)
        assert _snapshot(registry2, domain_only=True) == content
        with registry2.connect() as conn:
            graph_storage.check_graph_types(conn)
            for table in ("catalog_objects", "relationships", "project_records"):
                assert conn.exec_driver_sql(
                    f"SELECT DISTINCT graph_version FROM {table}"
                ).scalars().all() == [3]


@pytest.mark.parametrize("damage", ["changed", "missing", "mixed", "guard"])
def test_unknown_or_unsafe_registry_not_repaired(registry2, damage):
    with registry2.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE graph_types DISABLE TRIGGER graph_types_immutable")
        if damage == "changed":
            conn.exec_driver_sql("UPDATE graph_types SET definition='{}' WHERE name='host'")
        elif damage == "missing":
            conn.exec_driver_sql("DELETE FROM graph_types WHERE name='host'")
        elif damage == "mixed":
            conn.exec_driver_sql("UPDATE graph_types SET version=3 WHERE name='host'")
        if damage != "guard":
            conn.exec_driver_sql("ALTER TABLE graph_types ENABLE TRIGGER graph_types_immutable")
    before = _snapshot(registry2)
    with pytest.raises(migrations.DatabaseMigrationError):
        migrations.upgrade_database(_url(registry2))
    assert _snapshot(registry2) == before


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("project", {"project_status": "planned", "category": "other", "objective": "Test"}),
        ("runbook", {"runbook_status": "draft", "approval_required": False}),
    ],
)
def test_current_knowledge_pin_cannot_fall_back_to_legacy(registry2, kind, data):
    # Before #778 these declarations allowed publications as an extension.
    # A legacy reader can still read it, but a current pin must not claim it.
    current = {"schema_version": 1, **data}
    extended = {**current, "publications": []}
    assert graph_storage.node_type_key(kind, current) == f"catalog.{kind}"
    assert graph_storage.node_type_key(kind, extended) == f"legacy.v02.{kind}"
    with registry2.begin() as conn:
        conn.execute(
            text("""
                INSERT INTO catalog_objects
                  (id, instance_id, kind, label, status, data_json, provenance_json)
                VALUES ('k', 'k1', :kind, 'Knowledge', 'active', :data, '{}')
            """),
            {"kind": kind, "data": json.dumps(extended)},
        )
        assert conn.scalar(text("SELECT graph_type FROM catalog_objects")) == f"catalog.{kind}"
    before = _snapshot(registry2)
    with pytest.raises(migrations.DatabaseMigrationError):
        migrations.upgrade_database(_url(registry2))
    assert _snapshot(registry2) == before


def test_invalid_extension_refused_before_repin(registry2):
    with registry2.begin() as conn:
        conn.exec_driver_sql("""
            INSERT INTO catalog_objects
              (id, instance_id, kind, label, status, lifecycle, health, data_json, provenance_json)
            VALUES ('d','d1','device','Device','active','active','healthy',
                    '{"network":"old-extension"}', '{}')
        """)
    before = _snapshot(registry2)
    with pytest.raises(migrations.DatabaseMigrationError):
        migrations.upgrade_database(_url(registry2))
    assert _snapshot(registry2) == before
