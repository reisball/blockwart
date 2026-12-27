"""Run each installed-wheel proof against its own local disposable PostgreSQL DB."""

import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, make_url


@contextmanager
def disposable_database() -> Iterator[str]:
    """Only use an explicit local test server; never upgrade the supplied database."""
    url = make_url(os.environ["BLOCKWART_TEST_PG_URL"])
    host = url.query.get("host", url.host)
    if (
        url.get_backend_name() != "postgresql"
        or not url.username
        or not url.database
        or not isinstance(host, str)
        or "," in host
        or (host not in ("localhost", "127.0.0.1", "::1") and not host.startswith("/"))
        or set(url.query) - {"host", "port"}
        or (url.host and "host" in url.query)
    ):
        raise ValueError("An explicit local disposable PostgreSQL fixture is required")
    name = "bw_package_smoke_" + uuid4().hex
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{name}"')
            try:
                yield url.set(database=name).render_as_string(hide_password=False)
            finally:
                conn.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


if __name__ == "__main__":
    with disposable_database() as url:
        env = dict(os.environ, BLOCKWART_SMOKE_DATABASE_URL=url)
        del env["BLOCKWART_TEST_PG_URL"]
        worker = Path(__file__).with_name("check-installed.sh")
        subprocess.run(["bash", str(worker), sys.argv[1]], env=env, check=True)
