import pytest
from release_support import connect
from sqlalchemy.exc import DBAPIError

from blockwart.release.backup import _STOPPED


def test_hidden_autovacuum_does_not_mask_a_hidden_client(pg_url_factory) -> None:
    with connect(pg_url_factory()) as db:
        # Reproduce PG17's non-superuser projection without racing an autovacuum cycle.
        db.exec_driver_sql(
            """
            CREATE TEMP TABLE pg_stat_activity AS
            SELECT current_database() AS datname, pg_backend_pid() + 1 AS pid,
                   NULL::text AS backend_type, NULL::oid AS usesysid
            """
        )
        db.exec_driver_sql(_STOPPED)

        # A foreign client also has a hidden backend type, but retains its session user.
        db.exec_driver_sql(
            """
            INSERT INTO pg_stat_activity
            VALUES (current_database(), pg_backend_pid() + 2, NULL, 12345)
            """
        )
        with pytest.raises(DBAPIError, match="expected exclusive maintenance window"):
            db.exec_driver_sql(_STOPPED)
