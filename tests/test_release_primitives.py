from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
from release_support import FakeClock, build_installation, build_spec, connect, restored_archive

from blockwart.release.backup import (
    create_online_backup,
    prune_managed_backups,
    verify_backup,
)
from blockwart.release.canonical import require_secret_free
from blockwart.release.errors import ReleaseError
from blockwart.release.runtime import CommandResult, ContainerEngine, SubprocessCommandRunner
from blockwart.release.source import verify_source
from blockwart.release.workflow import OUTCOME_PLANNED, ReleaseWorkflow


def test_secret_shaped_output_is_rejected_without_echoing_the_value() -> None:
    with pytest.raises(ReleaseError) as failure:
        require_secret_free({"password": "omitted"}, code="unsafe_report_content")

    assert failure.value.code == "unsafe_report_content"
    assert str(failure.value) == "unsafe_report_content"


def _git(repository: Path, *argv: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repository), *argv],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


@pytest.mark.parametrize("caller_suppresses_locks", [True, False])
def test_real_git_plan_leaves_index_untouched_and_rejects_dirty_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caller_suppresses_locks: bool
) -> None:
    layout = build_installation(tmp_path, "postgresql://db.example.invalid/catalog")
    repo = layout["repository"]
    _git(repo, "init", "--quiet")
    _git(repo, "add", "Dockerfile")
    _git(
        repo, "-c", "user.name=Release Test", "-c", "user.email=release@example.invalid",
        "commit", "--quiet", "--no-gpg-sign", "-m", "source",
    )
    commit = _git(repo, "rev-parse", "HEAD")
    workflow = ReleaseWorkflow(
        build_spec(layout, source={"commit": commit}),
        runner=SubprocessCommandRunner(),
        clock=FakeClock(),
    )
    if caller_suppresses_locks:
        monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    else:
        monkeypatch.delenv("GIT_OPTIONAL_LOCKS", raising=False)
    tracked = repo / "Dockerfile"
    old = tracked.stat()
    os.utime(tracked, ns=(old.st_atime_ns, old.st_mtime_ns - 5_000_000_000))
    index = repo / ".git/index"
    before = index.read_bytes(), index.stat().st_mtime_ns
    assert workflow.plan().outcome == OUTCOME_PLANNED
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before

    extra = repo / "extra"
    extra.touch()
    assert workflow.plan().report["error"] == "source_tree_dirty"
    extra.unlink()
    tracked.write_text("changed\n", encoding="utf-8")
    assert workflow.plan().report["error"] == "source_tree_dirty"
    _git(repo, "add", "Dockerfile")
    assert workflow.plan().report["error"] == "source_tree_dirty"


def test_real_git_source_requires_exact_reachable_clean_commit(tmp_path: Path) -> None:
    repository = tmp_path / "source"
    repository.mkdir(mode=0o750)
    _git(repository, "init", "--quiet")
    _git(repository, "config", "commit.gpgsign", "false")
    _git(repository, "config", "user.name", "Release Test")
    _git(repository, "config", "user.email", "release@example.invalid")
    tracked = repository / "tracked.txt"
    tracked.write_text("committed\n", encoding="utf-8")
    _git(repository, "add", "tracked.txt")
    _git(repository, "commit", "--quiet", "-m", "test source")
    commit = _git(repository, "rev-parse", "HEAD")
    runner = SubprocessCommandRunner()

    evidence = verify_source(
        runner=runner,
        repository_root=repository,
        commit=commit,
        timeout_seconds=10,
    )

    assert evidence.commit == commit
    assert evidence.clean is True

    with pytest.raises(ReleaseError) as short_failure:
        verify_source(
            runner=runner,
            repository_root=repository,
            commit=commit[:12],
            timeout_seconds=10,
        )
    assert short_failure.value.code == "source_commit_not_exact_sha"

    tracked.write_text("dirty\n", encoding="utf-8")
    with pytest.raises(ReleaseError) as dirty_failure:
        verify_source(
            runner=runner,
            repository_root=repository,
            commit=commit,
            timeout_seconds=10,
        )
    assert dirty_failure.value.code == "source_tree_dirty"


def test_real_git_rejects_an_unreachable_commit_object(tmp_path: Path) -> None:
    repository = tmp_path / "source"
    repository.mkdir(mode=0o750)
    _git(repository, "init", "--quiet")
    _git(repository, "config", "commit.gpgsign", "false")
    _git(repository, "config", "user.name", "Release Test")
    _git(repository, "config", "user.email", "release@example.invalid")
    tracked = repository / "tracked.txt"
    tracked.write_text("committed\n", encoding="utf-8")
    _git(repository, "add", "tracked.txt")
    _git(repository, "commit", "--quiet", "-m", "reachable")
    tree = _git(repository, "rev-parse", "HEAD^{tree}")
    unreachable = _git(repository, "commit-tree", tree, "-m", "unreachable")

    with pytest.raises(ReleaseError) as failure:
        verify_source(
            runner=SubprocessCommandRunner(),
            repository_root=repository,
            commit=unreachable,
            timeout_seconds=10,
        )
    assert failure.value.code == "source_commit_unreachable"


