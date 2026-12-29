"""Exercise the offline coordinator on disposable, independent databases."""

import json
import sqlite3

import pytest
from pg_template import database
from sqlalchemy import create_engine, inspect, text
from test_postgresql_compat_regressions import (
    PG_SKIP,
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
def sqlite_inputs(tmp_path, migrated_pg_engine):  # noqa: F811
    from alembic import command

    from blockwart.db.graph_storage import SOURCE_REVISION
    from blockwart.db.migrations import build_alembic_config

    original = tmp_path / "source.sqlite3"
    source_url = f"sqlite:///{original}"
    command.upgrade(build_alembic_config(source_url), SOURCE_REVISION)
    seed(create_engine(source_url))
    path = tmp_path / "verified.sqlite3"
    with (
        sqlite3.connect(original) as source,
        sqlite3.connect(path) as dst,
    ):
        source.backup(dst)
    source.close()
    dst.close()
    return (
        source_url,
        f"sqlite:///{path}",
        migrated_pg_engine.url.render_as_string(hide_password=False),
    )


_SSH = {"type": "ssh", "endpoint": "ssh://192.0.2.5:22", "endpoint_id": "ssh-22-192-0-2-5"}
_WEB = {"type": "Web", "url": "https://example.org"}
_API = {
    "type": "admin_api",
    "endpoint": "https://example.org/api",
    "endpoint_id": "rest-api-443-example-org",
}


def _set_legacy_access(inputs, data, kind="service"):
    for url in inputs[:2]:
        db = create_engine(url)
        with db.begin() as conn:
            conn.execute(
                text("UPDATE catalog_objects SET kind=:kind, data_json=:data WHERE id='s'"),
                {"kind": kind, "data": json.dumps(data, indent=2)},
            )
            if kind == "system":
                conn.exec_driver_sql("DELETE FROM relationships")
        db.dispose()


@pytest.mark.parametrize("kind", ["service", "system"])
def test_restore_only_missing_access_endpoints(sqlite_inputs, kind):
    from pathlib import Path

    from sqlalchemy.engine import make_url

    from blockwart.domain.interfaces import normalize_interface_data

    if kind == "service":
        data = {
            "endpoints": [_WEB],
            "access_methods": [
                {
                    "type": "admin_web",
                    "endpoint": _WEB["url"],
                    "endpoint_id": "web-443-example-org",
                },
                _API,
            ],
        }
        missing = _API
    else:
        data = {"access_methods": [_SSH, {**_SSH, "id": "second"}]}
        missing = _SSH
    data["extension"] = {"unrelated": ["keep", 4, True, None]}
    _set_legacy_access(sqlite_inputs, data, kind)
    files = [Path(make_url(url).database) for url in sqlite_inputs[:2]]
    before = [p.read_bytes() for p in files]
    revisions = (
        "SELECT c.instance_id, c.revision, r.revision FROM catalog_objects c "
        "JOIN object_revision_clocks r ON c.id=r.object_id WHERE c.id='s'"
    )
    source = sqlite3.connect(f"file:{files[0]}?mode=ro", uri=True)
    identity = source.execute(revisions).fetchone()
    source.close()
    assert identity == ("s1", 2, 2)  # The fixture updated the original seed once.
    derived = normalize_interface_data(
        {"access_methods": [{"type": missing["type"], "endpoint": missing["endpoint"]}]},
        kind=kind,
    ).data["endpoints"]
    assert [ep["id"] for ep in derived] == [missing["endpoint_id"]]
    db = create_engine(sqlite_inputs[2])
    try:
        for apply, status in ((False, "ready"), (True, "migrated"), (True, "already_migrated")):
            report = migration.migrate_graph(*sqlite_inputs, apply=apply)
            assert report["status"] == status
            assert report["counts"]["restored_access_endpoints"] == 1
            if not apply:
                with db.connect() as conn:
                    assert conn.scalar(text("SELECT count(*) FROM catalog_objects")) == 0
        with db.begin() as conn:
            row = conn.execute(
                text("SELECT * FROM catalog_objects WHERE id='s'")
            ).one()
            expected = {**data, "endpoints": data.get("endpoints", []) + derived}
            assert json.loads(row.data_json) == expected == row.graph_properties
            assert conn.execute(text(revisions)).one() == identity
            assert conn.scalar(text("SELECT data_json FROM catalog_objects WHERE id='h'")) == (
                '{"extension": null}'
            )
            conn.exec_driver_sql(
                "UPDATE catalog_objects SET data_json=data_json || ' ' WHERE id='s'"
            )
        with pytest.raises(migration.MigrationError, match="^target_mismatch$"):
            migration.migrate_graph(*sqlite_inputs, apply=True)
        assert [p.read_bytes() for p in files] == before
    finally:
        db.dispose()


@pytest.mark.parametrize("methods", [
    [{**_API, "endpoint_id": "unrelated"}],
    [_API, {"type": "admin_api", "endpoint_id": _API["endpoint_id"]}],
    [_API, {**_API, "endpoint": "https://example.org/other"}],
])
def test_unresolved_access_binding_fails_closed(sqlite_inputs, methods):
    _set_legacy_access(sqlite_inputs, {"access_methods": methods})
    for apply in (False, True):
        with pytest.raises(migration.MigrationError, match="^invalid_source$"):
            migration.migrate_graph(*sqlite_inputs, apply=apply)
    db = create_engine(sqlite_inputs[2])
    with db.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM catalog_objects")) == 0
    db.dispose()


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize("apply", [False, True])
def test_duplicate_url_cannot_hide_a_reserved_endpoint_id(sqlite_inputs, explicit, apply):
    shadowed = {"type": "REST API", "url": _WEB["url"]}
    if explicit:
        shadowed["id"] = _API["endpoint_id"]
    _set_legacy_access(sqlite_inputs, {
        "endpoints": [_WEB, shadowed],
        "access_methods": [_API],
    })
    with pytest.raises(migration.MigrationError, match="^invalid_source$"):
        migration.migrate_graph(*sqlite_inputs, apply=apply)
    db = create_engine(sqlite_inputs[2])
    try:
        with db.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM catalog_objects")) == 0
    finally:
        db.dispose()


def test_restore_api_beside_stale_implicit_web_binding(sqlite_inputs):
    data = {
        "endpoints": [_WEB],
        "access_methods": [
            {
                "type": "admin_web",
                "endpoint": "https://example.org/old",
                "endpoint_id": "web-443-example-org",
            },
            _API,
        ],
    }
    _set_legacy_access(sqlite_inputs, data)
    report = migration.migrate_graph(*sqlite_inputs, apply=True)
    assert report["counts"]["restored_access_endpoints"] == 1
    db = create_engine(sqlite_inputs[2])
    try:
        with db.connect() as conn:
            row = conn.execute(
                text("SELECT data_json, graph_type FROM catalog_objects WHERE id='s'")
            ).one()
            payload = json.loads(row.data_json)
            assert row.graph_type == "legacy.v02.service"
            assert payload["access_methods"] == data["access_methods"]
            web, api = payload["endpoints"]
            assert web == _WEB
            assert api["id"] == _API["endpoint_id"] and api["url"] == _API["endpoint"]
    finally:
        db.dispose()


def test_postgresql_does_not_restore_missing_access_endpoints(restored_pg_inputs):
    _set_legacy_access(restored_pg_inputs, {"access_methods": [_API]})
    for apply in (False, True):
        with pytest.raises(migration.MigrationError, match="^invalid_source$"):
            migration.migrate_graph(*restored_pg_inputs, apply=apply)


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


@pytest.fixture
def restored_pg_inputs(migrated_pg_engine, pg_database_name):  # noqa: F811
    with migrated_pg_engine.begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO audit_events(action,actor,summary) VALUES ('update','u','Synthetic')"
        )
    seed(migrated_pg_engine)
    with database(pg_database_name) as backup, database(pg_database_name) as target:
        yield _pg_url(pg_database_name), backup, target


