from __future__ import annotations

import os
import sys

from pydantic import ValidationError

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
    except ValueError as exc:
        hint = "check BLOCKWART_* settings"
        if isinstance(exc, ValidationError):
            # Only fixed monitoring bounds messages are public; never print
            # validation inputs, URLs or arbitrary exception details.
            error = exc.errors(include_input=False, include_context=False, include_url=False)[0]
            if error["type"] == "configure_postgresql":
                return _database_error()
            if error["type"] == "monitoring_bounds":
                hint = error["msg"]
        print(f"startup_error=invalid_settings {hint}", file=sys.stderr)
        return 1

    try:
        postgres_url(settings.database_url)
    except ValueError:
        return _database_error()

    try:
        check_database_readiness(settings)
    except DatabaseReadinessError as exc:
        print(f"startup_error={exc.code}", file=sys.stderr)
        return 1

    os.execv(UVICORN_COMMAND[0], UVICORN_COMMAND)
    return 0


def _database_error() -> int:
    print(
        "startup_error=configure_postgresql BLOCKWART_DATABASE_URL required; "
        "remove BLOCKWART_SQLITE_* and use blockwart-db migrate-graph for legacy catalogs",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
