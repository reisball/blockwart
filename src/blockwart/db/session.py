import hashlib
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, unquote, urlsplit

from sqlalchemy import create_engine, event, make_url
from sqlalchemy.engine import URL, Connection, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, SessionTransaction

from blockwart.config import get_settings


class DatabaseTransactionError(RuntimeError):
    """Stable public error for failed database transactions."""


def build_engine(
    database_url: str | None = None,
    *,
    sqlite_busy_timeout_ms: int | None = None,
    sqlite_wal_enabled: bool | None = None,
    sqlite_configure_journal_mode: bool = True,
) -> Engine:
    settings = get_settings()
    url = database_url or settings.database_url
    parsed_url = make_url(url)
    is_sqlite = parsed_url.get_backend_name() == "sqlite"
    busy_timeout_ms = (
        sqlite_busy_timeout_ms
        if sqlite_busy_timeout_ms is not None
        else settings.sqlite_busy_timeout_ms
    )
    wal_enabled = (
        sqlite_wal_enabled if sqlite_wal_enabled is not None else settings.sqlite_wal_enabled
    )
    connect_args = (
        {
            "check_same_thread": False,
            "timeout": busy_timeout_ms / 1000,
        }
        if is_sqlite
        else {}
    )
    configured_engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,
    )
    if is_sqlite:
        _configure_sqlite_connections(
            configured_engine,
            busy_timeout_ms=busy_timeout_ms,
            journal_mode=(
                ("wal" if wal_enabled else "delete")
                if sqlite_configure_journal_mode
                else None
            ),
        )
    return configured_engine


def build_read_only_engine(database_url: str | None = None) -> Engine:
    """Open an inspection engine without changing a persistent SQLite source."""
    settings = get_settings()
    url = database_url or settings.database_url
    parsed_url = make_url(url)
    snapshot_directory: TemporaryDirectory[str] | None = None
    source_path = sqlite_database_path(parsed_url)
    if source_path is not None:
        snapshot_directory = TemporaryDirectory(prefix="blockwart-read-only-")
        snapshot_path = Path(snapshot_directory.name) / "snapshot.sqlite3"
        try:
            _copy_stable_sqlite_snapshot(source_path, snapshot_path)
        except Exception:
            snapshot_directory.cleanup()
            raise
        read_only_url = parsed_url.set(
            database=snapshot_path.absolute().as_uri(),
            query={
                **{
                    key: value
                    for key, value in dict(parsed_url.query).items()
                    if key not in {"immutable", "mode", "uri"}
                },
                "mode": "ro",
                "uri": "true",
            },
        )
        url = read_only_url.render_as_string(hide_password=False)
    try:
        read_only_engine = build_engine(
            url,
            sqlite_configure_journal_mode=False,
        )
    except Exception:
        if snapshot_directory is not None:
            snapshot_directory.cleanup()
        raise
    if snapshot_directory is not None:
        event.listen(
            read_only_engine,
            "engine_disposed",
            lambda _engine: snapshot_directory.cleanup(),
            once=True,
        )
    return read_only_engine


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


def _configure_sqlite_connections(
    configured_engine: Engine,
    *,
    busy_timeout_ms: int,
    journal_mode: str | None,
) -> None:
    url = configured_engine.url

    @event.listens_for(configured_engine, "connect")
    def set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            if journal_mode is not None and sqlite_database_path(url) is not None:
                effective_mode = cursor.execute(
                    f"PRAGMA journal_mode={journal_mode.upper()}"
                ).fetchone()[0]
                if str(effective_mode).lower() != journal_mode:
                    raise RuntimeError("SQLite journal mode could not be configured")
        finally:
            cursor.close()


def ensure_sqlite_write_transaction(connection: Connection) -> None:
    """Reserve SQLite's writer before reading state used to authorize a write."""
    # SQLAlchemy may already have autobegun on a SELECT without sqlite3
    # actually starting a transaction. Conversely, never restart an active
    # driver transaction (e.g. after a flush).
    if (
        connection.dialect.name == "sqlite"
        and not connection.connection.driver_connection.in_transaction
    ):
        connection.exec_driver_sql("BEGIN IMMEDIATE")


@contextmanager
def _write_scope(session: Session) -> Iterator[None]:
    if session.get_bind().dialect.name != "sqlite":
        yield
        return

    ensure_sqlite_write_transaction(session.connection())

    # Multi-phase commands deliberately commit before external I/O. Reserve
    # again only on the next database access, not during the gap.
    @event.listens_for(session, "after_begin")
    def reserve_next_phase(
        _session: Session, _transaction: SessionTransaction, connection: Connection
    ) -> None:
        ensure_sqlite_write_transaction(connection)

    try:
        yield
    finally:
        event.remove(session, "after_begin", reserve_next_phase)


@contextmanager
def transaction(session: Session) -> Iterator[None]:
    """Commit one application use case or roll back all of its changes."""

    try:
        with _write_scope(session):
            yield
            session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseTransactionError("Database transaction failed") from exc
    except Exception:
        session.rollback()
        raise


@contextmanager
def read_only_transaction(session: Session) -> Iterator[None]:
    """Run one truly read-only use case and end its transaction without writing.

    The block is never committed, so it can neither flush pending state nor
    leave an open transaction behind on SQLite or PostgreSQL. A block that did
    stage any object mutation fails closed instead of silently discarding it,
    because staging one at all would mean a read-only path grew a write.
    """

    try:
        yield
        if _has_pending_mutations(session):
            raise DatabaseTransactionError("read-only use case staged a mutation")
    except SQLAlchemyError as exc:
        raise DatabaseTransactionError("Database transaction failed") from exc
    finally:
        session.rollback()


def _has_pending_mutations(session: Session) -> bool:
    if session.new or session.deleted:
        return True
    return any(
        session.is_modified(instance, include_collections=False)
        for instance in session.dirty
    )