@pytest.mark.parametrize("ahead", [False, True])
def test_upgrade_only_a_restored_pg_copy(
    restored_pg_inputs, migrated_pg_engine, ahead,  # noqa: F811
):
    db = create_engine(restored_pg_inputs[2])
    try:
        if ahead:
            with db.begin() as conn:
                conn.exec_driver_sql("ALTER SEQUENCE audit_events_id_seq RESTART WITH 23")
        for apply, status in ((False, "ready"), (True, "migrated"), (True, "already_migrated")):
            assert migration.migrate_graph(*restored_pg_inputs, apply=apply)["status"] == status
            with db.connect() as conn:
                assert conn.exec_driver_sql(
                    "SELECT last_value, is_called FROM audit_events_id_seq"
                ).one() == ((23, False) if ahead else (1, True))
        assert "graph_types" not in inspect(migrated_pg_engine).get_table_names()
    finally:
        db.dispose()


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.parametrize("apply", [False, True])
def test_reject_occupied_next_id_before_ddl(restored_pg_inputs, installed, apply, monkeypatch):
    if installed:
        assert migration.migrate_graph(*restored_pg_inputs, apply=True)["status"] == "migrated"
    db = create_engine(restored_pg_inputs[2])
    try:
        with db.begin() as conn:
            assert conn.exec_driver_sql("SELECT id FROM audit_events").scalar_one() == 1
            conn.exec_driver_sql("ALTER SEQUENCE audit_events_id_seq RESTART WITH 1")
        monkeypatch.setattr(
            migration, "install_graph_storage", lambda conn: pytest.fail("unexpected installation")
        )
        with pytest.raises(migration.MigrationError, match="^target_mismatch$") as exc:
            migration.migrate_graph(*restored_pg_inputs, apply=apply)
        assert exc.value.tables == ("audit_events",)
        with db.connect() as conn:
            assert inspect(conn).has_table("graph_types") is installed
            assert conn.exec_driver_sql(
                "SELECT last_value, is_called FROM audit_events_id_seq"
            ).one() == (1, False)
    finally:
        db.dispose()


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


