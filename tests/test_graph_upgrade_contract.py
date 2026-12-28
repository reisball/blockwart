"""Rehearse a proposed successor, never add it to the packaged migration chain."""

from shutil import copytree

import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from test_graph_recovery import _dump, _restore
from test_project_research_storage import _insert, _seed, _snapshot

from blockwart.db.graph_migration import migrate_graph
from blockwart.db.graph_research import check_research_links, install_research_links
from blockwart.db.graph_storage import SOURCE_REVISION, check_graph_types, install_graph_storage
from blockwart.db.migrations import (
    MIGRATIONS_DIR,
    DatabaseMigrationError,
    OfflineMigrationRequired,
    build_alembic_config,
    check_database_revision,
    upgrade_database,
)
from blockwart.db.session import build_engine
from blockwart.release.target import check_target

_NEXT = "test_graph_next"
_LINKS = "project_research_links"


def _candidate(tmp_path, url, revision=_NEXT):
    """Each hypothetical package has its own single head, managed only by Alembic."""
    config = build_alembic_config(url)
    scripts = copytree(MIGRATIONS_DIR, tmp_path / revision)
    (scripts / "versions" / f"{revision}.py").write_text(
        f'''from alembic import op

revision = "{revision}"
down_revision = "{SOURCE_REVISION}"


def upgrade():
    op.create_index("ix_{revision}", "{_LINKS}", ["created_at"])
''',
        encoding="utf-8",
    )
    config.set_main_option("script_location", str(scripts))
    return config


def _check_successor(conn):
    if MigrationContext.configure(conn).get_current_heads() != (_NEXT,):
        raise DatabaseMigrationError("wrong successor")
    check_graph_types(conn)
    check_research_links(conn)
    indexes = {i["name"]: i["column_names"] for i in inspect(conn).get_indexes(_LINKS)}
    if indexes.get(f"ix_{_NEXT}") != ["created_at"]:
        raise DatabaseMigrationError("missing successor capability")


def _rehearse(conn, config):
    """Test-only proposal: bridge first, then advance and verify before outer commit."""
    head = ScriptDirectory.from_config(config).get_current_head()
    assert head == _NEXT
    config.attributes["connection"] = conn
    tables = set(inspect(conn).get_table_names())
    if not tables:
        command.upgrade(config, SOURCE_REVISION)
        install_graph_storage(conn)
    elif "graph_types" not in tables:
        raise OfflineMigrationRequired("not an installed graph")

    heads = MigrationContext.configure(conn).get_current_heads()
    if heads == (SOURCE_REVISION,):
        check_graph_types(conn)
        if not inspect(conn).has_table(_LINKS):
            install_research_links(conn)
        check_research_links(conn)
        command.upgrade(config, head)
    elif heads != (head,):
        raise DatabaseMigrationError("unsupported starting revision")
    _check_successor(conn)


@pytest.mark.parametrize("with_links", [False, True])
def test_interrupt_and_retry_on_restored_graph(
    alembic_database, tmp_path, pg_url_factory, with_links
):
    db = alembic_database
    with db.engine.begin() as conn:
        _seed(conn)
        if with_links:
            _insert(conn)
        else:
            conn.exec_driver_sql("DROP TABLE project_research_links")
            conn.exec_driver_sql("DROP FUNCTION graph_check_research_instances()")
        tables = set(inspect(conn).get_table_names()) - {"alembic_version"}
        before = _snapshot(conn, tables)

    archive = tmp_path / "before.dump"
    _dump(db.database_url, archive)
    restored = _restore(pg_url_factory, archive)
    config = _candidate(tmp_path, restored)
    engine = build_engine(restored)
    try:
        # Interrupt after both the index and Alembic's new head are visible in-transaction.
        with pytest.raises(InterruptedError, match="before commit"), engine.begin() as conn:
            _rehearse(conn, config)
            raise InterruptedError("before commit")
        assert check_database_revision(restored, read_only=True) == SOURCE_REVISION
        with engine.connect() as conn:
            assert inspect(conn).has_table(_LINKS) is with_links
            assert conn.exec_driver_sql("SELECT to_regclass('ix_test_graph_next')").scalar() is None
            assert _snapshot(conn, tables) == before

        for _ in range(2):  # retry, then repeat after a successful commit
            with engine.begin() as conn:
                _rehearse(conn, config)
            with engine.connect() as conn:
                _check_successor(conn)
                assert _snapshot(conn, tables) == before
                if not with_links:
                    links = conn.exec_driver_sql("SELECT 1 FROM project_research_links")
                    assert links.first() is None
        # The real package still targets the old head; rehearsal did not upgrade its target.
        with pytest.raises(DatabaseMigrationError, match="does not match"):
            check_database_revision(restored, read_only=True)
        assert check_target(restored, SOURCE_REVISION) == "revision_mismatch"
        assert check_database_revision(db.database_url, read_only=True) == SOURCE_REVISION
        expected = "compatible" if with_links else "research_links_missing"
        assert check_target(db.database_url, SOURCE_REVISION) == expected
        with db.engine.connect() as conn:
            assert _snapshot(conn, tables) == before
    finally:
        engine.dispose()


