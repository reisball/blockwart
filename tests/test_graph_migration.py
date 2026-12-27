"""Exercise the offline coordinator on disposable, independent databases."""

import sqlite3
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from test_postgresql_compat_regressions import (
    PG_SKIP,
    _drop_pg_database,
    _pg_url,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db import graph_migration as migration

pytestmark = PG_SKIP
_SEED = """
INSERT INTO catalog_objects(id, instance_id, kind, label, status, lifecycle, health,
 data_json, provenance_json)
VALUES ('h', 'h1', 'host','Example','active','active','healthy',
 '{"extension": null}','{"manual_override":false,"source_type":"unknown"}'),
       ('s', 's1', 'service','Service','active','active','healthy',
 '{}','{"manual_override":false,"source_type":"unknown"}')
"""


def seed(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql(_SEED)
        conn.exec_driver_sql(
            "INSERT INTO relationships(from_ref,relation_type,to_ref) "
            "VALUES ('host:h','hosts','service:s')"
        )
    engine.dispose()


@pytest.fixture
def sqlite_inputs(tmp_path, alembic_database, migrated_pg_engine):  # noqa: F811
    seed(alembic_database.engine)
    path = tmp_path / "verified.sqlite3"
    with (
        sqlite3.connect(alembic_database.engine.url.database) as source,
        sqlite3.connect(path) as dst,
    ):
        source.backup(dst)
    source.close()
    dst.close()
    return (
        alembic_database.database_url,
        f"sqlite:///{path}",
        migrated_pg_engine.url.render_as_string(hide_password=False),
    )


def test_dry_run_atomic_failure_retry_and_no_overwrite(sqlite_inputs, monkeypatch):
    src, saved, target = sqlite_inputs
    db = create_engine(target)
    try:
        report = migration.migrate_graph(*sqlite_inputs)
        assert report["status"] == "ready" and report["counts"]["catalog_objects"] == 2
        assert "graph_types" not in inspect(db).get_table_names()
        original = migration.install_graph_storage

        def fail(conn):
            original(conn)
            raise RuntimeError("sensitive-example")

        with monkeypatch.context() as mp:
            mp.setattr(migration, "install_graph_storage", fail)
            with pytest.raises(migration.MigrationError, match="^migration_failed$"):
                migration.migrate_graph(src, saved, target, apply=True)
        assert "graph_types" not in inspect(db).get_table_names()
        with db.connect() as c:
            assert c.scalar(text("select count(*) from catalog_objects")) == 0
        assert migration.migrate_graph(*sqlite_inputs, apply=True)["status"] == "migrated"
        assert migration.migrate_graph(*sqlite_inputs, apply=True)["status"] == "already_migrated"
        with db.begin() as c:
            assert c.execute(
                text("select source_instance_id,target_instance_id from relationships")
            ).one() == ("h1", "s1")
            c.exec_driver_sql("UPDATE catalog_objects SET label='Changed' WHERE id='h'")
        with pytest.raises(migration.MigrationError, match="target_mismatch"):
            migration.migrate_graph(*sqlite_inputs, apply=True)
    finally:
        db.dispose()


def test_independent_backup_required(sqlite_inputs):
    src, saved, target = sqlite_inputs
    with pytest.raises(migration.MigrationError, match="distinct_databases_required"):
        migration.migrate_graph(src, src, target, apply=True)
    db = create_engine(saved)
    with db.begin() as c:
        c.exec_driver_sql("UPDATE catalog_objects SET label='Unrelated' WHERE id='h'")
        c.exec_driver_sql("DELETE FROM relationships")
    db.dispose()
    with pytest.raises(migration.MigrationError, match="backup_mismatch") as exc:
        migration.migrate_graph(*sqlite_inputs, apply=True)
    assert {"catalog_objects", "relationships"} <= set(exc.value.tables)
    assert "Unrelated" not in str(exc.value)


def test_refuse_nonempty_target_and_unknown_revision(sqlite_inputs):
    _, saved, target = sqlite_inputs
    seed(create_engine(target))
    with pytest.raises(migration.MigrationError, match="target_not_empty"):
        migration.migrate_graph(*sqlite_inputs, apply=True)
    db = create_engine(saved)
    with db.begin() as c:
        c.exec_driver_sql("UPDATE alembic_version SET version_num='unknown'")
    db.dispose()
    with pytest.raises(migration.MigrationError, match="unsupported_revision"):
        migration.migrate_graph(*sqlite_inputs)


def test_upgrade_only_a_restored_pg_copy(migrated_pg_engine, pg_database_name):  # noqa: F811
    seed(migrated_pg_engine)
    admin = create_engine(_pg_url("postgres"), isolation_level="AUTOCOMMIT")
    names = []
    try:
        with admin.connect() as conn:
            for _ in range(2):
                new = "test_graph_" + uuid4().hex
                conn.exec_driver_sql(f'CREATE DATABASE "{new}" TEMPLATE "{pg_database_name}"')
                names.append(new)
        urls = [_pg_url(name) for name in (pg_database_name, *names)]
        assert migration.migrate_graph(*urls)["status"] == "ready"
        assert migration.migrate_graph(*urls, apply=True)["status"] == "migrated"
        assert migration.migrate_graph(*urls, apply=True)["status"] == "already_migrated"
        assert "graph_types" not in inspect(migrated_pg_engine).get_table_names()
    finally:
        admin.dispose()
        for name in names:
            _drop_pg_database(name)


def test_real_cli_dry_run_and_apply(sqlite_inputs, monkeypatch, capsys):
    import json

    from blockwart.cli.database import main

    for key, url in zip(("SOURCE", "BACKUP", "TARGET"), sqlite_inputs, strict=True):
        monkeypatch.setenv(f"BLOCKWART_MIGRATION_{key}_URL", url)
    for flags, expected in [([], "ready"), (["--apply"], "migrated"), ([], "already_migrated")]:
        assert main(["migrate-graph", *flags]) == 0
        out = capsys.readouterr().out
        report = json.loads(out)
        assert report["status"] == expected
        assert report["counts"]["relationships"] == 1
        assert all(value not in out for value in sqlite_inputs)


def test_invalid_provenance_never_reaches_target(sqlite_inputs):
    for url in sqlite_inputs[:2]:
        db = create_engine(url)
        with db.begin() as c:
            c.execute(
                text("UPDATE catalog_objects SET provenance_json=:raw WHERE id='h'"),
                {"raw": '{"manual_override"NULL,"source_type":"unknown"}'},
            )
        db.dispose()
    with pytest.raises(migration.MigrationError, match="invalid_json") as exc:
        migration.migrate_graph(*sqlite_inputs, apply=True)
    assert exc.value.tables == ("catalog_objects",)
