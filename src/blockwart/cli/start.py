from __future__ import annotations

import os
import sys

from blockwart.config import get_settings, postgres_url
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
        postgres_url(settings.database_url)
    except ValueError:
        print(
            "startup_error=configure_postgresql BLOCKWART_DATABASE_URL required; "
            "remove BLOCKWART_SQLITE_* and use blockwart-db migrate-graph for legacy catalogs",
            file=sys.stderr,
        )
        return 1

    try:
        check_database_readiness(settings)
    except DatabaseReadinessError as exc:
        print(f"startup_error={exc.code}", file=sys.stderr)
        return 1

    os.execv(UVICORN_COMMAND[0], UVICORN_COMMAND)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
