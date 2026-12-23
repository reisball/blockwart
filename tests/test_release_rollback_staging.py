from __future__ import annotations

import os
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import BinaryIO

import pytest

from blockwart.release.backup import create_online_backup, restore_live_database, verify_backup
from blockwart.release.canonical import file_digest
from blockwart.release.errors import ReleaseError

GATE = "rollback_database_restored"
SIDECARS = ("-wal", "-shm", "-journal")


def _database(path: Path, value: str) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE records (value TEXT)")
        db.execute("INSERT INTO records VALUES (?)", (value,))
        db.commit()


def _restore(backup: Path, live: Path, evidence: Path) -> tuple[str, bool]:
    return restore_live_database(
        backup_path=backup, database_path=live, evidence_path=evidence, gate=GATE
    )


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("copy", "rollback_database_restore_failed"),
        ("integrity", "sqlite_integrity_failed"),
        ("different_sqlite", "rollback_database_digest_mismatch"),
        ("evidence", "rollback_database_restore_failed"),
        ("sidecar", "rollback_database_restore_failed"),
        ("replace", "rollback_database_restore_failed"),
    ],
)
def test_failed_restore_preserves_database_and_sidecars_for_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str, code: str
) -> None:
    live = tmp_path / "data" / "live.sqlite3"
    live.parent.mkdir()
    backup = tmp_path / "backups" / "pre-release.sqlite3"
    backup.parent.mkdir()
    evidence = backup.parent / "failed.sqlite3"
    _database(live, "previous")
    receipt = create_online_backup(
        database_path=live,
        backup_path=backup,
        release_id="release-test",
        source_commit="a" * 40,
        created_at="2026-08-22T12:00:00Z",
    )
    with closing(sqlite3.connect(live)) as db:
        db.execute("UPDATE records SET value = 'failed'")
        db.commit()
    live.chmod(0o640)
    for suffix in SIDECARS:
        (live.parent / (live.name + suffix)).write_bytes(suffix.encode())
    original = {
        path: (path.read_bytes(), path.stat().st_mode) for path in live.parent.iterdir()
    }
    copyfile = shutil.copyfile
    replace = os.replace

    def broken_copy(source: Path, target: Path) -> Path:
        if source != backup:
            return copyfile(source, target)
        if fault == "different_sqlite":
            _database(target, "unexpected")
        else:
            target.write_bytes(b"partial database")
            if fault == "copy":
                raise OSError("copy failed")
        return target

    def broken_evidence(source: BinaryIO, target: BinaryIO) -> None:
        target.write(source.read(1))
        raise OSError("evidence write failed")

    def broken_replace(source: Path, target: Path) -> None:
        if fault == "sidecar" and source.name == "live.sqlite3-shm":
            raise OSError("sidecar move failed")
        if fault == "replace" and target == live:
            raise OSError("replace failed")
        replace(source, target)

    with monkeypatch.context() as patch:
        if fault in {"sidecar", "replace"}:
            patch.setattr(os, "replace", broken_replace)
        elif fault == "evidence":
            patch.setattr(shutil, "copyfileobj", broken_evidence)
        else:
            patch.setattr(shutil, "copyfile", broken_copy)
        with pytest.raises(ReleaseError) as failure:
            _restore(backup, live, evidence)
    assert failure.value.code == code
    assert failure.value.gate == GATE
    assert set(live.parent.iterdir()) == set(original)
    for path, (content, mode) in original.items():
        assert path.read_bytes() == content
        assert path.stat().st_mode == mode
    verify_backup(backup, receipt, gate=GATE)

    def check_evidence(base: Path) -> None:
        for path, (content, _) in original.items():
            saved = base.parent / (base.name + path.name.removeprefix(live.name))
            assert saved.read_bytes() == content
            assert stat.S_IMODE(saved.stat().st_mode) == 0o400

    if fault in {"sidecar", "replace"}:
        check_evidence(evidence)
        evidence = backup.parent / "retry.sqlite3"
    assert _restore(backup, live, evidence) == (receipt.backup_sha256, True)
    assert set(live.parent.iterdir()) == {live}
    assert file_digest(live) == receipt.backup_sha256
    assert stat.S_IMODE(live.stat().st_mode) == 0o600
    check_evidence(evidence)


@pytest.mark.parametrize("conflict", ["evidence", "dangling_evidence", "unsafe_sidecar"])
def test_rollback_preflights_all_sidecars_before_mutating_files(
    tmp_path: Path, conflict: str
) -> None:
    live = tmp_path / "live.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    evidence = tmp_path / "failed.sqlite3"
    _database(live, "failed")
    _database(backup, "previous")
    (tmp_path / "live.sqlite3-wal").write_bytes(b"wal")
    journal = tmp_path / "live.sqlite3-journal"
    saved = tmp_path / "failed.sqlite3-journal"
    if conflict == "unsafe_sidecar":
        journal.symlink_to(tmp_path / "absent")
    else:
        journal.write_bytes(b"journal")
        if conflict == "evidence":
            saved.write_bytes(b"prior evidence")
        else:
            saved.symlink_to(tmp_path / "absent")

    before = {p: p.lstat() for p in tmp_path.iterdir()}
    with pytest.raises(ReleaseError) as failure:
        _restore(backup, live, evidence)
    assert failure.value.code == (
        "unsafe_live_database" if conflict == "unsafe_sidecar" else "rollback_evidence_exists"
    )
    assert {p: p.lstat() for p in tmp_path.iterdir()} == before
