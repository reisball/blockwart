from __future__ import annotations

import os
import sys

from sqlalchemy import make_url

from blockwart.config import get_settings
from blockwart.db.migrations import DatabaseMigrationError, upgrade_database
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness

UVICORN_COMMAND = [
    sys.executable,
    "-m",
    "uvicorn",
    "blockwart.main:app",
    "--host",
    "0.0.0.0",
    "--port",
    "8000",
    "--no-proxy-headers",
]


def main() -> int:
    try:
        settings = get_settings()
        if make_url(settings.database_url).get_backend_name() != "postgresql":
            upgrade_database()
    except DatabaseMigrationError:
        print("startup_error=database_migration_failed", file=sys.stderr)
        return 1

    try:
        check_database_readiness(get_settings())
    except DatabaseReadinessError as exc:
        print(f"startup_error={exc.code}", file=sys.stderr)
        return 1

    os.execv(UVICORN_COMMAND[0], UVICORN_COMMAND)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
