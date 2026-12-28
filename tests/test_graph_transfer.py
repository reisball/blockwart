"""Synthetic transfer through the real, independently migrated 0034 schemas."""

import pytest
import sqlalchemy as sa
from alembic import command
from test_postgresql_compat_regressions import (
    PG_SKIP,
    migrated_pg_engine,  # noqa: F401
    pg_database_name,  # noqa: F401
)

from blockwart.db.base import Base
from blockwart.db.graph_storage import SOURCE_REVISION, install_graph_storage
from blockwart.db.graph_transfer import assert_empty_target, copy_rows
from blockwart.db.migrations import build_alembic_config

pytestmark = PG_SKIP

# Exercise every 0034 application table, including an orphan source mapping,
# deleted object clock, inactive principal and unbound historical audit.
_ROWS = """
INSERT INTO principals
    (id, principal_type, login, display_name, platform_role, catalog_role, active, project_creator)
VALUES ('u', 'human', 'ada', 'Äda', 'admin', 'catalog_owner', 1, 0),
       ('v', 'service_account', 'agent', 'Agent', NULL, 'catalog_owner', 0, 1);
INSERT INTO password_credentials (principal_id, password_hash) VALUES ('u', 'synthetic');
INSERT INTO browser_sessions (id, principal_id, token_hash, csrf_hash, expires_at)
VALUES ('browser', 'u', 'synthetic', 'csrf', '2100-01-01 00:00:00');
INSERT INTO login_challenges (id, token_hash, expires_at)
VALUES ('challenge', 'test', '2100-01-01 00:00:00');
INSERT INTO service_tokens (id, principal_id, name, token_hash, token_prefix)
VALUES ('t', 'v', 'Test', 'synthetic', 'prefix');
INSERT INTO service_token_failure_buckets
    (id, dimension, key_hash, window_start, expires_at, event_emitted)
VALUES (31, 'global', 'test', CURRENT_TIMESTAMP, '2100-01-01 00:00:00', 1);
INSERT INTO security_events (id, principal_id, channel, event_type, outcome)
VALUES (38, 'u', 'ui', 'test', 'success');
INSERT INTO idempotency_records
    (id, principal_id, operation_context, key_hash, request_hash, created_at, expires_at)
VALUES (42, 'u', 'test', 'key', 'request', CURRENT_TIMESTAMP, '2100-01-01 00:00:00');
INSERT INTO catalog_objects
    (id, instance_id, kind, label, status, lifecycle, health, data_json, revision, provenance_json)
VALUES ('h', 'h1', 'host', 'Host', 'active', 'active', 'healthy', '{ "extra": null }', 7, '{}'),
       ('s', 's1', 'service', 'Service', 'active', 'active', 'healthy', '{}', 2, '{}'),
       ('p', 'p1', 'project', 'Project', 'active', NULL, NULL, '{}', 5, '{}');
INSERT INTO object_revision_clocks VALUES ('gone', 91);
INSERT INTO relationships (id, from_ref, relation_type, to_ref)
VALUES (57, 'host:h', 'hosts', 'service:s');
INSERT INTO object_grants (id, object_id, principal_id, role, scope)
VALUES (49, 'h', 'u', 'owner', 'responsibility');
INSERT INTO object_comments
    (id, object_id, object_instance_id, object_created_at, body, format, origin, created_at)
VALUES ('c', 'p', 'p1', CURRENT_TIMESTAMP, 'Text', 'plain_text', 'legacy', CURRENT_TIMESTAMP);
INSERT INTO project_records
    (id, project_instance_id, kind, version, data_json, created_at, updated_at)
VALUES ('r', 'p1', 'page', 1, '{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP);
INSERT INTO project_record_versions
    (entry_id, version, data_json, author_id, author_label, origin, created_at)
VALUES ('r', 1, '{}', 'u', 'Ada', 'ui', CURRENT_TIMESTAMP);
INSERT INTO project_record_events
    (id, record_id, project_instance_id, kind, data_json,
     author_id, author_label, origin, created_at)
VALUES ('e', 'r', 'p1', 'comment', '{}', 'u', 'Ada', 'ui', CURRENT_TIMESTAMP);
INSERT INTO safe_operations (id, object_id, instance_id, actor, channel, action, cas, state)
VALUES ('op', 'gone', 'gone1', 'u', 'api', 'write', 1, 'succeeded');
INSERT INTO audit_events (id, object_id, action, actor, summary, created_at)
VALUES (83, 'gone', 'delete', 'u', 'Deleted', '2026-03-29 01:59:59.123456');
INSERT INTO service_observations (id, object_id, object_instance_id, provider, state)
VALUES (91, 's', 's1', 'gatus', 'healthy');
INSERT INTO service_check_leases (id, object_id, object_instance_id, provider, due_at)
VALUES (93, 's', 's1', 'gatus', CURRENT_TIMESTAMP);
INSERT INTO service_release_observations (id, object_id, object_instance_id, provider, target_key)
VALUES (95, 's', 's1', 'github_releases', 'key');
INSERT INTO service_release_check_leases (id, object_id, object_instance_id, provider, due_at)
VALUES (97, 's', 's1', 'github_releases', CURRENT_TIMESTAMP);
INSERT INTO source_snapshots (id, collector, collected_at, digest, entry_count, mapping_count)
VALUES ('snap', 'test', CURRENT_TIMESTAMP, hex(zeroblob(32)), 1, 1);
INSERT INTO source_entries
    (id, snapshot_id, source_uri, entry_key, classification, intent, presence, decision_reason,
     observed_at, entry_fingerprint, source_fingerprint)
VALUES (123, 'snap', 'test.md', '', 'operational', 'expect_object', 'present',
        'operational_inventory', CURRENT_TIMESTAMP, hex(zeroblob(32)), hex(zeroblob(32)));
INSERT INTO source_entry_mappings
    (id, snapshot_id, entry_row_id, object_id, role, imported_entry_fingerprint)
VALUES (199, 'snap', 123, 'gone', 'primary', hex(zeroblob(32)))
"""


