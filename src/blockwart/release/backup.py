from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from blockwart.release.canonical import (
    create_exclusive_json,
    file_digest,
    fsync_directory,
    is_digest,
    read_json_document,
)
from blockwart.release.errors import ReleaseError
from blockwart.release.postgres import isolated_postgres, run

BACKUP_RECEIPT_SCHEMA_VERSION = 2
BACKUP_RECEIPT_MODE = "release-pre-cutover-backup"


@dataclass(frozen=True, slots=True)
class BackupReceipt:
    """Secret-free evidence describing one verified pre-release backup."""

    release_id: str
    source_commit: str
    backup_file: str
    backup_sha256: str
    snapshot_sha256: str
    receipt_sha256: str
    size_bytes: int
    created_at: str

    def summary(self) -> dict[str, Any]:
        return {
            "backup_file": self.backup_file,
            "backup_sha256": self.backup_sha256,
            "receipt_sha256": self.receipt_sha256,
            "size_bytes": self.size_bytes,
        }


def create_online_backup(
    *,
    database_url: str,
    backup_path: Path,
    release_id: str,
    source_commit: str,
    created_at: str,
    timeout_seconds: int = 300,
) -> BackupReceipt:
    """Bind the physical archive and its reproducible logical contents."""
    if backup_path.exists() or backup_path.is_symlink():
        raise ReleaseError("backup_target_exists", gate="database_backup")
    receipt_path = _receipt_path(backup_path)
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ReleaseError("backup_target_exists", gate="database_backup")
    snapshot = _archive(database_url, backup_path, gate="database_backup", timeout=timeout_seconds)
    payload = {
        "schema_version": BACKUP_RECEIPT_SCHEMA_VERSION,
        "mode": BACKUP_RECEIPT_MODE,
        "release_id": release_id,
        "source_commit": source_commit,
        "backup_file": backup_path.name,
        "backup_sha256": file_digest(backup_path),
        "size_bytes": backup_path.stat().st_size,
        "snapshot_sha256": snapshot,
        "created_at": created_at,
    }
    receipt_digest = create_exclusive_json(receipt_path, payload, mode=0o400)
    return BackupReceipt(
        release_id=release_id,
        source_commit=source_commit,
        backup_file=backup_path.name,
        backup_sha256=str(payload["backup_sha256"]),
        snapshot_sha256=snapshot,
        receipt_sha256=receipt_digest,
        size_bytes=int(payload["size_bytes"]),
        created_at=created_at,
    )


def verify_backup(
    backup_path: Path,
    receipt: BackupReceipt,
    *,
    gate: str,
    timeout_seconds: int = 300,
) -> None:
    """Re-verify digest, permissions, and archive integrity before trusting a backup."""
    if not backup_path.is_file() or backup_path.is_symlink():
        raise ReleaseError("backup_missing", gate=gate)
    backup_info = backup_path.lstat()
    mode = stat.S_IMODE(backup_info.st_mode)
    if mode != 0o400 or backup_info.st_uid != os.geteuid():
        raise ReleaseError("backup_unprotected", gate=gate)
    receipt_path = _receipt_path(backup_path)
    if not receipt_path.is_file() or receipt_path.is_symlink():
        raise ReleaseError("invalid_backup_receipt", gate=gate)
    receipt_info = receipt_path.lstat()
    if (
        receipt_info.st_uid != os.geteuid()
        or stat.S_IMODE(receipt_info.st_mode) != 0o400
        or file_digest(receipt_path) != receipt.receipt_sha256
    ):
        raise ReleaseError("invalid_backup_receipt", gate=gate)
    if file_digest(backup_path) != receipt.backup_sha256:
        raise ReleaseError("backup_digest_mismatch", gate=gate)
    stored = read_json_document(receipt_path, code="invalid_backup_receipt")
    expected_fields = {
        "schema_version",
        "mode",
        "release_id",
        "source_commit",
        "backup_file",
        "backup_sha256",
        "size_bytes",
        "snapshot_sha256",
        "created_at",
    }
    if (
        not isinstance(stored, dict)
        or set(stored) != expected_fields
        or stored.get("schema_version") != BACKUP_RECEIPT_SCHEMA_VERSION
        or stored.get("mode") != BACKUP_RECEIPT_MODE
        or stored.get("release_id") != receipt.release_id
        or stored.get("source_commit") != receipt.source_commit
        or stored.get("backup_file") != receipt.backup_file
        or stored.get("size_bytes") != receipt.size_bytes
        or stored.get("snapshot_sha256") != receipt.snapshot_sha256
        or stored.get("backup_file") != backup_path.name
        or stored.get("size_bytes") != backup_info.st_size
        or stored.get("created_at") != receipt.created_at
    ):
        raise ReleaseError("invalid_backup_receipt", gate=gate)
    if not is_digest(stored.get("backup_sha256")) or (
        stored.get("backup_sha256") != receipt.backup_sha256
    ):
        raise ReleaseError("backup_digest_mismatch", gate=gate)
    if _snapshot(backup_path, gate=gate, timeout=timeout_seconds) != receipt.snapshot_sha256:
        raise ReleaseError("backup_digest_mismatch", gate=gate)


