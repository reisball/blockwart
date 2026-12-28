"""Source safety for SQLite files read by the offline graph importer."""

import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from blockwart.db import sqlite_import


def _seed(path: Path) -> None:
    with closing(sqlite3.connect(path)) as writer:
        writer.execute("CREATE TABLE example (value INTEGER)")
        writer.execute("INSERT INTO example VALUES (1)")
        writer.commit()


def _files(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.iterdir()}


def _check_snapshot(url: str, directory: Path, expected: int = 1) -> None:
    before = _files(directory)
    engine = sqlite_import.open_snapshot(url)
    try:
        with engine.connect() as reader:
            assert reader.scalar(text("SELECT value FROM example")) == expected
            with pytest.raises(OperationalError, match="readonly"):
                reader.exec_driver_sql("UPDATE example SET value = 99")
    finally:
        engine.dispose()
    assert _files(directory) == before


def test_missing_source_is_not_created(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="SQLite source changed"):
        sqlite_import.open_snapshot(f"sqlite:///{tmp_path / 'missing.sqlite3'}")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["delete", "wal"])
def test_closed_source_preserves_journal_mode_and_has_no_new_sidecars(
    tmp_path: Path, mode: str
) -> None:
    path = tmp_path / "source.sqlite3"
    _seed(path)
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute(f"PRAGMA journal_mode={mode}").fetchone() == (mode,)
    assert list(tmp_path.iterdir()) == [path]
    _check_snapshot(f"sqlite:///{path}", tmp_path)
    with closing(sqlite3.connect(path)) as reader:
        assert reader.execute("PRAGMA journal_mode").fetchone() == (mode,)


@pytest.mark.parametrize("symlink", [False, True])
def test_live_wal_reads_latest_commit_without_touching_sidecars(
    tmp_path: Path, symlink: bool
) -> None:
    path = tmp_path / "source.sqlite3"
    _seed(path)
    source = path
    if symlink:
        source = tmp_path / "alias.sqlite3"
        source.symlink_to(path)
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE example SET value = 42")
        writer.commit()
        for suffix in ("-wal", "-shm"):
            assert (tmp_path / (path.name + suffix)).stat().st_size > 0
        _check_snapshot(f"sqlite:///{source}", tmp_path, expected=42)


def test_active_rollback_journal_is_rejected_without_recovery(tmp_path: Path) -> None:
    path = tmp_path / "source.sqlite3"
    journal = tmp_path / "source.sqlite3-journal"
    _seed(path)
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        writer.execute("CREATE TABLE journal_probe (payload BLOB)")
        writer.commit()
        # Force dirty pages to spill so SQLite writes a nonzero journal header.
        writer.execute("PRAGMA cache_size=1")
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE example SET value = 42")
        writer.executemany("INSERT INTO journal_probe VALUES (?)", [(b"x" * 4096,)] * 128)
        assert journal.stat().st_size > 512
        assert any(journal.read_bytes()[:8])
        before = _files(tmp_path)
        with pytest.raises(RuntimeError, match="rollback-journal source requires recovery"):
            sqlite_import.open_snapshot(f"sqlite:///{path}")
        assert _files(tmp_path) == before
        writer.rollback()
        assert writer.execute("SELECT value FROM example").fetchone() == (1,)


@pytest.mark.parametrize("body", [b"", bytes(4096)], ids=["empty", "zeroed"])
def test_non_hot_journal_is_preserved(tmp_path: Path, body: bytes) -> None:
    path = tmp_path / "source.sqlite3"
    _seed(path)
    (tmp_path / "source.sqlite3-journal").write_bytes(body)
    _check_snapshot(f"sqlite:///{path}", tmp_path)


def test_persist_commit_journal_is_preserved(tmp_path: Path) -> None:
    path = tmp_path / "source.sqlite3"
    _seed(path)
    with closing(sqlite3.connect(path)) as writer:
        assert writer.execute("PRAGMA journal_mode=PERSIST").fetchone() == ("persist",)
        writer.execute("UPDATE example SET value = 42")
        writer.commit()
    journal = tmp_path / "source.sqlite3-journal"
    assert journal.stat().st_size > 512
    assert journal.read_bytes()[:8] == bytes(8)
    _check_snapshot(f"sqlite:///{path}", tmp_path, expected=42)


def test_unstable_rollback_journal_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "source.sqlite3"
    _seed(path)
    before = path.read_bytes()
    journal = tmp_path / "source.sqlite3-journal"
    journal.write_bytes(bytes(1024))
    copyfile = sqlite_import.shutil.copyfile

    def copy_and_mutate(source, destination):
        result = copyfile(source, destination)
        if Path(source) == journal:
            with journal.open("ab") as stream:
                stream.write(b"x")
        return result

    monkeypatch.setattr(sqlite_import.shutil, "copyfile", copy_and_mutate)
    with pytest.raises(RuntimeError, match="SQLite source changed"):
        sqlite_import.open_snapshot(f"sqlite:///{path}")
    assert path.read_bytes() == before


def test_read_only_source_directory(tmp_path: Path) -> None:
    directory = tmp_path / "read-only"
    directory.mkdir()
    path = directory / "source.sqlite3"
    _seed(path)
    path.chmod(0o444)
    directory.chmod(0o555)
    try:
        _check_snapshot(f"sqlite:///{path}", directory)
    finally:
        directory.chmod(0o700)
        path.chmod(0o600)


@pytest.mark.parametrize("mode", ["ro", "rw"])
@pytest.mark.parametrize("authority", ["", "//localhost"])
def test_escaped_source_uri(tmp_path: Path, mode: str, authority: str) -> None:
    path = tmp_path / "source ?#%20.sqlite3"
    _seed(path)
    url = f"sqlite:///file:{authority}{quote(str(path))}?mode={mode}&uri=true"
    _check_snapshot(url, tmp_path)


def test_snapshot_uri_escapes_literal_percent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "temporary%20directory"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    source = tmp_path / "source"
    source.mkdir()
    path = source / "source.sqlite3"
    _seed(path)
    _check_snapshot(f"sqlite:///{path}", source)
    assert not list(directory.iterdir())
