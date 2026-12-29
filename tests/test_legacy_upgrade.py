"""Exercise the offline bridge on real legacy schemas, never the application DB."""

import json
import sqlite3
from contextlib import ExitStack, contextmanager
from pathlib import Path

import pytest
from alembic import command
from pg_template import database
from sqlalchemy import create_engine, inspect, make_url
from test_graph_migration import seed

from blockwart.cli import database as cli
from blockwart.db.graph_migration import MigrationError, migrate_graph
from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.legacy_upgrade import prepare_legacy
from blockwart.db.migrations import build_alembic_config, prepare_import_target

REVISIONS = ("20261023_0030", "20261026_0031", "20261028_0032", "20261111_0033")


@contextmanager
def _connect(url):
    engine = create_engine(url)
    try:
        with engine.begin() as conn:
            yield conn
    finally:
        engine.dispose()


def _clone(stack, url, path):
    db = make_url(url)
    if db.get_backend_name() == "postgresql":
        return stack.enter_context(database(db.database))
    with ExitStack() as files:
        src = sqlite3.connect(db.database)
        files.callback(src.close)
        dst = sqlite3.connect(path)
        files.callback(dst.close)
        src.backup(dst)
    return f"sqlite:///{path}"


def _inputs(stack, tmp_path, rev, backend="sqlite"):
    source = (
        stack.enter_context(database())
        if backend == "postgresql"
        else f"sqlite:///{tmp_path / 'old.sqlite'}"
    )
    command.upgrade(build_alembic_config(source), rev)
    seed(create_engine(source))
    with _connect(source) as conn:
        conn.exec_driver_sql(
            "INSERT INTO principals(id,principal_type,login,display_name,active,revision) "
            "VALUES ('reader','service_account','reader','Reader',TRUE,4)"
        )
        conn.exec_driver_sql(
            "INSERT INTO object_grants(principal_id,object_id,role,scope) "
            "VALUES ('reader','h','viewer','self')"
        )
        conn.exec_driver_sql(
            "INSERT INTO audit_events(action,actor,summary) VALUES ('update','u','old')"
        )
        if rev == REVISIONS[-1]:
            conn.exec_driver_sql(
                "INSERT INTO safe_operations(id,actor,channel,object_id,"
                "instance_id,action,cas,state)"
                " VALUES ('op','u','api','s','s1','write',1,'succeeded')"
            )
    return source, *(_clone(stack, source, tmp_path / n) for n in ("backup", "working"))


def _revision(url):
    with _connect(url) as conn:
        return conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()


@pytest.mark.usefixtures("pg_template_name")
@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
@pytest.mark.parametrize("revision", REVISIONS)
def test_verified_copy_to_graph(tmp_path, backend, revision, monkeypatch, capsys):
    with ExitStack() as stack:
        source, backup, work = _inputs(stack, tmp_path, revision, backend)
        frozen = (
            [Path(make_url(u).database) for u in (source, backup)] if backend == "sqlite" else []
        )
        original = [p.read_bytes() for p in frozen]
        for name, value in zip(("SOURCE", "BACKUP", "TARGET"), (source, backup, work), strict=True):
            monkeypatch.setenv(f"BLOCKWART_MIGRATION_{name}_URL", value)
        for args, status in [([], "ready"), (["--apply"], "prepared")]:
            assert cli.main(["prepare-legacy", *args]) == 0
            report = json.loads(capsys.readouterr().out)
            assert report["status"] == status
            assert report["from_revision"] == revision and report["to_revision"] == SOURCE_REVISION
            assert _revision(work) == (SOURCE_REVISION if args else revision)
        assert [p.read_bytes() for p in frozen] == original
        assert _revision(source) == _revision(backup) == revision
        with _connect(work) as c:
            assert "graph_types" not in inspect(c).get_table_names()
            assert c.exec_driver_sql("SELECT count(*) FROM safe_operations").scalar_one() == (
                1 if revision == REVISIONS[-1] else 0
            )
        saved = _clone(stack, work, tmp_path / "prepared-backup")
        if backend == "sqlite":
            dest = stack.enter_context(database())
            prepare_import_target(dest)
        else:
            dest = _clone(stack, work, None)
        assert migrate_graph(work, saved, dest)["status"] == "ready"
        assert migrate_graph(work, saved, dest, apply=True)["status"] == "migrated"
        report = migrate_graph(work, saved, dest)
        assert report["status"] == "already_migrated"
        assert report["counts"]["catalog_objects"] == 2 and report["counts"]["relationships"] == 1
        assert report["counts"]["audit_events"] == 1
        with _connect(dest) as conn:
            assert conn.exec_driver_sql(
                "SELECT principal_id,object_id,role,scope FROM object_grants"
            ).one() == ("reader", "h", "viewer", "self")
            assert conn.exec_driver_sql("SELECT revision FROM principals").scalar_one() == 4


