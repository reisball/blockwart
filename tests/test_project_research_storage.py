"""The PostgreSQL research extension is not part of the 0.2 import schema."""

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from test_graph_recovery import _dump, _restore

from blockwart.db.base import Base
from blockwart.db.graph_migration import MigrationError, migrate_graph
from blockwart.db.graph_research import research_links_installed
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import DatabaseMigrationError, prepare_import_target, upgrade_database
from blockwart.release.target import check_target
from blockwart.services import knowledge_recovery as recovery

_HOME = "00000000-0000-0000-0000-000000000001"
_SOURCE = "00000000-0000-0000-0000-000000000002"
_SECOND = "00000000-0000-0000-0000-000000000003"


def _seed(conn):
    conn.execute(
        text(
            "INSERT INTO project_records"
            "(id,project_instance_id,kind,data_json,version,created_at,updated_at) "
            "VALUES (:id,:instance,'page',:data,2,now(),now())"
        ),
        [
            {"id": key, "instance": instance, "data": '{"kind":"page","title":"Synthetic"}'}
            for key, instance in ((_HOME, "one"), (_SOURCE, "two"), (_SECOND, "one"))
        ],
    )
    conn.exec_driver_sql(
        "INSERT INTO project_record_versions "
        "(entry_id,version,data_json,author_id,author_label,origin,created_at) "
        "SELECT id,n,data_json,'author','Author','api',now() FROM project_records "
        "CROSS JOIN generate_series(1,2) n"
    )


def _insert(conn, **changes):
    conn.execute(
        text(
            "INSERT INTO project_research_links "
            "(home_instance, home_id, home_version, source_instance, source_id, source_version, "
            "relation, created_task, author_id, created_at) "
            "VALUES (:home_instance,:home_id,:home_version,:source_instance,:source_id,"
            ":source_version,:relation,:created_task,'author',now())"
        ),
        {
            "home_instance": "one",
            "home_id": _HOME,
            "home_version": 1,
            "source_instance": "two",
            "source_id": _SOURCE,
            "source_version": 1,
            "relation": "cite",
            "created_task": False,
            **changes,
        },
    )


def test_append_only_version_pins_survive_project_id_reuse(alembic_database):
    with alembic_database.engine.begin() as conn:
        _seed(conn)
        conn.exec_driver_sql(
            "INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json) "
            "VALUES ('work','one','project','One','active','{}'), "
            "('research','two','project','Two','active','{}')"
        )
        _insert(conn)
        for invalid in (
            {},  # duplicate
            {"relation": "depends_on"},
            {"created_task": True, "home_version": 2},
            {"source_instance": "other"},
            {"home_instance": "other"},
            {"home_version": 3},
            {"source_version": 3},
        ):
            with pytest.raises(IntegrityError), conn.begin_nested():
                _insert(conn, **invalid)
        for sql in (
            "UPDATE project_research_links SET source_version=2",
            "DELETE FROM project_research_links",
            "TRUNCATE project_research_links",
        ):
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.exec_driver_sql(sql)
        conn.exec_driver_sql("DELETE FROM catalog_objects WHERE id IN ('work','research')")
        conn.exec_driver_sql(
            "INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json) "
            "VALUES ('research','new','project','Replacement','active','{}')"
        )
        assert conn.exec_driver_sql(
            "SELECT home_instance, home_version, source_instance, source_version "
            "FROM project_research_links"
        ).one() == ("one", 1, "two", 1)


def test_task_creation_unique_per_idea_and_destination_across_revisions(alembic_database):
    with alembic_database.engine.begin() as conn:
        _seed(conn)
        _insert(conn)
        _insert(conn, relation="promote", created_task=True)
        second = dict(relation="promote", home_id=_SECOND, home_version=2, source_version=2)
        with pytest.raises(IntegrityError), conn.begin_nested():
            _insert(conn, **second, created_task=True)
        _insert(conn, **second)  # linking an existing task is not task generation
        _insert(conn, source_version=2)
        _insert(conn, home_version=2)


def _snapshot(conn, tables):
    return {
        name: sorted(conn.exec_driver_sql(f"SELECT row_to_json(t)::text FROM {name} t").scalars())
        for name in tables
    }


def test_upgrade_refuses_an_unrelated_table_without_repairing_it(alembic_database):
    with alembic_database.engine.begin() as conn:
        conn.exec_driver_sql("DROP TABLE project_research_links")
        conn.exec_driver_sql("CREATE TABLE project_research_links (unrelated int)")
    with pytest.raises(DatabaseMigrationError):
        upgrade_database(alembic_database.database_url)
    columns = inspect(alembic_database.engine).get_columns("project_research_links")
    assert [c["name"] for c in columns] == ["unrelated"]


