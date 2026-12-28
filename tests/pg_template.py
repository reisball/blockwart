"""Private, uniquely named PostgreSQL databases, never the configured database."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

from sqlalchemy import create_engine, make_url
from sqlalchemy.engine import URL


def admin_url() -> URL:
    url = make_url(os.environ["BLOCKWART_TEST_PG_URL"])
    if url.get_backend_name() != "postgresql":
        raise ValueError("BLOCKWART_TEST_PG_URL must point to PostgreSQL")
    return url.set(database="postgres")


@contextmanager
def database(template: str | None = None) -> Iterator[str]:
    admin = admin_url()
    name = "bw_case_" + uuid4().hex
    engine = create_engine(admin, isolation_level="AUTOCOMMIT")
    quote = engine.dialect.identifier_preparer.quote_identifier
    source = f" TEMPLATE {quote(template)}" if template else ""
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE {quote(name)}{source}")
        try:
            yield admin.set(database=name).render_as_string(hide_password=False)
        finally:
            with engine.connect() as conn:
                conn.exec_driver_sql(f"DROP DATABASE {quote(name)} WITH (FORCE)")
    finally:
        engine.dispose()