def prune_managed_backups(
    backup_root: Path,
    *,
    retention: int,
    protected: tuple[Path, ...],
) -> tuple[str, ...]:
    """Bound managed backup attempts without touching unrelated host content.

    Only directories carrying a valid Blockwart pre-release receipt whose
    release id prefixes the directory name are eligible.  The current
    invocation is protected explicitly.  Failed rollback evidence is never
    pruned by the failing invocation because retention runs only after a fully
    verified successful cutover.
    """
    if not backup_root.exists():
        return ()
    protected_paths = {path for path in protected}
    candidates: list[Path] = []
    for directory in backup_root.iterdir():
        if directory in protected_paths:
            candidates.append(directory)
            continue
        if directory.is_symlink() or not directory.is_dir():
            continue
        receipt_path = directory / "pre-release.dump.receipt.json"
        if not receipt_path.is_file() or receipt_path.is_symlink():
            continue
        document = read_json_document(receipt_path, code="invalid_backup_receipt")
        if not isinstance(document, dict):
            continue
        release_id = document.get("release_id")
        if (
            document.get("schema_version") != BACKUP_RECEIPT_SCHEMA_VERSION
            or document.get("mode") != BACKUP_RECEIPT_MODE
            or not isinstance(release_id, str)
            or not directory.name.startswith(f"{release_id}-")
        ):
            continue
        candidates.append(directory)
    keep = set(
        sorted(
            candidates,
            key=lambda path: (path.stat().st_mtime_ns, path.name),
            reverse=True,
        )[:retention]
    )
    keep.update(protected_paths)
    removed: list[str] = []
    for directory in sorted(candidates, key=lambda path: path.name):
        if directory in keep:
            continue
        _remove_managed_backup_tree(directory)
        removed.append(directory.name)
    if removed:
        fsync_directory(backup_root)
    return tuple(removed)


def _snapshot(archive: Path, *, gate: str, timeout: int, data_only: bool = False) -> str:
    """Compare logical SQL, not archive timestamps. Never execute this output."""
    with tempfile.TemporaryFile() as output:
        options = ("--data-only", "--no-owner", "--no-privileges") if data_only else ()
        run(
            "pg_restore",
            "--file=-",
            "--restrict-key=ComparisonOnly",
            *options,
            str(archive),
            gate=gate,
            timeout=timeout,
            output=output,
        )
        output.seek(0)
        return hashlib.file_digest(output, "sha256").hexdigest()


def _archive(url: str, path: Path, *, gate: str, timeout: int) -> str:
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent) as output:
            run("pg_dump", "--format=custom", gate=gate, timeout=timeout, url=url, output=output)
            os.fsync(output.fileno())
            snapshot = _snapshot(Path(output.name), gate=gate, timeout=timeout)
            os.fchmod(output.fileno(), 0o400)
            os.link(output.name, path)
        fsync_directory(path.parent)
        return snapshot
    except OSError as exc:
        raise ReleaseError(f"{gate}_failed", gate=gate) from exc


# Blockwart owns a dedicated database with just the public application schema.
# Do not replay an archive over a different, empty or shared database.
_GUARD = """
DO $$ BEGIN
    IF to_regclass('public.alembic_version') IS NULL
       OR to_regclass('public.catalog_objects') IS NULL
       OR to_regclass('public.graph_types') IS NULL
       OR EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN ('information_schema','public')
                  AND nspname !~ '^pg_')
       OR EXISTS (SELECT FROM pg_largeobject_metadata)
       OR EXISTS (SELECT FROM pg_extension WHERE extname <> 'plpgsql')
       OR EXISTS (SELECT FROM pg_database WHERE datname=current_database()
                  AND datdba <> current_user::regrole)
    THEN RAISE EXCEPTION 'expected dedicated catalog'; END IF;
END $$;
"""
_STOPPED = """
DO $$ BEGIN
    IF EXISTS (SELECT FROM pg_stat_activity WHERE datname=current_database()
               AND pid <> pg_backend_pid()
               -- PG17 hides other roles' backend types but not their session user OIDs.
               -- Autovacuum workers have no session user.
               AND (backend_type = 'client backend'
                    OR (backend_type IS NULL AND usesysid IS NOT NULL)))
    THEN RAISE EXCEPTION 'expected exclusive maintenance window'; END IF;
END $$;
"""


