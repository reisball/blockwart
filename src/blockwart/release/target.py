"""Read-only target probe, run by the controller with a bounded lifetime."""

import os
import sys

from sqlalchemy import text
from sqlalchemy.orm import Session

from blockwart.db.graph_research import check_research_links, research_links_installed
from blockwart.db.graph_storage import check_graph_types
from blockwart.db.session import build_read_only_engine


def check_target(database_url: str, expected_revision: str) -> str:
    """Check the application search path on one connection, never upgrade it."""
    engine = build_read_only_engine(database_url)
    try:
        with Session(engine) as session:
            revision = session.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if revision != expected_revision:
                return "revision_mismatch"
            if not research_links_installed(session):
                return "research_links_missing"
            check_graph_types(session.connection())
            check_research_links(session.connection())
            return "compatible"
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        print(check_target(os.environ["BLOCKWART_DATABASE_URL"], sys.argv[1]))
    except Exception:  # Never emit database diagnostics or connection details.
        sys.exit(1)
