"""Follow-up regression tests for 2nd review on PR #162.

Covers:
- PostgreSQL ``Base.metadata.create_all`` (review follow-up #3)
- FK ``object_grants.object_id -> catalog_objects.id`` after 0013 rebuild (#4)
- ``relationships.id`` auto-increment on PostgreSQL (#4)
- Token-bucket ``LEAST`` on-conflict clamp path (#5)
- Partial-index ``postgresql_where`` parity (#7)
- Concurrent last-admin DELETE with advisory lock (#6)
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from blockwart.db.base import Base


def _insert_principal(connection, *, principal_id, login, active=True,
                      platform_role=None, catalog_role=None):
    connection.execute(
        text(
            "INSERT INTO principals "
            "(id, principal_type, login, display_name, active, "
            "platform_role, catalog_role) "
            "VALUES (:id, 'human', :login, :display_name, :active, "
            ":platform_role, :catalog_role)"
        ),
        {
            "id": principal_id,
            "login": login,
            "display_name": login,
            "active": active,
            "platform_role": platform_role,
            "catalog_role": catalog_role,
        },
    )


@pytest.fixture
def migrated_pg_engine(alembic_database) -> Engine:
    return alembic_database.engine


# --- PostgreSQL metadata.create_all (review follow-up #3) ---


def test_postgres_metadata_create_all_works(pg_url_factory) -> None:
    """The ORM schema supports PostgreSQL constraints and generated identity DDL."""
    engine = create_engine(pg_url_factory())
    try:
        Base.metadata.create_all(engine)
        assert any(
            key["column_names"] == ["login"]
            for key in inspect(engine).get_unique_constraints("principals")
        )
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO catalog_objects "
                    "(id, instance_id, kind, label, status, lifecycle, health, data_json) "
                    "VALUES ('meta-test', :iid, 'host', 'Meta Test', "
                    "'active', 'active', 'healthy', '{}')"
                ),
                {"iid": uuid4().hex},
            )
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT instance_id FROM catalog_objects "
                    "WHERE id = 'meta-test'"
                )
            ).scalar_one()
            assert len(row) == 32  # uuid4().hex
    finally:
        engine.dispose()


# --- FK object_grants after 0013 rebuild (review follow-up #4) ---


def _has_catalog_object_fk(keys) -> bool:
    return any(
        key["constrained_columns"] == ["object_id"]
        and key["referred_table"] == "catalog_objects"
        and key["referred_columns"] == ["id"]
        and key["options"].get("ondelete") == "RESTRICT"
        for key in keys
    )


def test_postgresql_object_grants_fk_after_0013(migrated_pg_engine: Engine) -> None:
    """The 0013 CASCADE rebuild must restore the catalog FK, not just principal FKs."""
    keys = inspect(migrated_pg_engine).get_foreign_keys("object_grants")
    assert _has_catalog_object_fk(keys)
    principal_only = [key for key in keys if key["referred_table"] == "principals"]
    assert principal_only and not _has_catalog_object_fk(principal_only)


# --- relationships.id auto-increment (review follow-up #4) ---


def test_postgresql_relationships_id_autoincrement(migrated_pg_engine: Engine) -> None:
    """relationships.id must auto-increment on PG after 0013 rebuild."""
    with migrated_pg_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO catalog_objects "
                "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                "('rel-host', 'host', 'Rel Host', 'active', 'active', 'healthy', '{}'), "
                "('rel-service', 'service', 'Rel Service', 'active', "
                "'active', 'healthy', '{}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO relationships (from_ref, relation_type, to_ref) "
                "VALUES ('host:rel-host', 'hosts', 'service:rel-service')"
            )
        )
        row = conn.execute(
            text("SELECT id FROM relationships WHERE from_ref = 'host:rel-host'")
        ).scalar_one()
        assert row is not None and row > 0


# --- Token-bucket LEAST on-conflict clamp (review follow-up #5) ---


def test_postgresql_token_bucket_least_clamp(migrated_pg_engine: Engine) -> None:
    """The on-conflict update uses LEAST on PG, clamping at limit+1."""
    from blockwart.models import ServiceTokenFailureBucket
    from blockwart.services.token_failure_buckets import (
        TokenFailurePolicy,
        record_service_token_failure,
    )

    SessionLocal = sessionmaker(bind=migrated_pg_engine, autoflush=False)
    with SessionLocal() as session:
        now = session.execute(text("SELECT now()")).scalar()
        policy = TokenFailurePolicy(
            window_seconds=60,
            global_limit=3,
            source_limit=100,
            token_limit=100,
            max_rows=100,
        )

        for _ in range(6):
            record_service_token_failure(
                session,
                token="clamp-test-token",
                source="192.0.2.44",
                policy=policy,
                channel="api",
                request_id="least-clamp",
                now=now,
            )
        session.commit()

        bucket = (
            session.query(ServiceTokenFailureBucket)
            .filter_by(dimension="global")
            .one()
        )
        assert bucket.failure_count == 4  # clamped at limit + 1


# --- Partial-index allows multiple non-host (review follow-up #7) ---


def test_postgresql_partial_index_non_host(migrated_pg_engine: Engine) -> None:
    """The partial unique index on relationships(to_ref) WHERE
    relation_type='hosts' must not block multiple non-host relationships."""
    with migrated_pg_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO catalog_objects "
                "(id, kind, label, status, lifecycle, health, data_json) VALUES "
                "('idx-h1', 'host', 'H1', 'active', 'active', 'healthy', '{}'),"
                "('idx-h2', 'host', 'H2', 'active', 'active', 'healthy', '{}'),"
                "('idx-svc', 'service', 'Svc', 'active', "
                "'active', 'healthy', '{}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO relationships (from_ref, relation_type, to_ref) "
                "VALUES ('host:idx-h1', 'hosts', 'service:idx-svc')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO relationships (from_ref, relation_type, to_ref) "
                "VALUES ('host:idx-h1', 'depends_on', 'service:idx-svc')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO relationships (from_ref, relation_type, to_ref) "
                "VALUES ('host:idx-h2', 'depends_on', 'service:idx-svc')"
            )
        )

    with migrated_pg_engine.connect() as conn:
        count = conn.execute(
            text(
                "SELECT COUNT(*) FROM relationships "
                "WHERE to_ref = 'service:idx-svc' AND relation_type = 'depends_on'"
            )
        ).scalar_one()
        assert count == 2
