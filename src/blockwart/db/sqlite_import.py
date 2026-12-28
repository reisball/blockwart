"""Read-only, stable SQLite snapshots for the offline migration coordinator only."""

import hashlib
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urlsplit

from sqlalchemy import create_engine, event, make_url
from sqlalchemy.engine import URL, Engine


def open_snapshot(url: str) -> Engine:
    parsed_url = make_url(url)
    source_path = sqlite_database_path(parsed_url)
    if source_path is None:
        raise ValueError("A local SQLite file is required")
    snapshot_directory = TemporaryDirectory(prefix="blockwart-read-only-")
    try:
        snapshot_path = Path(snapshot_directory.name) / "snapshot.sqlite3"
        _copy_stable_sqlite_snapshot(source_path, snapshot_path)
        read_only_url = parsed_url.set(
            database=snapshot_path.absolute().as_uri(),
            query={"mode": "ro", "uri": "true"},
        )
        engine = create_engine(read_only_url)
    except Exception:
        snapshot_directory.cleanup()
        raise
    event.listen(engine, "engine_disposed", lambda _: snapshot_directory.cleanup(), once=True)
    return engine


def sqlite_database_path(url: URL) -> Path | None:
    """Resolve the SQLite file used by the driver, or None for non-file databases."""
    if url.get_backend_name() != "sqlite":
        return None

    # SQLAlchemy makes ordinary filenames absolute, but passes SQLite URIs
    # through only when URI handling was explicitly enabled in the URL.
    dialect = url.get_dialect()()
    args, options = dialect.create_connect_args(url)
    filename = args[0]
    if not filename or filename == ":memory:":
        return None
    if not options.get("uri") or not filename.startswith("file:"):
        return Path(filename)

    parsed_uri = urlsplit(filename)
    if parsed_uri.netloc and parsed_uri.netloc.lower() != "localhost":
        raise ValueError("SQLite file URI authority must be empty or localhost")
    path = unquote(parsed_uri.path, errors="strict")
    if path == ":memory:" or parse_qs(parsed_uri.query).get("mode") == ["memory"]:
        return None
    return Path(path)


def _copy_stable_sqlite_snapshot(source_path: Path, snapshot_path: Path) -> None:
    # SQLite places sidecars next to the resolved database, not its symlink.
    source_path = source_path.resolve()
    source_wal_path = source_path.with_name(f"{source_path.name}-wal")
    source_journal_path = source_path.with_name(f"{source_path.name}-journal")
    snapshot_wal_path = snapshot_path.with_name(f"{snapshot_path.name}-wal")
    snapshot_journal_path = snapshot_path.with_name(f"{snapshot_path.name}-journal")

    for _attempt in range(3):
        try:
            before = _sqlite_snapshot_state(
                source_path,
                source_wal_path,
                source_journal_path,
            )
            shutil.copyfile(source_path, snapshot_path)
            _copy_optional_sqlite_sidecar(source_wal_path, snapshot_wal_path)
            _copy_optional_sqlite_sidecar(source_journal_path, snapshot_journal_path)
            source_hashes = _sqlite_snapshot_hashes(
                source_path,
                source_wal_path,
                source_journal_path,
            )
            snapshot_hashes = _sqlite_snapshot_hashes(
                snapshot_path,
                snapshot_wal_path,
                snapshot_journal_path,
            )
            after = _sqlite_snapshot_state(
                source_path,
                source_wal_path,
                source_journal_path,
            )
        except FileNotFoundError:
            continue
        if before == after and source_hashes == snapshot_hashes:
            if _rollback_journal_requires_recovery(snapshot_journal_path):
                raise RuntimeError(
                    "SQLite rollback-journal source requires recovery before inspection"
                )
            return

    raise RuntimeError("SQLite source changed while creating read-only snapshot")


def _copy_optional_sqlite_sidecar(source_path: Path, snapshot_path: Path) -> None:
    if source_path.exists():
        shutil.copyfile(source_path, snapshot_path)
    else:
        snapshot_path.unlink(missing_ok=True)


def _rollback_journal_requires_recovery(journal_path: Path) -> bool:
    if not journal_path.exists() or journal_path.stat().st_size <= 512:
        return False
    with journal_path.open("rb") as journal_file:
        return any(journal_file.read(8))


def _sqlite_snapshot_state(
    database_path: Path,
    wal_path: Path,
    journal_path: Path,
) -> tuple[tuple, ...]:
    return tuple(
        (
            suffix,
            path.stat().st_dev,
            path.stat().st_ino,
            path.stat().st_size,
            path.stat().st_mtime_ns,
        )
        for suffix, path in (
            ("", database_path),
            ("-wal", wal_path),
            ("-journal", journal_path),
        )
        if path.exists()
    )


def _sqlite_snapshot_hashes(
    database_path: Path,
    wal_path: Path,
    journal_path: Path,
) -> tuple[bytes, ...]:
    return tuple(
        _file_sha256(path)
        for path in (database_path, wal_path, journal_path)
        if path.exists()
    )


def _file_sha256(path: Path) -> bytes:
    with path.open("rb") as file_handle:
        return hashlib.file_digest(file_handle, "sha256").digest()