def require_catalog(url: str, *, gate: str, timeout: int, stopped: bool = False) -> None:
    run(
        "psql",
        "-X",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        _GUARD + (_STOPPED if stopped else ""),
        url=url,
        timeout=timeout,
        gate=gate,
    )


def restore_candidate_copy(
    backup_path: Path, candidate_url: str, *, expected_sha256: str, gate: str, timeout: int
) -> str:
    """Rebuild indexes, constraints and data as the disposable database owner."""
    with backup_path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected_sha256:
            raise ReleaseError("backup_digest_mismatch", gate=gate)
        source.seek(0)
        run(
            "pg_restore",
            "--single-transaction",
            "--no-owner",
            "--no-privileges",
            "--dbname=postgres",
            url=candidate_url,
            gate=gate,
            timeout=timeout,
            source=source,
        )
    require_catalog(candidate_url, gate=gate, timeout=timeout)
    return expected_sha256


def restore_live_database(
    *,
    backup_path: Path,
    database_url: str,
    evidence_path: Path,
    expected_sha256: str,
    gate: str,
    timeout_seconds: int = 300,
    on_preserved: Callable[[], None] | None = None,
) -> tuple[str, bool]:
    """Stage before touching the stopped database; replace public in ONE transaction.

    Never use a partial --clean restore: it would leave newly introduced objects
    behind. Keep database identity, database ACLs and role-level settings intact.
    """
    if evidence_path.exists() or evidence_path.is_symlink():
        raise ReleaseError("rollback_evidence_exists", gate=gate)
    require_catalog(database_url, gate=gate, timeout=timeout_seconds, stopped=True)
    with isolated_postgres(gate=gate, timeout=timeout_seconds) as (_, url):
        restore_candidate_copy(
            backup_path, url, expected_sha256=expected_sha256, gate=gate, timeout=timeout_seconds
        )
    with tempfile.TemporaryFile() as sql, backup_path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected_sha256:
            raise ReleaseError("rollback_database_digest_mismatch", gate=gate)
        source.seek(0)
        # Unlike the comparison-only stream, retain a random psql restriction key.
        run("pg_restore", "--file=-", timeout=timeout_seconds, gate=gate, source=source, output=sql)
        sql.seek(0)
        _archive(database_url, evidence_path, gate=gate, timeout=timeout_seconds)
        # This attempt has durably published the archive, even if replay or
        # verification below fails. A file's presence alone cannot prove this.
        if on_preserved is not None:
            on_preserved()
        run(
            "psql",
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "--single-transaction",
            "-c",
            _GUARD
            + _STOPPED
            + """
            DROP SCHEMA public CASCADE;
            CREATE SCHEMA public AUTHORIZATION pg_database_owner;
            GRANT USAGE ON SCHEMA public TO PUBLIC;
            COMMENT ON SCHEMA public IS 'standard public schema';
            """,
            "-f",
            "-",
            "-c",
            _GUARD,
            url=database_url,
            timeout=timeout_seconds,
            gate=gate,
            source=sql,
        )
    # Re-dump committed contents independently. Schema DDL can be reordered
    # by pg_restore, so compare table contents and sequence values here.
    with tempfile.NamedTemporaryFile() as restored:
        run(
            "pg_dump",
            "--format=custom",
            url=database_url,
            output=restored,
            timeout=timeout_seconds,
            gate=gate,
        )
        if _snapshot(Path(restored.name), gate=gate, timeout=timeout_seconds, data_only=True) != (
            _snapshot(backup_path, gate=gate, timeout=timeout_seconds, data_only=True)
        ):
            raise ReleaseError("rollback_database_digest_mismatch", gate=gate)
    return expected_sha256, True


def _receipt_path(backup_path: Path) -> Path:
    return backup_path.with_name(f"{backup_path.name}.receipt.json")


def _remove_managed_backup_tree(directory: Path) -> None:
    for path in sorted(directory.rglob("*"), reverse=True):
        if path.is_symlink():
            raise ReleaseError("unsafe_backup_root", gate="retention_applied")
        if path.is_file():
            os.chmod(path, 0o600)
    shutil.rmtree(directory)