def test_postgres_online_backup_excludes_uncommitted_writes_and_verifies_receipt(
    tmp_path: Path,
    pg_url_factory,
) -> None:
    url = pg_url_factory()
    backup = tmp_path / "backups" / "pre-release.dump"
    backup.parent.mkdir(mode=0o750)
    with connect(url) as writer:
        writer.exec_driver_sql("CREATE TABLE records (id serial PRIMARY KEY, value TEXT NOT NULL)")
        writer.exec_driver_sql("INSERT INTO records(value) VALUES ('committed')")
    with connect(url) as writer:
        writer.exec_driver_sql("INSERT INTO records(value) VALUES ('uncommitted')")
        receipt = create_online_backup(
            database_url=url,
            backup_path=backup,
            release_id="release-test",
            source_commit="a" * 40,
            created_at="2026-08-22T12:00:00Z",
        )
        writer.rollback()

    verify_backup(backup, receipt, gate="test")
    with restored_archive(backup) as restored:
        assert restored.exec_driver_sql("SELECT value FROM records ORDER BY id").all() == [
            ("committed",)
        ]

    receipt_path = backup.with_name(f"{backup.name}.receipt.json")
    receipt_path.chmod(0o600)
    receipt_path.write_text("{}\n", encoding="utf-8")
    receipt_path.chmod(0o400)
    with pytest.raises(ReleaseError) as tampered:
        verify_backup(backup, receipt, gate="test")
    assert tampered.value.code == "invalid_backup_receipt"


def test_backup_retention_removes_only_old_managed_attempts(tmp_path: Path, pg_url_factory) -> None:
    url = pg_url_factory()
    with connect(url) as db:
        db.exec_driver_sql("CREATE TABLE records (id INTEGER PRIMARY KEY)")
    root = tmp_path / "backups"
    root.mkdir(mode=0o750)
    attempts: list[Path] = []
    for index in range(3):
        directory = root / f"release-{index}-20260822T12000{index}000000Z"
        directory.mkdir(mode=0o750)
        create_online_backup(
            database_url=url,
            backup_path=directory / "pre-release.dump",
            release_id=f"release-{index}",
            source_commit="a" * 40,
            created_at=f"2026-08-22T12:00:0{index}Z",
        )
        os.utime(directory, ns=(index + 1, index + 1))
        attempts.append(directory)
    unrelated = root / "operator-owned"
    unrelated.mkdir(mode=0o750)

    removed = prune_managed_backups(
        root,
        retention=2,
        protected=(attempts[-1],),
    )

    assert removed == (attempts[0].name,)
    assert not attempts[0].exists()
    assert attempts[1].is_dir()
    assert attempts[2].is_dir()
    assert unrelated.is_dir()


@pytest.mark.parametrize(
    ("runtime", "rc", "message", "absent"),
    [
        ("docker", 1, "Error: No such container: demo", True),
        ("docker", 1, "Error response from daemon: No such container: demo", True),
        ("docker", 1, "Error: No such container: other", False),
        ("docker", 1, "daemon unavailable", False),
        ("docker", 0, "", False),
        ("podman", 1, "", True),
        ("podman", 125, "storage error", False),
    ],
)
def test_container_inspection_requires_positive_evidence(runtime, rc, message, absent) -> None:
    runner = Mock()
    runner.run.return_value = CommandResult((), rc, "", message)
    engine = ContainerEngine(runtime, runner)
    if absent:
        assert engine.container_id("demo", gate="preflight") is None
    else:
        with pytest.raises(ReleaseError, match="container_inspect_failed"):
            engine.container_id("demo", gate="preflight")
    if runtime == "podman":
        assert runner.run.call_args.args[0] == ("podman", "container", "exists", "demo")


@pytest.mark.parametrize("runtime", ["docker", "podman"])
def test_managed_tag_inspection_needs_positive_absence(runtime: str) -> None:
    runner = Mock()
    engine = ContainerEngine(runtime, runner)
    runner.run.return_value = CommandResult((), 125, "", "storage unavailable")
    with pytest.raises(ReleaseError, match="image_inspect_failed"):
        engine.image_id("demo:tag", gate="retention_applied")
    runner.run.return_value = CommandResult((), 1, "", "Error: No such image: demo:tag")
    assert engine.image_id("demo:tag", gate="retention_applied") is None
    if runtime == "podman":
        assert runner.run.call_args.args[0] == ("podman", "image", "exists", "demo:tag")
