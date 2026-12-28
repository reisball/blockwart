"""Real PostgreSQL staging, evidence and transactional rollback failures."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from release_support import connect, insert_object, restored_archive

from blockwart.release import backup
from blockwart.release.canonical import file_digest
from blockwart.release.errors import ReleaseError

GATE = "rollback_database_restored"


def _snapshot(url: str, archive: Path) -> backup.BackupReceipt:
    return backup.create_online_backup(
        database_url=url,
        backup_path=archive,
        release_id="release-test",
        source_commit="a" * 40,
        created_at="2026-08-22T12:00:00Z",
    )


def _restore(archive: Path, url: str, evidence: Path, digest: str) -> tuple[str, bool]:
    return backup.restore_live_database(
        backup_path=archive,
        database_url=url,
        evidence_path=evidence,
        expected_sha256=digest,
        gate=GATE,
    )


def _contents(db):
    return (
        db.exec_driver_sql("SELECT * FROM catalog_objects ORDER BY id").all(),
        db.exec_driver_sql("SELECT to_regclass('public.added_after_backup')").scalar_one(),
        db.exec_driver_sql("SELECT * FROM graph_types ORDER BY type_key, version").all(),
    )


@pytest.mark.parametrize(
    ("fault", "code"),
    [
        ("copy", "rollback_database_restored_failed"),
        ("integrity", "rollback_database_restored_failed"),
        ("different_archive", "backup_digest_mismatch"),
        ("evidence", "rollback_database_restored_failed"),
        ("schema", "rollback_database_restored_failed"),
        ("replace", "rollback_database_restored_failed"),
    ],
)
def test_failed_restore_preserves_database_and_objects_for_retry(
    tmp_path: Path, alembic_database, monkeypatch: pytest.MonkeyPatch, fault: str, code: str
) -> None:
    url = alembic_database.database_url
    archive = tmp_path / "pre-release.dump"
    evidence = tmp_path / "failed.dump"
    insert_object(url, "previous")
    with connect(url) as db:
        previous = _contents(db)
    receipt = _snapshot(url, archive)
    insert_object(url, "failed")
    with connect(url) as db:
        db.exec_driver_sql("CREATE TABLE added_after_backup (value text)")
        db.exec_driver_sql("INSERT INTO added_after_backup VALUES ('failed evidence')")
        original = _contents(db)
    run = backup.run

    def broken_run(*args, **kwargs):
        if fault == "copy" and args[0] == "pg_restore":
            raise ReleaseError(code, gate=GATE)
        if fault == "integrity" and args[0] == "pg_restore":
            # A truncated but correctly identified archive cannot be restored.
            kwargs["source"].seek(-10, 2)
        if fault == "evidence" and args[0] == "pg_dump":
            kwargs["output"].write(b"partial")
            raise ReleaseError(code, gate=GATE)
        if args[0] == "psql" and "--single-transaction" in args:
            if fault == "schema":
                args = tuple(
                    arg.replace("CREATE SCHEMA public", "SELECT 1/0; CREATE SCHEMA public")
                    for arg in args
                )
            if fault == "replace":
                args = (*args, "-c", "SELECT 1/0")
        return run(*args, **kwargs)

    selected = archive
    if fault == "different_archive":
        selected = tmp_path / "other.dump"
        _snapshot(url, selected)
    with monkeypatch.context() as patch:
        patch.setattr(backup, "run", broken_run)
        with pytest.raises(ReleaseError) as failure:
            _restore(selected, url, evidence, receipt.backup_sha256)
    assert failure.value.code == code
    assert failure.value.gate == GATE
    with connect(url) as db:
        assert _contents(db) == original
        assert db.exec_driver_sql("SELECT value FROM added_after_backup").scalar_one() == (
            "failed evidence"
        )
    backup.verify_backup(archive, receipt, gate=GATE)
    assert file_digest(archive) == receipt.backup_sha256

    def check_evidence(path: Path) -> None:
        assert stat.S_IMODE(path.stat().st_mode) == 0o400
        with restored_archive(path) as db:
            assert _contents(db) == original
            assert db.exec_driver_sql("SELECT value FROM added_after_backup").scalar_one() == (
                "failed evidence"
            )

    if fault in {"schema", "replace"}:
        check_evidence(evidence)
        evidence = tmp_path / "retry.dump"
    else:
        assert not evidence.exists()
    assert _restore(archive, url, evidence, receipt.backup_sha256) == (receipt.backup_sha256, True)
    with connect(url) as db:
        assert _contents(db) == previous
    check_evidence(evidence)


@pytest.mark.parametrize("conflict", ["evidence", "dangling_evidence", "another_writer"])
def test_rollback_preflights_evidence_and_exclusive_access(
    tmp_path: Path, alembic_database, conflict: str
) -> None:
    url = alembic_database.database_url
    archive = tmp_path / "backup.dump"
    evidence = tmp_path / "failed.dump"
    receipt = _snapshot(url, archive)
    insert_object(url, "failed")
    if conflict == "evidence":
        evidence.write_bytes(b"prior evidence")
    elif conflict == "dangling_evidence":
        evidence.symlink_to(tmp_path / "absent")
    before = {p: p.lstat() for p in tmp_path.iterdir()}
    with connect(url) as db:
        original = _contents(db)
        with pytest.raises(ReleaseError) as failure:
            _restore(archive, url, evidence, receipt.backup_sha256)
        assert _contents(db) == original
    assert failure.value.code == (
        "rollback_database_restored_failed"
        if conflict == "another_writer"
        else "rollback_evidence_exists"
    )
    assert {p: p.lstat() for p in tmp_path.iterdir()} == before