@pytest.fixture
def source(tmp_path):
    url = f"sqlite:///{tmp_path / 'source.sqlite'}"
    command.upgrade(build_alembic_config(url), SOURCE_REVISION)
    engine = sa.create_engine(url)
    try:
        with engine.begin() as conn:
            for statement in _ROWS.split(";"):
                conn.exec_driver_sql(statement)
            yield conn
    finally:
        engine.dispose()


@pytest.fixture
def database(migrated_pg_engine):  # noqa: F811
    return migrated_pg_engine


def test_transfer_rolls_back_retries_and_preserves_every_table(source, database):
    with database.connect() as target:
        assert_empty_target(target)
        copy_rows(source, target)
        target.rollback()
        assert_empty_target(target)

    with database.begin() as target:
        target.exec_driver_sql("SET LOCAL TIME ZONE 'Europe/Berlin'")
        copy_rows(source, target)
        for table in Base.metadata.sorted_tables:
            statement = sa.select(table).order_by(*table.primary_key.columns)
            expected = source.execute(statement).all()
            assert expected and target.execute(statement).all() == expected, table.name
            column = table.autoincrement_column
            if column is not None:
                maximum = source.scalar(sa.select(sa.func.max(column)))
                assert (
                    target.scalar(
                        sa.select(
                            sa.func.nextval(sa.func.pg_get_serial_sequence(table.name, column.name))
                        )
                    )
                    == maximum + 1
                )
        install_graph_storage(target)
        assert target.exec_driver_sql(
            "SELECT id,source_instance_id,target_instance_id FROM relationships"
        ).one() == (57, "h1", "s1")
        assert (
            target.exec_driver_sql(
                "INSERT INTO catalog_objects(id, instance_id, kind, label, status, data_json) "
                "VALUES ('gone','new','project','Reused','active','{}')"
            ).rowcount
            == 1
        )
        assert target.scalar(sa.text("SELECT revision FROM catalog_objects WHERE id='gone'")) == 92


def test_refuse_used_target_and_modified_seed(source, database):
    with database.begin() as target:
        target.exec_driver_sql("INSERT INTO object_revision_clocks VALUES ('existing', 44)")
        with pytest.raises(ValueError, match="not empty"):
            copy_rows(source, target)
        assert target.exec_driver_sql("SELECT * FROM object_revision_clocks").all() == [
            ("existing", 44)
        ]
        assert not target.scalar(sa.text("SELECT count(*) FROM audit_events"))
        target.rollback()
    with database.begin() as target:
        target.exec_driver_sql("UPDATE principal_invariant_counts SET active_count = 1")
        with pytest.raises(ValueError, match="invariant counts"):
            assert_empty_target(target)
        target.rollback()
    with database.begin() as target:
        target.exec_driver_sql("SELECT nextval(pg_get_serial_sequence('audit_events','id'))")
        with pytest.raises(ValueError, match="target sequence"):
            assert_empty_target(target)


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("UPDATE principals SET project_creator=2", "principals.project_creator"),
        ("UPDATE audit_events SET created_at='2026-01-01 00:00:00.1234567'", "audit_events"),
        ("UPDATE object_revision_clocks SET revision=9", "revision clocks"),
        ("UPDATE principal_invariant_counts SET active_count=0", "invariant counts"),
    ],
)
def test_refuse_lossy_coercion_or_counter_repair(source, database, damage, reason):
    source.exec_driver_sql(damage)
    with pytest.raises(ValueError, match=reason), database.begin() as target:
        copy_rows(source, target)
    with database.begin() as target:
        assert_empty_target(target)
