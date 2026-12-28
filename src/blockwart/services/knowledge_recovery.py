"""Private, data-only, same-schema PostgreSQL recovery for reviewed Knowledge apply."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from blockwart.db.base import Base
from blockwart.db.graph_research import check_research_links, research_links_installed
from blockwart.db.graph_storage import check_graph_types


class KnowledgeApplyError(RuntimeError):
    def __init__(self, code: str, *, database_replaced: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.database_replaced = database_replaced


def _tables(session: Session) -> list[str]:
    # Identifiers come only from the application, never from an archive.
    # An earlier graph and its same-schema archives have no research links.
    tables = {*Base.metadata.tables, "alembic_version", "graph_types"}
    if research_links_installed(session):
        tables.add("project_research_links")
    return sorted(tables)


def check_layout(session: Session) -> None:
    conn = session.connection()
    tables = _tables(session)
    if sorted(inspect(conn).get_table_names()) != tables:
        raise KnowledgeApplyError("postgresql_graph_required")
    try:
        check_graph_types(conn)
        if "project_research_links" in tables:
            check_research_links(conn)
    except ValueError as exc:
        raise KnowledgeApplyError("postgresql_graph_required") from exc
    if (
        session.scalar(
            text(
                "SELECT tgenabled FROM pg_trigger WHERE tgrelid = 'catalog_objects'::regclass "
                "AND tgname = 'catalog_revision_advance'"
            )
        )
        != "O"
    ):
        raise KnowledgeApplyError("integrity_failure")
    if session.scalar(
        text(
            "SELECT EXISTS (SELECT FROM pg_constraint WHERE NOT convalidated "
            "AND connamespace = current_schema()::regnamespace)"
        )
    ):
        raise KnowledgeApplyError("integrity_failure")


def lock_catalog(session: Session) -> None:
    # Take all locks before the first snapshot-dependent read (READ COMMITTED).
    # Readers may continue; never wait behind a writer with stale evidence.
    tables = ", ".join(_tables(session))
    try:
        session.execute(text(f"LOCK TABLE {tables} IN EXCLUSIVE MODE NOWAIT"))
    except OperationalError as exc:
        if exc.orig.pgcode == "55P03":
            raise KnowledgeApplyError("catalog_busy") from exc
        raise
    check_layout(session)


def write_archive(session: Session, path: Path) -> None:
    with ZipFile(path, "w") as archive, session.connection().connection.cursor() as cursor:
        for name in _tables(session):
            with archive.open(name, "w", force_zip64=True) as output:
                cursor.copy_expert(f"COPY {name} TO STDOUT", output)


def stage_archive(session: Session, path: Path) -> None:
    # LIKE does not copy triggers or FKs. Generated columns are recomputed by
    # PostgreSQL; keys and CHECKs are verified here, live FKs before commit.
    with ZipFile(path) as archive, session.connection().connection.cursor() as cursor:
        tables = _tables(session)
        if archive.namelist() != tables:
            raise KnowledgeApplyError("backup_state_mismatch")
        for name in tables:
            cursor.execute(
                f"CREATE TEMP TABLE ka_{name} (LIKE {name} INCLUDING GENERATED "
                "INCLUDING CONSTRAINTS INCLUDING INDEXES) ON COMMIT DROP"
            )
            with archive.open(name) as source:
                cursor.copy_expert(f"COPY pg_temp.ka_{name} FROM STDIN", source)


def database_digest(session: Session, *, staged: bool = False, audit_id: int | None = None) -> str:
    """Bind the complete graph, history, auth and jobs, independent of physical row order."""
    digest = hashlib.sha256(b"blockwart:knowledge:postgresql:v1\n")
    for name in _tables(session):
        source = f"pg_temp.ka_{name}" if staged else name
        digest.update(name.encode("ascii") + b"\0")
        columns = session.execute(
            text(
                "SELECT attname, format_type(atttypid, atttypmod), attnotnull, attgenerated "
                "FROM pg_attribute WHERE attrelid = CAST(:name AS regclass) "
                "AND attnum > 0 AND NOT attisdropped ORDER BY attnum"
            ),
            {"name": source},
        )
        for column in columns:
            digest.update(json.dumps(tuple(column)).encode("utf-8") + b"\0")
        # Serialize in PostgreSQL (no float conversion of jsonb decimal values).
        rows = session.execute(
            text(f"SELECT row_to_json(t)::text FROM {source} t").execution_options(yield_per=512)
        )
        hashes = []
        for raw in rows.scalars():
            if name == "audit_events" and audit_id is not None:
                row = json.loads(raw)
                if row["id"] == audit_id:
                    # Only this audit's self-reference is excluded. Its real
                    # value is checked independently in the paired preflight.
                    details = json.loads(row["details_json"])
                    details["database_state_digest"] = "0" * 64
                    row["details_json"] = json.dumps(details, sort_keys=True)
                    raw = json.dumps(row, sort_keys=True)
            hashes.append(hashlib.sha256(raw.encode("utf-8")).digest())
        digest.update(len(hashes).to_bytes(8, "big"))
        for hashed in sorted(hashes):
            digest.update(hashed)
    return digest.hexdigest()


def restore_changes(session: Session) -> None:
    """Undo only the write surface of Apply; the complete pre-state must match afterwards."""
    # The locked post-state must already match the paired Apply audit. Apply
    # only adds grants, edges, objects and one audit, and updates objects/clocks.
    for name, key in (
        ("relationships", "id"),
        ("object_grants", "id"),
        ("audit_events", "id"),
        ("catalog_objects", "id"),
        ("object_revision_clocks", "object_id"),
    ):
        session.execute(
            text(
                f"DELETE FROM {name} t WHERE NOT EXISTS "
                f"(SELECT FROM pg_temp.ka_{name} b WHERE b.{key} = t.{key})"
            )
        )
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    # Restore the original revision rather than allocating another one.
    # Only the monotonic update trigger is suspended, only under the lock and
    # in this transaction. Graph identity, permissions and all FKs stay intact.
    session.execute(text("ALTER TABLE catalog_objects DISABLE TRIGGER catalog_revision_advance"))
    session.execute(
        text(
            "UPDATE catalog_objects t SET "
            "(label, status, lifecycle, health, summary, data_json, provenance_json, "
            "revision, updated_at) = (b.label, b.status, b.lifecycle, b.health, b.summary, "
            "b.data_json, b.provenance_json, b.revision, b.updated_at) "
            "FROM pg_temp.ka_catalog_objects b WHERE t.id = b.id AND t IS DISTINCT FROM b"
        )
    )
    session.execute(text("ALTER TABLE catalog_objects ENABLE TRIGGER catalog_revision_advance"))
    session.execute(
        text(
            "UPDATE object_revision_clocks t SET revision = b.revision "
            "FROM pg_temp.ka_object_revision_clocks b "
            "WHERE b.object_id = t.object_id AND t.revision <> b.revision"
        )
    )