@pytest.mark.parametrize("invalid", [0, 1])
def test_raw_boolean_checked_on_both_sqlite_inputs(sqlite_inputs, invalid):
    for i, url in enumerate(sqlite_inputs[:2]):
        db = create_engine(url)
        with db.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO principals(id, principal_type, login, display_name, catalog_role,
                                       active, project_creator)
                VALUES ('u','human','ada','Ada','catalog_owner',1,:flag)
            """),
                {"flag": 2 if invalid == i else 1},
            )
        db.dispose()
    for apply in (False, True):
        with pytest.raises(migration.MigrationError, match="^invalid_sqlite_value$") as exc:
            migration.migrate_graph(*sqlite_inputs, apply=apply)
        assert exc.value.tables == ("principals",)
    db = create_engine(sqlite_inputs[2])
    try:
        assert "graph_types" not in inspect(db).get_table_names()
    finally:
        db.dispose()


@pytest.fixture
def mixed_audit_inputs(sqlite_inputs):
    import json

    for url in sqlite_inputs[:2]:
        db = create_engine(url)
        with db.begin() as conn:
            for owner, action, details in (
                ("h", "update", {"object_ref": "host:h"}),
                ("gone", "delete", {}),
                (
                    "s",
                    "relationship_create",
                    {
                        "relation_type": "routes_via",
                        "from_ref": "service:s",
                        "to_ref": "host:h",
                        "path_instances": {"service:s": "s1", "host:h": "h1"},
                    },
                ),
            ):
                conn.execute(
                    text("""
                    INSERT INTO audit_events(object_id, action, actor, summary, details_json,
                                             created_at)
                    VALUES (:owner,:action,'u','synthetic',:data,'2026-01-01 00:00:00')
                """),
                    {
                        "owner": owner,
                        "action": action,
                        "data": json.dumps({"event": action, "version": 1, **details}),
                    },
                )
        db.dispose()
    return sqlite_inputs


def test_unbound_audit_reconciled_without_public_id_inference(mixed_audit_inputs):
    for apply, status in (
        (False, "ready"),
        (True, "migrated"),
        (False, "already_migrated"),
        (True, "already_migrated"),
    ):
        report = migration.migrate_graph(*mixed_audit_inputs, apply=apply)
        assert report["status"] == status
        assert report["counts"]["audit_events"] == 3
        assert report["counts"]["unbound_legacy_audit"] == 2


@pytest.mark.parametrize("damage", [
    "object_instance_id = NULL WHERE id = 3",
    "peer_instance_ids = ARRAY['s1'] WHERE id = 3",
    "peer_instance_ids = '{}' WHERE id = 1",  # genuinely unbound: both columns must stay NULL
])
def test_retry_checks_stored_audit_bindings_without_repair(mixed_audit_inputs, damage):
    assert migration.migrate_graph(*mixed_audit_inputs, apply=True)["status"] == "migrated"
    db = create_engine(mixed_audit_inputs[2])
    query = "SELECT object_instance_id, peer_instance_ids FROM audit_events ORDER BY id"
    try:
        with db.begin() as conn:
            assert conn.exec_driver_sql(query).all() == [
                (None, None), (None, None), ("s1", ["h1"])
            ]
            assert conn.exec_driver_sql(f"UPDATE audit_events SET {damage}").rowcount == 1
            damaged = conn.exec_driver_sql(query).all()
        for apply in (False, True):
            with pytest.raises(migration.MigrationError, match="^target_mismatch$") as exc:
                migration.migrate_graph(*mixed_audit_inputs, apply=apply)
            assert exc.value.tables == ("audit_events",)
            with db.connect() as conn:
                assert conn.exec_driver_sql(query).all() == damaged
    finally:
        db.dispose()


def test_comment_binding_agrees_across_dry_run_apply_and_retry(sqlite_inputs):
    from dataclasses import replace

    from sqlalchemy.orm import Session
    from test_graph_transactions import _seed

    from blockwart.services.comments import add_object_comment

    source, backup, target = map(create_engine, sqlite_inputs)
    try:
        context = _seed(source)
        context = replace(
            context, principal=replace(context.principal, service_token_audience="api")
        )
        with Session(source) as session, session.begin():
            add_object_comment(
                session,
                context,
                object_id="h",
                body="Synthetic migration fixture",
                idempotency_key="graph-migration-comment",
                idempotency_ttl_seconds=900,
            )
        with source.connect() as src, backup.connect() as dst:
            src.connection.driver_connection.backup(dst.connection.driver_connection)
        for apply in (False, True, True):
            report = migration.migrate_graph(*sqlite_inputs, apply=apply)
            assert report["counts"]["audit_events"] == 1
            assert report["counts"]["unbound_legacy_audit"] == 0
        with target.connect() as conn:
            assert conn.execute(
                text("SELECT object_instance_id,peer_instance_ids FROM audit_events")
            ).one() == ("h1", [])
    finally:
        for engine in (source, backup, target):
            engine.dispose()


def test_cli_reports_ambiguous_reference_without_echo_and_allows_corrected_retry(
    sqlite_inputs, monkeypatch, capsys,
):
    from blockwart.cli.database import main

    for key, url in zip(("SOURCE", "BACKUP", "TARGET"), sqlite_inputs, strict=True):
        monkeypatch.setenv(f"BLOCKWART_MIGRATION_{key}_URL", url)

    source, backup, target = map(create_engine, sqlite_inputs)
    try:
        # Even an existing ID is ambiguous without its explicit kind.
        with source.begin() as conn:
            conn.execute(text("""
                INSERT INTO catalog_objects
                    (id, instance_id, kind, label, status, provenance_json, data_json)
                VALUES ('guide','g1','project','Private label','active','{"source_type":"unknown"}',
                        '{"related_assets":["service:s","h"], "notes":"private notes"}')
            """))
        with source.connect() as src, backup.connect() as dst:
            src.connection.driver_connection.backup(dst.connection.driver_connection)

        for flags in ([], ["--apply"]):
            assert main(["migrate-graph", *flags]) == 1
            assert capsys.readouterr() == (
                "",
                "database_migrate_graph_error=invalid_source "
                "stage=catalog_identity_and_references object_id=guide "
                "field=data.related_assets[1]\n",
            )
            assert "graph_types" not in inspect(target).get_table_names()
            with target.connect() as conn:
                assert conn.scalar(text("SELECT count(*) FROM catalog_objects")) == 0
                assert conn.scalar(text("SELECT count(*) FROM relationships")) == 0
            with source.connect() as conn:
                assert '"h"' in conn.scalar(
                    text("SELECT data_json FROM catalog_objects WHERE id='guide'")
                )

        with source.begin() as conn:
            conn.execute(
                text("UPDATE catalog_objects SET data_json=:value WHERE id='guide'"),
                {"value": '{"related_assets":["service:s","host:h"], "notes":"private notes"}'},
            )
        assert main(["migrate-graph", "--apply"]) == 1
        assert capsys.readouterr().err.startswith("database_migrate_graph_error=backup_mismatch ")
        with source.connect() as src, backup.connect() as dst:
            src.connection.driver_connection.backup(dst.connection.driver_connection)
        assert main(["migrate-graph"]) == 0
        assert '"ready"' in capsys.readouterr().out
        assert main(["migrate-graph", "--apply"]) == 0
        assert '"migrated"' in capsys.readouterr().out
        with target.connect() as conn:
            assert '"host:h"' in conn.scalar(
                text("SELECT data_json FROM catalog_objects WHERE id='guide'")
            )
    finally:
        for engine in (source, backup, target):
            engine.dispose()


def test_cli_graph_collection_failure_has_stage_but_no_untrusted_location(
    sqlite_inputs, monkeypatch, capsys,
):
    from blockwart.cli.database import main

    for key, url in zip(("SOURCE", "BACKUP", "TARGET"), sqlite_inputs, strict=True):
        monkeypatch.setenv(f"BLOCKWART_MIGRATION_{key}_URL", url)
    for url in sqlite_inputs[:2]:
        db = create_engine(url)
        try:
            with db.begin() as conn:
                conn.execute(text("UPDATE relationships SET to_ref='service:private'"))
        finally:
            db.dispose()
    assert main(["migrate-graph", "--apply"]) == 1
    assert capsys.readouterr() == (
        "",
        "database_migrate_graph_error=invalid_source stage=catalog_nodes_and_relationships\n",
    )