@pytest.mark.parametrize(
    "broken,code",
    [
        ("backup", "backup_mismatch"),
        ("working", "target_mismatch"),
        ("revision", "unsupported_revision"),
        ("alias", "distinct_databases_required"),
        ("unknown", "unsupported_revision"),
        ("extra", "unexpected_schema"),
        ("options", "invalid_working_copy"),
    ],
)
def test_bad_copies_never_advance(tmp_path, broken, code):

    with ExitStack() as stack:
        source, backup, work = _inputs(stack, tmp_path, REVISIONS[0])
        if broken == "options":
            work += "?mode=ro"
        elif broken == "alias":
            Path(tmp_path / "alias").hardlink_to(tmp_path / "old.sqlite")
            work = f"sqlite:///{tmp_path / 'alias'}"
        else:
            with _connect(backup if broken != "working" else work) as conn:
                if broken in ("revision", "unknown"):
                    rev = REVISIONS[1] if broken == "revision" else "unexpected"
                    conn.exec_driver_sql("UPDATE alembic_version SET version_num=?", (rev,))
                elif broken == "extra":
                    conn.exec_driver_sql("CREATE TABLE extra(id int)")
                else:
                    conn.exec_driver_sql("UPDATE audit_events SET summary='different'")
        for apply in (False, True):
            with pytest.raises(MigrationError, match=code):
                prepare_legacy(source, backup, work, apply=apply)
        assert _revision(work) == _revision(source) == REVISIONS[0]


@pytest.mark.usefixtures("pg_template_name")
@pytest.mark.parametrize("backend", ["sqlite", "postgresql"])
def test_failed_verification_rolls_back_ddl(tmp_path, backend, monkeypatch):

    with ExitStack() as stack:
        urls = _inputs(stack, tmp_path, REVISIONS[0], backend)
        upgrade = command.upgrade

        def drift(config, revision):
            upgrade(config, revision)
            config.attributes["connection"].exec_driver_sql("DELETE FROM relationships")

        monkeypatch.setattr(command, "upgrade", drift)
        with pytest.raises(MigrationError, match="verification_failed"):
            prepare_legacy(*urls, apply=True)
        with _connect(urls[-1]) as c:
            assert "safe_operations" not in inspect(c).get_table_names()
            assert c.exec_driver_sql("SELECT count(*) FROM relationships").scalar_one() == 1
        assert _revision(urls[-1]) == REVISIONS[0]


@pytest.mark.usefixtures("pg_template_name")
def test_pg_identity_and_unused_sequence_mismatch(tmp_path):
    with ExitStack() as stack:
        source, backup, work = _inputs(stack, tmp_path, REVISIONS[0], "postgresql")
        with pytest.raises(MigrationError, match="distinct_databases_required"):
            prepare_legacy(source, backup, source, apply=True)
        with _connect(backup) as conn:
            conn.exec_driver_sql(
                "SELECT setval(pg_get_serial_sequence('audit_events','id'), 41, false)"
            )
        for apply in (False, True):
            with pytest.raises(MigrationError, match="backup_mismatch") as exc:
                prepare_legacy(source, backup, work, apply=apply)
            assert exc.value.tables == ("audit_events",)
        assert _revision(work) == REVISIONS[0]


def test_prepare_legacy_does_not_repeat_or_echo_arguments(tmp_path, monkeypatch, capsys):
    with ExitStack() as stack:
        urls = _inputs(stack, tmp_path, SOURCE_REVISION)
        with pytest.raises(MigrationError, match="unsupported_revision"):
            prepare_legacy(*urls, apply=True)
    for name in ("SOURCE", "BACKUP", "TARGET"):
        monkeypatch.delenv(f"BLOCKWART_MIGRATION_{name}_URL", raising=False)
    assert cli.main(["prepare-legacy", "--apply"]) == 1
    assert capsys.readouterr() == ("", "database_prepare_legacy_error=missing_urls\n")
    with pytest.raises(SystemExit):
        cli.main(["prepare-legacy", "--source-url", "sqlite:///private-name"])
    assert "private-name" not in capsys.readouterr().err