def test_fresh_bootstrap_is_atomic_and_head_alone_is_insufficient(tmp_path, pg_url_factory):
    url = pg_url_factory()
    config = _candidate(tmp_path, url)
    engine = build_engine(url)
    try:
        with pytest.raises(InterruptedError, match="before commit"), engine.begin() as conn:
            _rehearse(conn, config)
            raise InterruptedError("before commit")
        assert inspect(engine).get_table_names() == []
        with engine.begin() as conn:
            _rehearse(conn, config)
        with engine.begin() as conn:
            _check_successor(conn)
            conn.exec_driver_sql("DROP INDEX ix_test_graph_next")
        with pytest.raises(DatabaseMigrationError, match="missing successor capability"):
            with engine.begin() as conn:
                _rehearse(conn, config)
    finally:
        engine.dispose()


def test_legacy_needs_verified_import_before_advancing(legacy_database, tmp_path, pg_url_factory):
    db = legacy_database
    with db.engine.begin() as conn:
        _seed(conn)
        history = _snapshot(conn, ["project_record_versions"])
    archive = tmp_path / "legacy.dump"
    _dump(db.database_url, archive)
    backup = _restore(pg_url_factory, archive)
    target = _restore(pg_url_factory, archive)
    config = _candidate(tmp_path, target)
    engine = build_engine(target)
    try:
        with pytest.raises(OfflineMigrationRequired), engine.begin() as conn:
            _rehearse(conn, config)
        urls = db.database_url, backup, target
        assert migrate_graph(*urls)["status"] == "ready"
        assert migrate_graph(*urls, apply=True)["status"] == "migrated"
        assert migrate_graph(*urls)["status"] == "already_migrated"
        assert check_database_revision(target, read_only=True) == SOURCE_REVISION
        with engine.begin() as conn:
            _rehearse(conn, config)
        with engine.connect() as conn:
            _check_successor(conn)
            assert _snapshot(conn, ["project_record_versions"]) == history
    finally:
        engine.dispose()


def test_unexpected_revision_is_never_reinterpreted(alembic_database, tmp_path):
    db = alembic_database
    # A different package actually migrated this graph; no manual version-table edits.
    command.upgrade(_candidate(tmp_path, db.database_url, "test_other"), "head")
    config = _candidate(tmp_path, db.database_url)
    with db.engine.connect() as conn:
        tables = inspect(conn).get_table_names()
        before = _snapshot(conn, tables)
    with pytest.raises(DatabaseMigrationError, match="unsupported starting revision"):
        with db.engine.begin() as conn:
            _rehearse(conn, config)
    with pytest.raises(DatabaseMigrationError, match="Unexpected database revision"):
        upgrade_database(db.database_url)
    with db.engine.connect() as conn:
        assert MigrationContext.configure(conn).get_current_heads() == ("test_other",)
        assert _snapshot(conn, tables) == before
        assert conn.exec_driver_sql("SELECT to_regclass('ix_test_graph_next')").scalar() is None