@pytest.mark.parametrize("damage", [
    "DROP INDEX project_research_one_task",
    "ALTER TABLE project_research_links DROP CONSTRAINT "
    "project_research_links_home_id_home_version_fkey",
    "ALTER TABLE project_research_links DROP CONSTRAINT "
    "project_research_links_source_id_source_version_fkey",
    "DROP TRIGGER project_research_instances ON project_research_links",
    "DROP TRIGGER project_research_immutable ON project_research_links",
    "ALTER TABLE project_research_links DISABLE TRIGGER project_research_instances",
    "DROP INDEX project_research_one_task; CREATE UNIQUE INDEX project_research_one_task "
    "ON project_research_links(home_instance, source_instance, source_id) WHERE NOT created_task",
])
def test_incomplete_research_extension_is_not_compatible(alembic_database, damage):
    db = alembic_database
    with db.engine.begin() as conn:
        _seed(conn)
        _insert(conn)
        before = _snapshot(conn, ["project_research_links"])
        conn.exec_driver_sql(damage)
    with pytest.raises(DatabaseMigrationError):
        upgrade_database(db.database_url)
    with pytest.raises(ValueError, match="unexpected research link layout"):
        check_target(db.database_url, SOURCE_REVISION)
    with db.engine.connect() as conn:
        assert _snapshot(conn, ["project_research_links"]) == before


def test_graph_upgrade_rolls_back_and_retries_without_rewriting(alembic_database, tmp_path):
    db = alembic_database
    with db.engine.begin() as conn:
        # Reconstruct the preceding graph layout without changing the registry or 0034.
        conn.exec_driver_sql("DROP TABLE project_research_links")
        conn.exec_driver_sql("DROP FUNCTION graph_check_research_instances()")
        _seed(conn)
        tables = inspect(conn).get_table_names()
        original = _snapshot(conn, tables)
        # A real DDL failure after CREATE TABLE, before the transaction can commit.
        conn.exec_driver_sql("CREATE INDEX project_research_reverse ON project_records(id)")
    archive = tmp_path / "previous.zip"
    assert check_target(db.database_url, SOURCE_REVISION) == "research_links_missing"
    with db.sessions() as session, session.begin():
        assert not research_links_installed(session)
        recovery.lock_catalog(session)
        recovery.write_archive(session, archive)
        recovery.stage_archive(session, archive)
        assert recovery.database_digest(session, staged=True) == recovery.database_digest(session)
    with pytest.raises(DatabaseMigrationError):
        upgrade_database(db.database_url)
    with db.engine.begin() as conn:
        assert not inspect(conn).has_table("project_research_links")
        assert _snapshot(conn, tables) == original
        conn.exec_driver_sql("DROP INDEX project_research_reverse")
    assert upgrade_database(db.database_url) == SOURCE_REVISION
    assert check_target(db.database_url, SOURCE_REVISION) == "compatible"
    with db.engine.begin() as conn:
        assert _snapshot(conn, tables) == original
        assert set(inspect(conn).get_table_names()) == {*tables, "project_research_links"}
        _insert(conn)
    with db.sessions() as session:
        assert research_links_installed(session)
        with pytest.raises(recovery.KnowledgeApplyError, match="backup_state_mismatch"):
            recovery.stage_archive(session, archive)
        digest = recovery.database_digest(session)
    assert upgrade_database(db.database_url) == SOURCE_REVISION
    assert check_target(db.database_url, SOURCE_REVISION) == "compatible"
    with db.sessions() as session:
        assert recovery.database_digest(session) == digest


def test_legacy_migration_installs_only_on_target_and_checks_repeat(pg_url_factory, tmp_path):
    source = pg_url_factory()
    assert "project_research_links" not in Base.metadata.tables
    prepare_import_target(source)
    db = create_engine(source)
    try:
        with db.begin() as conn:
            assert not inspect(conn).has_table("project_research_links")
            _seed(conn)
    finally:
        db.dispose()
    archive = tmp_path / "source.dump"
    _dump(source, archive)
    backup = _restore(pg_url_factory, archive)
    target = _restore(pg_url_factory, archive)
    urls = source, backup, target
    report = migrate_graph(*urls)
    assert report["status"] == "ready"
    assert migrate_graph(*urls, apply=True) == {**report, "status": "migrated"}
    for apply in (False, True):
        assert migrate_graph(*urls, apply=apply) == {**report, "status": "already_migrated"}
    db = create_engine(target)
    try:
        with db.begin() as conn:
            _insert(conn)
        with pytest.raises(MigrationError, match="target_mismatch"):
            migrate_graph(*urls, apply=True)
        with db.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM project_research_links").scalar() == 1
    finally:
        db.dispose()


def test_full_restore_and_knowledge_archive_cover_research_links(
    alembic_database, pg_url_factory, tmp_path
):
    db = alembic_database
    with db.sessions() as session, session.begin():
        recovery.lock_catalog(session)
        conn = session.connection()
        _seed(conn)
        before = recovery.database_digest(session)
        _insert(conn)
        after = recovery.database_digest(session)
        assert after != before
        path = tmp_path / "copy.zip"
        recovery.write_archive(session, path)
        recovery.stage_archive(session, path)
        assert recovery.database_digest(session, staged=True) == after
    archive = tmp_path / "graph.dump"
    _dump(db.database_url, archive)
    restored = _restore(pg_url_factory, archive)
    assert upgrade_database(restored) == SOURCE_REVISION
    recovered = create_engine(restored)
    try:
        with recovered.begin() as conn:
            assert conn.exec_driver_sql(
                "SELECT home_id,source_id FROM project_research_links"
            ).one() == (_HOME, _SOURCE)
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.exec_driver_sql("DELETE FROM project_research_links")
    finally:
        recovered.dispose()
