from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError, validate
from release_support import (
    COMMIT,
    NEW_IMAGE,
    OLD_IMAGE,
    SCHEMA_REVISION,
    FakeClock,
    FakeHost,
    FakeImage,
    build_installation,
    build_spec,
    connect,
    default_images,
    insert_object,
    restored_archive,
    spec_document,
)

from blockwart.cli import release as release_cli
from blockwart.config import Settings
from blockwart.db.migrations import upgrade_database
from blockwart.db.readiness import DatabaseReadinessError, check_database_readiness
from blockwart.release import backup as release_backup
from blockwart.release import target
from blockwart.release import workflow as release_workflow
from blockwart.release.canonical import (
    canonical_json_bytes,
    canonical_json_text,
    json_artifact_digest,
)
from blockwart.release.errors import ReleaseError
from blockwart.release.postgres import CANDIDATE_URL
from blockwart.release.runtime import READINESS_PROBE, CommandResult, SubprocessCommandRunner
from blockwart.release.schemas import json_schema
from blockwart.release.source import SourceEvidence
from blockwart.release.spec import parse_spec, runtime_layout_digest
from blockwart.release.state import CURRENT_POINTER, PREVIOUS_POINTER, Pointer, release_lock
from blockwart.release.workflow import (
    EXIT_FAILED,
    EXIT_OK,
    EXIT_ROLLBACK_FAILED,
    EXIT_ROLLED_BACK,
    OUTCOME_FAILED,
    OUTCOME_PLANNED,
    OUTCOME_ROLLBACK_FAILED,
    OUTCOME_ROLLED_BACK,
    OUTCOME_SUCCEEDED,
    ReleaseWorkflow,
)

PREVIOUS_RELEASE_ID = "cccccccccccc-dddddddddddd"


class Installation:
    """One simulated host plus the workflow bound to it."""

    def __init__(self, tmp_path: Path, release_db: str, **kwargs: Any) -> None:
        self.database_url = release_db
        self.layout = build_installation(tmp_path, release_db)
        self.clock = FakeClock()
        self.images = default_images(**kwargs.pop("image", {}))
        self.host = FakeHost(
            clock=self.clock,
            repository_root=self.layout["repository"],
            images=self.images,
            **kwargs.pop("host", {}),
        )
        self.spec = build_spec(self.layout, **kwargs.pop("spec", {}))
        self.workflow = ReleaseWorkflow(self.spec, runner=self.host, clock=self.clock)

    @property
    def new_image(self):
        return self.images[NEW_IMAGE]

    @property
    def old_image(self):
        return self.images[OLD_IMAGE]

    def seed_running_release(self) -> Pointer:
        """A managed installation already serving the previous release."""
        store = self.workflow.store
        store.prepare()
        artifacts = {
            "build": {"release": PREVIOUS_RELEASE_ID},
            "contract": {"release": PREVIOUS_RELEASE_ID},
            "source": {"release": PREVIOUS_RELEASE_ID},
        }
        manifest = {
            "manifest_version": 1,
            "release_id": PREVIOUS_RELEASE_ID,
            "contract_digest": "d" * 64,
            "source": {"commit": "c" * 40, "tree": "d" * 40, "clean": True},
            "image": {
                "repository": "blockwart",
                "tag": f"blockwart:{PREVIOUS_RELEASE_ID}",
                "digest": OLD_IMAGE,
                "runtime": "docker",
                "mode": "build",
                "build_revision": "c" * 40,
            },
            "schema": {
                "expected_revision": SCHEMA_REVISION,
                "packaged_revision": SCHEMA_REVISION,
            },
            "artifacts": [
                {
                    "name": name,
                    "sha256": json_artifact_digest(artifacts[name]),
                }
                for name in ("build", "contract", "source")
            ],
        }
        record = store.write_bundle(PREVIOUS_RELEASE_ID, manifest=manifest, artifacts=artifacts)
        pointer = Pointer(
            release_id=PREVIOUS_RELEASE_ID,
            generation=4,
            manifest_digest=record.manifest_digest,
            image_digest=OLD_IMAGE,
            source_commit="c" * 40,
            schema_revision=SCHEMA_REVISION,
            runtime_layout_digest=runtime_layout_digest(self.spec, build_revision="c" * 40),
            updated_at="2026-08-01T00:00:00Z",
        )
        store.write_pointer(CURRENT_POINTER, pointer)
        store.append_history(
            {
                "generation": 4,
                "release_id": PREVIOUS_RELEASE_ID,
                "image_digest": OLD_IMAGE,
                "manifest_digest": record.manifest_digest,
                "source_commit": "c" * 40,
                "outcome": OUTCOME_SUCCEEDED,
                "committed_at": "2026-08-01T00:00:00Z",
            }
        )
        self.host._start_from_argv(  # noqa: SLF001 - deterministic runtime fixture
            "blockwart",
            OLD_IMAGE,
            list(
                self.workflow._service_run_argv(  # noqa: SLF001
                    OLD_IMAGE, build_revision="c" * 40
                )
            ),
        )
        return pointer


def gate(report: dict[str, Any], name: str) -> dict[str, Any]:
    for entry in report["gates"]:
        if entry["name"] == name:
            return entry
    raise AssertionError(f"gate {name} not recorded")


def gate_names(report: dict[str, Any]) -> list[str]:
    return [entry["name"] for entry in report["gates"]]


@pytest.fixture
def release_db(alembic_database) -> str:
    url = alembic_database.database_url
    for index in range(3):
        insert_object(url, f"object-{index}")
    return url


def row_count(source: str | Path) -> int:
    with restored_archive(source) if isinstance(source, Path) else connect(source) as db:
        return db.exec_driver_sql("SELECT count(*) FROM catalog_objects").scalar_one()


def contents(url: str) -> list:
    with connect(url) as db:
        return db.exec_driver_sql("SELECT * FROM catalog_objects ORDER BY id").all()


# ----------------------------------------------------------------------
# dry run
# ----------------------------------------------------------------------
def test_plan_is_write_free_and_repeatable(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)

    first = installation.workflow.plan()
    second = installation.workflow.plan()

    assert first.outcome == OUTCOME_PLANNED
    assert first.exit_code == EXIT_OK
    assert first.report["changed"] is False
    assert first.report["report_digest"] == second.report["report_digest"]
    assert canonical_json_bytes(first.report) == canonical_json_bytes(second.report)
    assert not installation.layout["state"].exists()
    assert list(installation.layout["backups"].iterdir()) == []
    assert all(
        command[0] not in {"docker", "podman"} or command[1] != "run"
        for command in installation.host.calls
    )


def test_plan_reports_planned_gates_without_resolving_a_built_image(
    tmp_path: Path, release_db
) -> None:
    installation = Installation(tmp_path, release_db)

    report = installation.workflow.plan().report

    assert gate(report, "source_verified")["status"] == "passed"
    assert gate(report, "image_resolved")["status"] == "planned"
    assert gate(report, "cutover_readiness")["status"] == "planned"
    assert report["image"]["digest"] is None


def test_release_identity_is_host_neutral(tmp_path: Path, release_db) -> None:
    first = Installation(tmp_path / "first", release_db)
    second = Installation(tmp_path / "second", release_db)

    assert first.workflow.release_id == second.workflow.release_id
    assert first.spec.source.repository_root != second.spec.source.repository_root


def test_plan_resolves_and_binds_an_existing_image(tmp_path: Path, release_db) -> None:
    installation = Installation(
        tmp_path, release_db, spec={"image": {"mode": "existing", "digest": NEW_IMAGE}}
    )

    report = installation.workflow.plan().report

    assert gate(report, "image_resolved")["status"] == "passed"
    assert report["image"]["digest"] == NEW_IMAGE
    assert report["manifest_digest"] is None


def test_podman_build_pin_replay_and_existing_image_use_canonical_ids(
    tmp_path: Path, release_db,
) -> None:
    installation = Installation(tmp_path, release_db, spec={"image": {"runtime": "podman"}})
    installation.seed_running_release()
    workflow = installation.workflow
    outcome = workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.outcome == OUTCOME_SUCCEEDED, outcome.report["error"]
    assert outcome.report["image"]["digest"] == NEW_IMAGE
    assert workflow.store.read_manifest(workflow.release_id)["image"]["digest"] == NEW_IMAGE
    assert workflow.store.read_pointer(CURRENT_POINTER).image_digest == NEW_IMAGE
    assert installation.images[f"blockwart:rollback-{PREVIOUS_RELEASE_ID}"].digest == OLD_IMAGE
    replay = workflow.apply(expect_current=workflow.release_id)
    assert replay.report["replayed"] is True

    existing = Installation(tmp_path / "existing", release_db, spec={
        "image": {"runtime": "podman", "mode": "existing", "digest": NEW_IMAGE},
    })
    assert existing.workflow.plan().report["image"]["digest"] == NEW_IMAGE


@pytest.mark.parametrize("observed", ["a" * 12, "g" * 64, "A" * 64, OLD_IMAGE])
def test_runtime_image_id_must_match_the_full_declared_digest(
    tmp_path: Path, release_db, observed: str,
) -> None:
    installation = Installation(
        tmp_path, release_db, spec={"image": {"mode": "existing", "digest": NEW_IMAGE}}
    )
    installation.new_image.digest = observed
    assert installation.workflow.plan().report["error"] == "image_digest_mismatch"


@pytest.mark.parametrize("host_port", [1, 8000, 18080, 65535])
def test_publish_allows_different_loopback_host_ports(
    tmp_path: Path, release_db, host_port: int
) -> None:
    publish = f"127.0.0.1:{host_port}:8000"
    document = spec_document(build_installation(tmp_path, release_db), service={"publish": publish})
    validate(document, json_schema("spec"))
    assert parse_spec(document).service.publish == publish


@pytest.mark.parametrize("publish", ["127.0.0.1:8080:8080", "0.0.0.0:8080:8000"])
def test_publish_requires_loopback_and_application_listener(
    tmp_path: Path, release_db, publish: str
) -> None:
    document = spec_document(build_installation(tmp_path, release_db), service={"publish": publish})
    with pytest.raises(ReleaseError, match="invalid_spec_document"):
        parse_spec(document)
    with pytest.raises(ValidationError):
        validate(document, json_schema("spec"))


def test_existing_image_schema_and_parser_both_require_digest(tmp_path: Path, release_db) -> None:
    document = Installation(tmp_path, release_db).spec.model_dump(mode="json")
    document["image"]["mode"] = "existing"
    document["image"]["digest"] = None
    schema = json_schema("spec")

    Draft202012Validator.check_schema(schema)
    with pytest.raises(ValidationError):
        validate(document, schema)
    with pytest.raises(ReleaseError) as failure:
        parse_spec(document)

    assert failure.value.code == "image_digest_required"


# ----------------------------------------------------------------------
# source verification before any mutation
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("attribute", "value", "code"),
    [
        ("git_status", " M src/blockwart/main.py", "source_tree_dirty"),
        ("head", "f" * 40, "source_ref_drift"),
        ("known_commits", (), "source_commit_missing"),
        ("commit_reachable", False, "source_commit_unreachable"),
        ("git_symbolic", "refs/heads/main", "source_commit_ambiguous"),
        ("is_repository", False, "source_not_a_repository"),
        ("toplevel", "/somewhere/else", "source_root_mismatch"),
    ],
)
def test_apply_rejects_unsafe_source_state_before_mutation(
    tmp_path: Path, release_db, attribute: str, value: Any, code: str
) -> None:
    installation = Installation(tmp_path, release_db)
    setattr(installation.host, attribute, value)

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.outcome == OUTCOME_FAILED
    assert outcome.exit_code == EXIT_FAILED
    assert outcome.report["error"] == code
    assert gate(outcome.report, "source_verified")["status"] == "failed"
    assert not installation.layout["state"].exists()
    assert list(installation.layout["backups"].iterdir()) == []


def test_apply_rejects_missing_image_build_evidence(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, image={"build_revision_present": False})

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "image_build_revision_missing"
    assert list(installation.layout["backups"].iterdir()) == []


def test_apply_rejects_image_built_from_another_commit(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, image={"build_revision": "9" * 40})

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "image_build_revision_mismatch"


def test_apply_rejects_packaged_schema_drift(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, image={"packaged_head": "20260101_0001"})

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "packaged_schema_mismatch"
    assert gate(outcome.report, "packaged_schema")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []


def test_source_drift_during_build_is_rejected_before_backup(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, host={"drift_source_after_build": True})

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "source_ref_drift"
    assert gate(outcome.report, "source_reverified")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []


def test_build_context_contains_only_exact_commit_files(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    (installation.layout["repository"] / ".env").write_text(
        "PRIVATE_TOKEN=must-not-enter-build\n", encoding="utf-8"
    )
    (installation.layout["repository"] / "private.sqlite3").write_bytes(b"private")

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.outcome == OUTCOME_SUCCEEDED
    assert installation.host.build_context_entries == ("Dockerfile",)
    build_call = next(call for call in installation.host.calls if call[1] == "build")
    assert build_call[-1] != str(installation.layout["repository"])
    assert "PRIVATE_TOKEN" not in canonical_json_text(outcome.report)


def test_real_git_archive_context_excludes_ignored_private_files(
    tmp_path: Path, release_db
) -> None:
    layout = build_installation(tmp_path, release_db)
    repository = layout["repository"]
    (repository / ".gitignore").write_text(".env\n*.sqlite3\n", encoding="utf-8")
    (repository / ".env").write_text("PRIVATE_TOKEN=ignored\n", encoding="utf-8")
    (repository / "private.sqlite3").write_bytes(b"ignored")

    def git(*argv: str) -> str:
        completed = subprocess.run(  # noqa: S603 - fixed git argv in a temp repository
            ("git", "-C", str(repository), *argv),
            check=True,
            capture_output=True,
            text=True,
        )
        return completed.stdout.strip()

    git("init", "--quiet")
    git("config", "commit.gpgsign", "false")
    git("add", "Dockerfile", ".gitignore")
    git(
        "-c",
        "user.name=Blockwart Test",
        "-c",
        "user.email=release-test@example.invalid",
        "commit",
        "--quiet",
        "-m",
        "fixture",
    )
    commit = git("rev-parse", "HEAD")
    tree = git("rev-parse", f"{commit}^{{tree}}")
    document = spec_document(layout)
    document["source"]["commit"] = commit
    spec = parse_spec(document)
    workflow = ReleaseWorkflow(spec, runner=SubprocessCommandRunner(), clock=FakeClock())
    workflow.store.prepare()

    with workflow._exact_build_context(  # noqa: SLF001 - focused boundary proof
        SourceEvidence(commit=commit, tree=tree, clean=True)
    ) as context:
        assert (context / "Dockerfile").is_file()
        assert (context / ".gitignore").is_file()
        assert not (context / ".env").exists()
        assert not (context / "private.sqlite3").exists()


def test_exported_apply_requires_compare_and_set_argument(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)

    with pytest.raises(TypeError):
        installation.workflow.apply()  # type: ignore[call-arg]
    with pytest.raises(ReleaseError) as failure:
        installation.workflow.apply(expect_current=None)  # type: ignore[arg-type]

    assert failure.value.code == "expect_current_required"
    assert not installation.layout["state"].exists()


# ----------------------------------------------------------------------
# happy path
# ----------------------------------------------------------------------
def test_apply_completes_candidate_and_cutover(tmp_path: Path, release_db) -> None:
    readiness = check_database_readiness(Settings(database_url=release_db))
    assert readiness.checks["authorization"] == "ok"
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    report = outcome.report

    assert outcome.outcome == OUTCOME_SUCCEEDED
    assert outcome.exit_code == EXIT_OK
    assert report["changed"] is True
    assert report["replayed"] is False
    assert report["error"] is None
    assert report["image"]["digest"] == NEW_IMAGE
    for name in (
        "candidate_migration",
        "candidate_schema",
        "candidate_db_check",
        "candidate_integrity",
        "candidate_runtime_layout",
        "candidate_readiness",
        "candidate_health",
        "target_capabilities",
        "cutover_service_stopped",
        "cutover_service_started",
        "cutover_runtime_layout",
        "cutover_readiness",
        "cutover_health",
        "cutover_schema",
        "cutover_integrity",
        "pointers_committed",
        "retention_applied",
    ):
        assert gate(report, name)["status"] == "passed", name
    assert installation.host.containers["blockwart"].image == NEW_IMAGE

    store = installation.workflow.store
    current = store.read_pointer(CURRENT_POINTER)
    previous = store.read_pointer(PREVIOUS_POINTER)
    assert current is not None and current.release_id == installation.workflow.release_id
    assert current.image_digest == NEW_IMAGE
    assert previous is not None and previous.release_id == PREVIOUS_RELEASE_ID
    assert current.generation > previous.generation


@pytest.mark.parametrize("wrong_build", [False, True])
def test_published_readiness_checks_cutover_and_rollback_on_host_port(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, wrong_build: bool
) -> None:
    requests: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            image = installation.host.containers["blockwart"].image
            requests.append((self.path, image))
            build = COMMIT if image == NEW_IMAGE and not wrong_build else "c" * 40
            body = {"ok": True, "revision": SCHEMA_REVISION, "build_revision": build}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        publish = f"127.0.0.1:{server.server_port}:8000"
        installation = Installation(
            tmp_path,
            release_db,
            spec={"service": {"publish": publish}, "timeouts": {"readiness_seconds": 2}},
        )
        installation.seed_running_release()
        fake_run = installation.host.run

        def run(argv, **kwargs):
            if argv[0] == sys.executable:
                return SubprocessCommandRunner().run(argv, **kwargs)
            return fake_run(argv, **kwargs)

        monkeypatch.setattr(installation.host, "run", run)
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
        finally:
            server.shutdown()
            thread.join()

    expected_images = [NEW_IMAGE, OLD_IMAGE] if wrong_build else [NEW_IMAGE]
    assert requests == [("/api/health/ready", image) for image in expected_images]
    if wrong_build:
        assert outcome.outcome == OUTCOME_ROLLED_BACK
        assert outcome.report["error"] == "cutover_build_revision_mismatch"
    else:
        assert outcome.outcome == OUTCOME_SUCCEEDED


def test_release_bundle_is_immutable_and_binds_release_evidence(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    store = installation.workflow.store
    release_id = installation.workflow.release_id
    manifest = store.read_manifest(release_id)
    assert manifest["manifest_version"] == 1
    assert manifest["source"]["commit"] == COMMIT
    assert manifest["image"]["digest"] == NEW_IMAGE
    assert manifest["image"]["build_revision"] == COMMIT
    assert manifest["schema"]["expected_revision"] == SCHEMA_REVISION
    assert manifest["schema"]["packaged_revision"] == SCHEMA_REVISION
    assert {item["name"] for item in manifest["artifacts"]} == {
        "build",
        "contract",
        "source",
    }
    recorded = store.artifact_digests(release_id)
    for artifact in manifest["artifacts"]:
        assert recorded[artifact["name"]] == artifact["sha256"]
    manifest_file = store.manifest_path(release_id)
    assert manifest_file.stat().st_mode & 0o222 == 0
    with pytest.raises(PermissionError):
        manifest_file.write_text("tampered", encoding="utf-8")


def test_failed_bundle_write_cleans_own_staging_and_allows_retry(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    installation = Installation(tmp_path, release_db)
    previous = installation.seed_running_release()
    workflow = installation.workflow
    store = workflow.store

    def fail_sidecar(path: Path, payload: bytes, *, mode: int) -> None:
        path.write_bytes(payload[:4])
        raise OSError("write failed")

    with monkeypatch.context() as patch:
        patch.setattr("blockwart.release.state.create_exclusive_bytes", fail_sidecar)
        failed = workflow.apply(expect_current=previous.release_id)

    assert gate(failed.report, "bundle_written")["status"] == "failed"
    assert list(store.releases_dir.iterdir()) == [store.bundle_dir(previous.release_id)]
    assert store.verify_bundle(previous.release_id) == previous.manifest_digest
    assert workflow.apply(expect_current=previous.release_id).outcome == OUTCOME_SUCCEEDED


@pytest.mark.parametrize(
    ("replace", "fail"),
    [(False, True), (True, True), (True, False)],
    ids=["open_failure", "replaced_failure", "replaced_success"],
)
def test_staging_acquisition_removes_only_own_directory(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, replace: bool, fail: bool
) -> None:
    installation = Installation(tmp_path, release_db)
    previous = installation.seed_running_release()
    workflow = installation.workflow
    store = workflow.store
    staging = store.releases_dir / f".{workflow.release_id}.staging"
    original_open = os.open
    injected = False

    def open_staging(path: Any, *args: Any, **kwargs: Any) -> int:
        nonlocal injected
        if path == staging and not injected:
            injected = True
            if replace:
                staging.rename(staging.with_suffix(".parked"))
                staging.mkdir()  # Even empty staging may belong to another writer.
            if fail:
                raise OSError("staging open failed")
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "open", open_staging)
        failed = workflow.apply(expect_current=previous.release_id)

    assert injected
    assert gate(failed.report, "bundle_written")["status"] == "failed"
    assert store.verify_bundle(previous.release_id) == previous.manifest_digest
    if replace:
        assert staging.is_dir()
        assert not list(staging.iterdir())
    else:
        assert not staging.exists()
        assert workflow.apply(expect_current=previous.release_id).outcome == OUTCOME_SUCCEEDED


@pytest.mark.parametrize("existing", [True, False], ids=["preexisting", "replaced"])
def test_failed_bundle_preserves_foreign_staging(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    installation = Installation(tmp_path, release_db)
    workflow = installation.workflow
    store = workflow.store
    store.prepare()
    staging = store.releases_dir / f".{workflow.release_id}.staging"
    evidence = staging / "evidence"

    def occupy_staging() -> None:
        staging.mkdir()
        evidence.write_bytes(b"other attempt")

    def fail_rename(source: Path, target: Path) -> None:
        if source == staging:
            original_rename(staging, staging.with_suffix(".parked"))
            occupy_staging()
            raise OSError("rename failed")
        original_rename(source, target)

    original_rename = os.rename
    if existing:
        occupy_staging()
    else:
        monkeypatch.setattr(os, "rename", fail_rename)
    outcome = workflow.apply(expect_current="none")

    assert outcome.report["error"] == (
        "bundle_staging_exists" if existing else "bundle_write_failed"
    )
    assert evidence.read_bytes() == b"other attempt"
    assert not store.bundle_dir(workflow.release_id).exists()


def test_manifest_and_report_are_schema_valid_and_host_configuration_free(
    tmp_path: Path,
    release_db,
) -> None:
    environment_file = tmp_path / "runtime.env"
    installation = Installation(
        tmp_path,
        release_db,
        spec={"service": {"environment_file": str(environment_file)}},
    )
    with environment_file.open("a") as handle:
        handle.write("BLOCKWART_SECRET_REFERENCE=example-reference\n")
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    manifest = installation.workflow.store.read_manifest(installation.workflow.release_id)
    current = installation.workflow.store.read_pointer(CURRENT_POINTER)

    validate(manifest, json_schema("manifest"))
    validate(outcome.report, json_schema("report"))
    assert current is not None
    validate(current.payload(), json_schema("pointer"))
    rendered = canonical_json_text(manifest)
    assert str(environment_file) not in rendered
    assert str(installation.layout["data"]) not in rendered
    assert "127.0.0.1:8000:8000" not in rendered


def test_repeated_apply_replays_without_a_second_cutover(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    first = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert first.outcome == OUTCOME_SUCCEEDED
    tag = first.report["image"]["tag"]
    assert installation.images[tag].digest == first.report["image"]["digest"] == NEW_IMAGE
    calls_after_first = len(installation.host.calls)

    second = installation.workflow.apply(expect_current=installation.workflow.release_id)

    assert second.outcome == OUTCOME_SUCCEEDED
    assert second.report["changed"] is False
    assert second.report["replayed"] is True
    assert "cutover_service_stopped" not in gate_names(second.report)
    assert len(installation.host.calls) - calls_after_first < 15
    assert sum(call[1] == "build" for call in installation.host.calls) == 1
    backups = sorted(path.name for path in installation.layout["backups"].iterdir())
    assert len(backups) == 1


def test_release_lock_is_single_writer(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.workflow.store.prepare()

    with release_lock(installation.workflow.store, exclusive=True):
        with pytest.raises(ReleaseError) as failure:
            with release_lock(installation.workflow.store, exclusive=True):
                pass
    assert failure.value.code == "release_lock_held"


def test_missing_current_bundle_artifact_fails_before_backup(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    artifact = (
        installation.workflow.store.bundle_dir(PREVIOUS_RELEASE_ID) / "artifacts" / "build.json"
    )
    artifact.unlink()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "bundle_artifact_missing"
    assert gate(outcome.report, "current_pointer_verified")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []


# ----------------------------------------------------------------------
# database backup and restored-copy-only candidate
# ----------------------------------------------------------------------
def test_backup_is_consistent_verified_and_outside_the_data_path(
    tmp_path: Path, release_db
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    report = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID).report

    backup_directories = sorted(installation.layout["backups"].iterdir())
    assert len(backup_directories) == 1
    backup = backup_directories[0] / "pre-release.dump"
    receipt = backup_directories[0] / "pre-release.dump.receipt.json"
    assert backup.is_file() and receipt.is_file()
    assert backup.stat().st_mode & 0o222 == 0
    assert receipt.stat().st_mode & 0o222 == 0
    assert report["backup"]["backup_sha256"] == _digest(backup_directories[0] / "cutover.dump")
    assert row_count(backup) == row_count(installation.database_url)
    with restored_archive(backup) as db:
        assert (
            db.exec_driver_sql(
                "SELECT count(*) FROM pg_constraint WHERE NOT convalidated"
            ).scalar_one()
            == 0
        )
        assert db.exec_driver_sql("SELECT * FROM catalog_objects ORDER BY id").all() == contents(
            installation.database_url
        )


def test_missing_backup_root_is_created_protected_under_umask_zero(
    tmp_path: Path,
    release_db,
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    installation.layout["backups"].rmdir()
    previous_umask = os.umask(0o000)
    try:
        outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    finally:
        os.umask(previous_umask)

    assert outcome.outcome == OUTCOME_SUCCEEDED
    assert stat.S_IMODE(installation.layout["backups"].stat().st_mode) == 0o750
    attempt = next(installation.layout["backups"].iterdir())
    assert stat.S_IMODE(attempt.stat().st_mode) == 0o750


def test_candidate_never_touches_the_live_database(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    before = contents(installation.database_url)
    observed = []

    def inspect(_image_digest: str) -> None:
        candidate = next(
            c for c in installation.host.containers.values() if "-candidate-" in c.name
        )
        assert candidate.network_mode == "none"
        assert f"BLOCKWART_DATABASE_URL={CANDIDATE_URL}" in candidate.environment
        assert all(release_db not in item for item in candidate.environment)
        socket = next(
            src for _, src, dst, rw in candidate.mounts if dst == "/run/blockwart-pg" and not rw
        )
        with connect(CANDIDATE_URL.replace("/run/blockwart-pg", socket)) as db:
            assert db.exec_driver_sql("SHOW is_superuser").scalar_one() == "off"
            assert db.exec_driver_sql("SELECT * FROM catalog_objects ORDER BY id").all() == before
            db.exec_driver_sql("CREATE TABLE rehearsal_only (id integer)")
        observed.append(Path(socket))

    installation.host.candidate_start_side_effect = inspect
    assert installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID).exit_code == EXIT_OK
    assert len(observed) == 1 and not observed[0].exists()
    with connect(installation.database_url) as db:
        assert db.exec_driver_sql("SELECT to_regclass('rehearsal_only')").scalar_one() is None

    candidate_calls = [
        command for command in installation.host.calls if "-candidate-" in " ".join(command)
    ]
    assert candidate_calls
    data_directory = str(installation.layout["data"])
    for command in candidate_calls:
        assert all(data_directory not in argument for argument in command)
        assert str(installation.layout["env"]) not in command
    assert all(release_db not in " ".join(call) for call in installation.host.calls)
    assert contents(installation.database_url) == before


def _research_schema(url: str) -> tuple[str, bool]:
    with connect(url) as db:
        revision, installed = db.exec_driver_sql(
            "SELECT version_num, to_regclass('project_research_links') IS NOT NULL "
            "FROM alembic_version"
        ).one()
        return revision, installed


def _pre_extension_graph(url: str) -> None:
    with connect(url) as db:
        db.exec_driver_sql("DROP TABLE project_research_links")
        db.exec_driver_sql("DROP FUNCTION graph_check_research_instances()")


def test_rehearsal_upgrade_cannot_substitute_for_target_upgrade(
    tmp_path: Path, release_db, pg_url_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pre_extension_graph(release_db)
    # An unrelated default connection would incorrectly pass the gate.
    other = pg_url_factory()
    assert upgrade_database(other) == SCHEMA_REVISION
    monkeypatch.setenv("BLOCKWART_DATABASE_URL", other)
    installation = Installation(tmp_path, release_db)
    previous = installation.seed_running_release()
    before = contents(release_db)
    rehearsals = []

    def observe_rehearsal(_digest: str) -> None:
        candidate = next(
            c for c in installation.host.containers.values() if "-candidate-" in c.name
        )
        rehearsals.append(_research_schema(candidate.database_url(candidate=True)))

    installation.host.candidate_start_side_effect = observe_rehearsal
    plan = installation.workflow.plan()
    assert plan.outcome == OUTCOME_PLANNED
    assert not rehearsals and not list(installation.layout["backups"].iterdir())
    assert all("blockwart.release.target" not in call for call in installation.host.calls)
    assert _research_schema(release_db) == (SCHEMA_REVISION, False)

    result = installation.workflow.apply(expect_current=previous.release_id)
    assert rehearsals == [(SCHEMA_REVISION, True)]
    assert gate(result.report, "candidate_cleanup")["status"] == "passed"
    assert result.outcome == OUTCOME_FAILED
    assert result.report["error"] == "target_research_links_upgrade_required"
    assert gate(result.report, "target_capabilities")["status"] == "failed"
    assert gate(plan.report, "target_capabilities")["status"] == "planned"
    assert "cutover_service_stopped" not in gate_names(result.report)
    assert result.report["rollback"] is None
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert installation.workflow.store.read_pointer(CURRENT_POINTER) == previous
    assert _research_schema(release_db) == (SCHEMA_REVISION, False)
    assert contents(release_db) == before
    validate(result.report, json_schema("report"))
    assert release_db not in canonical_json_text(result.report)

    # A separate, explicit operator upgrade leaves the marker unchanged.
    assert upgrade_database(release_db) == SCHEMA_REVISION
    assert _research_schema(release_db) == (SCHEMA_REVISION, True)
    # Rebuilding this commit would now move the published tag to a different image.
    alternate = "sha256:" + "3" * 64
    installation.images[alternate] = FakeImage(alternate)
    installation.host.built_digest = alternate
    retry = installation.workflow.apply(expect_current=previous.release_id)
    assert retry.outcome == OUTCOME_SUCCEEDED, retry.report["error"]
    assert sum(call[1] == "build" for call in installation.host.calls) == 1
    assert installation.images[retry.report["image"]["tag"]].digest == NEW_IMAGE
    assert len(list(installation.layout["backups"].iterdir())) == 2
    for name in (
        "source_reverified", "packaged_schema", "database_backup", "candidate_restore",
        "candidate_migration", "candidate_schema", "candidate_db_check", "candidate_integrity",
        "candidate_readiness", "candidate_health", "target_capabilities",
    ):
        assert gate(retry.report, name)["status"] == "passed"
    assert rehearsals == [(SCHEMA_REVISION, True)] * 2
    names = gate_names(retry.report)
    assert names.index("candidate_cleanup") < names.index("target_capabilities")
    assert names.index("target_capabilities") < names.index("cutover_service_stopped")
    assert gate(retry.report, "cutover_database_snapshot")["status"] == "passed"
    assert installation.host.containers["blockwart"].image == NEW_IMAGE
    assert contents(release_db) == before


@pytest.mark.parametrize(("matching", "occupied"), [(False, False), (False, True), (True, False)])
def test_retry_rebuild_publishes_only_the_bundled_digest(
    tmp_path: Path, release_db, matching: bool, occupied: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    installation = Installation(tmp_path, release_db, image={"candidate_check_ok": False})
    workflow, host = installation.workflow, installation.host
    failed = workflow.apply(expect_current="none")
    assert gate(failed.report, "candidate_db_check")["status"] == "failed"
    manifest = workflow.store.verify_bundle(workflow.release_id)
    tag = failed.report["image"]["tag"]
    del host.images[NEW_IMAGE], host.images[tag]
    if occupied:
        host.images[tag] = installation.old_image
    proposed = NEW_IMAGE if matching else "sha256:" + "3" * 64
    build = host._build

    def rebuild(command, arguments):
        host.images[proposed] = FakeImage(proposed)
        host.built_digest = proposed
        return build(command, arguments)

    monkeypatch.setattr(host, "_build", rebuild)
    installation.clock.advance(1)
    retry = workflow.apply(expect_current="none")
    assert workflow.store.verify_bundle(workflow.release_id) == manifest
    assert sum(call[1] == "build" for call in host.calls) == 2
    if matching:
        assert retry.outcome == OUTCOME_SUCCEEDED, retry.report["error"]
        assert host.images[tag].digest == NEW_IMAGE
    else:
        assert retry.outcome == OUTCOME_FAILED
        if occupied:
            assert host.images[tag] is installation.old_image
        else:
            assert tag not in host.images
        assert gate(retry.report, "image_resolved")["status"] == "failed"
        assert "database_backup" not in gate_names(retry.report)
        assert not any(call[1] == "create" for call in host.calls)
    assert not set(host.images) - {NEW_IMAGE, OLD_IMAGE, proposed, tag}


@pytest.mark.parametrize("failure", ["command", "exception", "reassigned"])
def test_failed_retry_tag_cleanup_preserves_error_and_retries_original_binding(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    installation = Installation(tmp_path, release_db, image={"candidate_check_ok": False})
    workflow, host = installation.workflow, installation.host
    failed = workflow.apply(expect_current="none")
    assert gate(failed.report, "candidate_db_check")["status"] == "failed"
    published = failed.report["image"]["tag"]
    del host.images[NEW_IMAGE], host.images[published]
    proposed = "sha256:" + "3" * 64
    host.images[proposed] = FakeImage(proposed)
    host.built_digest = proposed
    expected = "image_digest_mismatch"
    if failure == "exception":
        # A build may have produced a tag before revision validation fails.
        host.images[proposed].build_revision = "c" * 40
        expected = "image_build_revision_mismatch"
    original = host._container

    def refuse_removal(command):
        if command[1:3] == ("image", "rm"):
            if failure == "exception":
                raise OSError("runtime unavailable")
            return CommandResult(command, 1, "", "image in use")
        return original(command)

    with monkeypatch.context() as patch:
        patch.setattr(host, "_container", refuse_removal)
        retry = workflow.apply(expect_current="none")
    assert retry.report["error"] == expected
    assert "database_backup" not in gate_names(retry.report)
    assert published not in host.images
    (temporary,) = (tag for tag in host.images if tag.startswith("blockwart:retry-"))
    pending = workflow.store.read_image_tags()
    assert [(tag.runtime, tag.reference, tag.digest) for tag in pending] == [
        ("docker", temporary, proposed)
    ]
    other = build_spec(installation.layout, image={"runtime": "podman"})
    alternate = ReleaseWorkflow(other, runner=host, clock=installation.clock)
    assert alternate._prune_image_references(()) == ()
    assert workflow.store.read_image_tags() == pending

    if failure == "reassigned":
        host.images[temporary] = installation.old_image
    host.images[NEW_IMAGE] = FakeImage(NEW_IMAGE)
    host.built_digest = NEW_IMAGE
    spec = build_spec(installation.layout, image={"repository": "next"})
    following = ReleaseWorkflow(spec, runner=host, clock=installation.clock)
    later = following.apply(expect_current="none")
    assert later.outcome == OUTCOME_SUCCEEDED, later.report["error"]
    assert gate(later.report, "retention_applied")["status"] == "passed"
    assert workflow.store.read_image_tags() == []
    if failure == "reassigned":
        assert host.images[temporary] is installation.old_image
    else:
        assert temporary in later.report["retention"]["image_references_removed"]
        assert temporary not in host.images
    assert host.images[later.report["image"]["tag"]].digest == NEW_IMAGE


@pytest.mark.parametrize("reassigned", [False, True])
def test_retry_retains_observed_binding_when_revision_inspection_fails(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, reassigned: bool,
) -> None:
    installation = Installation(tmp_path, release_db, image={"candidate_check_ok": False})
    workflow, host = installation.workflow, installation.host
    failed = workflow.apply(expect_current="none")
    assert gate(failed.report, "candidate_db_check")["status"] == "failed"
    published = failed.report["image"]["tag"]
    del host.images[NEW_IMAGE], host.images[published]
    proposed = "sha256:" + "3" * 64
    host.images[proposed] = FakeImage(proposed)
    host.built_digest = proposed
    inspect = host._image_inspect
    observed = []

    def fail_revision(command, arguments):
        if arguments[-2:] == ["{{json .Config.Env}}", proposed]:
            (temporary,) = (key for key in host.images if key.startswith("blockwart:retry-"))
            observed.append(temporary)
            if reassigned:
                host.images[temporary] = installation.old_image
            return CommandResult(command, 1, "", "revision inspection unavailable")
        if not reassigned and arguments[-1] in observed:
            return CommandResult(command, 1, "", "runtime unavailable")
        return inspect(command, arguments)

    with monkeypatch.context() as patch:
        patch.setattr(host, "_image_inspect", fail_revision)
        retry = workflow.apply(expect_current="none")
    assert retry.report["error"] == "image_inspect_failed"
    assert "database_backup" not in gate_names(retry.report)
    assert published not in host.images
    (temporary,) = observed
    pending = workflow.store.read_image_tags()
    if reassigned:
        assert host.images.get(temporary) is installation.old_image
        assert not pending
    else:
        assert [(tag.runtime, tag.reference, tag.digest) for tag in pending] == [
            ("docker", temporary, proposed)
        ]
        workflow._prune_image_references(())
        assert temporary not in host.images
        assert not workflow.store.read_image_tags()


def test_invalid_retry_bundle_stops_before_build_or_tagging(tmp_path: Path) -> None:
    installation = Installation(tmp_path, "postgresql://db.example.invalid/catalog")
    workflow = installation.workflow
    workflow.store.prepare()
    workflow.store.bundle_dir(workflow.release_id).mkdir(mode=0o750)
    outcome = workflow.apply(expect_current="none")
    assert outcome.report["error"] == "invalid_release_bundle"
    assert not any(call[1] in {"build", "tag"} for call in installation.host.calls)


def test_first_release_explains_separate_target_upgrade(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    _pre_extension_graph(release_db)
    installation = Installation(tmp_path, release_db)
    spec = tmp_path / "spec.json"
    spec.write_text(installation.spec.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(release_cli, "SubprocessCommandRunner", lambda: installation.host)
    monkeypatch.setattr(release_cli, "SystemClock", lambda: installation.clock)

    code = release_cli.main(["release", "--spec", str(spec), "--apply", "--expect-current", "none"])

    assert code == EXIT_FAILED
    output = capsys.readouterr()
    assert json.loads(output.out)["error"] == "target_research_links_upgrade_required"
    assert "blockwart-db upgrade" in output.err
    assert release_db not in output.out + output.err
    assert not installation.host.containers
    assert _research_schema(release_db) == (SCHEMA_REVISION, False)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (
            "ALTER TABLE project_research_links DROP COLUMN author_id",
            "target_capabilities_unverified",
        ),
        ("UPDATE alembic_version SET version_num = 'other_revision'", "target_schema_mismatch"),
    ],
)
def test_incompatible_target_after_rehearsal_fails_before_stop(
    tmp_path: Path, release_db, change: str, code: str
) -> None:
    installation = Installation(tmp_path, release_db)
    previous = installation.seed_running_release()

    def change_target(_digest: str) -> None:
        with connect(release_db) as db:
            db.exec_driver_sql(change)

    installation.host.candidate_start_side_effect = change_target
    result = installation.workflow.apply(expect_current=previous.release_id)

    assert result.report["error"] == code
    assert gate(result.report, "candidate_health")["status"] == "passed"
    assert gate(result.report, "target_capabilities")["status"] == "failed"
    assert "cutover_service_stopped" not in gate_names(result.report)
    assert result.report["rollback"] is None
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert installation.workflow.store.read_pointer(CURRENT_POINTER) == previous
    assert release_db not in canonical_json_text(result.report)


def test_target_layout_check_uses_read_only_transaction(
    release_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    check_layout = target.check_research_links
    observed = []

    def inspect(conn) -> None:
        observed.append(conn.exec_driver_sql("SHOW transaction_read_only").scalar_one())
        check_layout(conn)

    monkeypatch.setattr(target, "check_research_links", inspect)
    assert target.check_target(release_db, SCHEMA_REVISION) == "compatible"
    assert observed == ["on"]


def test_candidate_migration_failure_stops_before_cutover(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, image={"migration_ok": False})
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_FAILED
    assert outcome.report["error"] == "candidate_migration_failed"
    assert "cutover_service_stopped" not in gate_names(outcome.report)
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert installation.workflow.store.read_pointer(CURRENT_POINTER).release_id == (
        PREVIOUS_RELEASE_ID
    )


def test_timed_out_one_shot_candidate_is_removed_without_touching_unrelated(
    tmp_path: Path,
    release_db,
) -> None:
    installation = Installation(tmp_path, release_db, image={"migration_timeout": True})
    installation.seed_running_release()
    installation.host.start_container("unrelated-issue210-test", OLD_IMAGE)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "candidate_migration_timeout"
    assert "unrelated-issue210-test" in installation.host.containers
    assert all(not name.endswith("-migration") for name in installation.host.containers)
    removals = [call for call in installation.host.calls if call[1:3] == ("rm", "--force")]
    assert any(call[-1].endswith("-migration") for call in removals)


def test_candidate_requires_complete_owner_coverage(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    def uncover_object(_digest: str) -> None:
        candidate = next(
            c for c in installation.host.containers.values() if "-candidate-" in c.name
        )
        url = candidate.database_url(candidate=True)
        with connect(url) as db:
            db.exec_driver_sql("DELETE FROM object_grants WHERE object_id = 'object-1'")
        with pytest.raises(DatabaseReadinessError) as failure:
            check_database_readiness(Settings(database_url=url))
        assert failure.value.revision == SCHEMA_REVISION
        assert failure.value.code == "owner_coverage_incomplete"

    installation.host.candidate_start_side_effect = uncover_object
    result = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert result.outcome == OUTCOME_FAILED
    assert gate(result.report, "candidate_readiness")["status"] == "failed"
    assert "cutover_service_stopped" not in gate_names(result.report)
    assert check_database_readiness(Settings(database_url=release_db)).revision == SCHEMA_REVISION


def test_candidate_readiness_failure_stops_before_cutover(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, image={"candidate_readiness": "never"})
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "candidate_readiness_timeout"
    assert gate(outcome.report, "candidate_readiness")["status"] == "failed"
    assert installation.host.containers["blockwart"].image == OLD_IMAGE


def test_candidate_health_failure_stops_before_cutover(tmp_path: Path, release_db) -> None:
    installation = Installation(
        tmp_path, release_db, image={"candidate_health": (("unhealthy", "fresh"),)}
    )
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "candidate_health_unhealthy"
    assert gate(outcome.report, "candidate_readiness")["status"] == "passed"
    assert gate(outcome.report, "candidate_health")["status"] == "failed"
    assert installation.host.containers["blockwart"].image == OLD_IMAGE


def test_readiness_and_health_are_distinct_ordered_gates(tmp_path: Path, release_db) -> None:
    """A healthy status observed before readiness is the known race and is rejected."""
    installation = Installation(
        tmp_path, release_db, image={"candidate_health": (("healthy", "stale"),)}
    )
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    names = gate_names(outcome.report)

    assert outcome.report["error"] == "candidate_health_stale"
    assert names.index("candidate_readiness") < names.index("candidate_health")
    assert gate(outcome.report, "candidate_readiness")["status"] == "passed"


def test_candidate_health_accepts_a_probe_finished_after_readiness(
    tmp_path: Path, release_db
) -> None:
    installation = Installation(
        tmp_path,
        release_db,
        image={"candidate_health": (("healthy", "stale"), ("healthy", "fresh"))},
    )
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_SUCCEEDED
    assert gate(outcome.report, "candidate_health")["status"] == "passed"


def test_live_database_drift_after_candidate_preserves_new_writes_and_aborts(
    tmp_path: Path,
    release_db,
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    def write_after_candidate(_image_digest: str) -> None:
        insert_object(installation.database_url, "concurrent-write")

    installation.host.candidate_start_side_effect = write_after_candidate

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["error"] == "stale_live_database"
    assert gate(outcome.report, "target_capabilities")["status"] == "passed"
    assert gate(outcome.report, "cutover_database_snapshot")["status"] == "failed"
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert row_count(installation.database_url) == 4
    readiness = check_database_readiness(Settings(database_url=release_db))
    assert readiness.checks["authorization"] == "ok"
    backup_directory = next(installation.layout["backups"].iterdir())
    assert row_count(backup_directory / "cutover.dump") == 4
    assert row_count(backup_directory / "failed.dump") == 4


def _digest(path: Path) -> str:
    import hashlib

    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


# ----------------------------------------------------------------------
# post-cutover failure and automatic rollback
# ----------------------------------------------------------------------
def _migrating_installation(tmp_path: Path, release_db, **kwargs: Any) -> Installation:
    """A host whose new image migrates the live database as it starts."""
    installation = Installation(tmp_path, release_db, **kwargs)
    installation.seed_running_release()

    def migrate(image_digest: str) -> None:
        if image_digest != NEW_IMAGE:
            return
        insert_object(installation.database_url, "migrated-object")

    installation.host.service_start_side_effect = migrate
    return installation


@pytest.mark.parametrize(
    ("image_behaviour", "code", "failing_gate"),
    [
        ({"service_start_timeout": True}, "cutover_timeout", "cutover_service_started"),
        ({"service_start_ok": False}, "cutover_start_failed", "cutover_service_started"),
        ({"service_readiness": "never"}, "cutover_readiness_timeout", "cutover_readiness"),
        (
            {"service_health": (("unhealthy", "fresh"),)},
            "cutover_health_unhealthy",
            "cutover_health",
        ),
        (
            {"service_health": (("healthy", "stale"),)},
            "cutover_health_stale",
            "cutover_health",
        ),
        ({"service_check_ok": False}, "cutover_schema_check_failed", "cutover_schema"),
        ({"service_integrity_ok": False}, "cutover_integrity_failed", "cutover_integrity"),
    ],
)
def test_every_post_cutover_failure_restores_the_previous_pair(
    tmp_path: Path, release_db, image_behaviour: dict[str, Any], code: str, failing_gate: str
) -> None:
    installation = _migrating_installation(tmp_path, release_db, image=image_behaviour)
    pre_release_rows = row_count(installation.database_url)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    report = outcome.report
    validate(report, json_schema("report"))

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.exit_code == EXIT_ROLLED_BACK
    assert report["error"] == code
    assert gate(report, "target_capabilities")["status"] == "passed"
    assert gate(report, failing_gate)["status"] == "failed"
    assert report["rollback"]["triggered_by"] == {"gate": failing_gate, "code": code}
    assert report["rollback"]["previous_release_id"] == PREVIOUS_RELEASE_ID
    assert report["rollback"]["previous_image_digest"] == OLD_IMAGE
    assert report["rollback"]["database_restored"] is True
    assert report["rollback"]["service_restored"] is True

    # the exact previous image serves again against the verified pre-release database
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert row_count(installation.database_url) == pre_release_rows
    for name in ("rollback_readiness", "rollback_health", "rollback_schema", "rollback_integrity"):
        assert gate(report, name)["status"] == "passed", name

    # the failed database is preserved next to its backup
    backup_directory = sorted(installation.layout["backups"].iterdir())[0]
    assert (backup_directory / "failed.dump").is_file()
    expected_failed_rows = pre_release_rows + (
        0 if code in {"cutover_timeout", "cutover_start_failed"} else 1
    )
    assert row_count(backup_directory / "failed.dump") == expected_failed_rows

    # pointers still describe the previous release
    store = installation.workflow.store
    assert store.read_pointer(CURRENT_POINTER).release_id == PREVIOUS_RELEASE_ID


def test_cutover_stop_timeout_rolls_back(tmp_path: Path, release_db) -> None:
    installation = _migrating_installation(tmp_path, release_db)
    installation.host.stop_timeout = True

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["error"] == "cutover_timeout"
    assert gate(outcome.report, "cutover_service_stopped")["status"] == "failed"
    assert installation.host.containers["blockwart"].image == OLD_IMAGE


def test_pointer_commit_failure_after_cutover_restores_the_previous_release(
    tmp_path: Path,
    release_db,
) -> None:
    installation = _migrating_installation(tmp_path, release_db)
    store = installation.workflow.store
    original = store.write_pointers

    def refuse(*, current: Pointer | None, previous: Pointer | None) -> None:
        if current is not None and current.release_id == installation.workflow.release_id:
            raise ReleaseError("pointer_write_failed", gate="pointers_committed")
        original(current=current, previous=previous)

    store.write_pointers = refuse  # type: ignore[method-assign]

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["error"] == "pointer_write_failed"
    assert installation.host.containers["blockwart"].image == OLD_IMAGE


def test_completion_report_failure_rolls_back_and_returns_redacted_evidence(
    tmp_path: Path,
    release_db,
) -> None:
    installation = _migrating_installation(tmp_path, release_db)

    def refuse_report(_name: str, _payload: Any) -> str:
        raise ReleaseError("report_storage_failed", gate="completion_report")

    installation.workflow.store.write_report = refuse_report  # type: ignore[method-assign]

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["error"] == "completion_report_write_failed"
    assert {item["code"] for item in outcome.report["diagnostics"]} >= {
        "completion_report_write_failed",
        "report_not_persisted",
    }
    assert installation.host.containers["blockwart"].image == OLD_IMAGE


@pytest.mark.parametrize("pointers", ["readable", "invalid", "missing"])
def test_failed_rollback_reports_durable_pointers_after_report_failure(
    tmp_path: Path, release_db, monkeypatch, pointers
) -> None:
    installation = _migrating_installation(tmp_path, release_db)
    installation.old_image.service_start_ok = False
    store = installation.workflow.store
    write_report = store.write_report

    def refuse_completion(name, payload):
        if payload["outcome"] == OUTCOME_SUCCEEDED:
            path = store.pointer_path(CURRENT_POINTER)
            if pointers == "invalid":
                path.write_bytes(b"not JSON")
            elif pointers == "missing":
                path.unlink()
            raise OSError("completion report unavailable")
        return write_report(name, payload)

    monkeypatch.setattr(store, "write_report", refuse_completion)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    report = outcome.report
    validate(report, json_schema("report"))
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    assert report["error"] == "rollback_start_failed"
    assert report["rollback"]["original_error"] == "completion_report_write_failed"
    assert report["rollback"]["rollback_error"] == {
        "gate": "rollback_service_started",
        "code": "rollback_start_failed",
    }
    assert report["rollback"]["pointers_restored"] is False
    assert report["rollback"]["previous_release_id"] == PREVIOUS_RELEASE_ID
    assert json.loads(next(store.reports_dir.iterdir()).read_bytes()) == report
    unknown = {"gate": "rollback_pointers", "code": "pointer_state_unknown"}
    if pointers == "readable":
        current = store.read_pointer(CURRENT_POINTER)
        previous = store.read_pointer(PREVIOUS_POINTER)
        assert (current.release_id, current.generation) == (installation.workflow.release_id, 5)
        assert (previous.release_id, previous.generation) == (PREVIOUS_RELEASE_ID, 4)
        assert report["pointers"] == {"current": current.summary(), "previous": previous.summary()}
        assert unknown not in report["diagnostics"]
    else:
        assert unknown in report["diagnostics"]
        assert report["pointers"] == {"current": None, "previous": None}


def test_failed_rollback_is_reported_fail_closed_without_destroying_evidence(
    tmp_path: Path,
    release_db,
) -> None:
    installation = _migrating_installation(tmp_path, release_db, image={"service_check_ok": False})
    installation.old_image.service_start_ok = False
    pre_release_rows = row_count(installation.database_url)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    report = outcome.report
    validate(report, json_schema("report"))

    assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    assert report["error"] == "rollback_start_failed"
    assert report["rollback"]["original_error"] == "cutover_schema_check_failed"
    assert report["rollback"]["rollback_error"]["gate"] == "rollback_service_started"
    assert report["rollback"]["database_restored"] is True

    backup_directory = sorted(installation.layout["backups"].iterdir())[0]
    backup = backup_directory / "pre-release.dump"
    assert backup.is_file()
    assert (backup_directory / "failed.dump").is_file()
    assert row_count(backup) == pre_release_rows
    assert row_count(backup_directory / "failed.dump") == pre_release_rows + 1
    assert installation.workflow.store.read_pointer(CURRENT_POINTER).release_id == (
        PREVIOUS_RELEASE_ID
    )
    persisted = sorted(installation.workflow.store.reports_dir.iterdir())
    assert persisted, "a fail-closed rollback still writes its report"


def test_rollback_requires_active_catalog_owner(tmp_path: Path, alembic_database) -> None:
    # The last active catalog owner cannot be demoted. Restore a legacy snapshot
    # instead: only the new image supplies the missing role on each database.
    url = alembic_database.database_url
    insert_object(url, "legacy", catalog_owner=False)
    installation = Installation(tmp_path, url, image={"service_integrity_ok": False})
    installation.seed_running_release()

    def promote_owner(digest: str) -> None:
        if digest != NEW_IMAGE:
            return
        container = next(c for c in installation.host.containers.values() if c.image == digest)
        with connect(container.database_url(candidate="-candidate-" in container.name)) as db:
            db.exec_driver_sql("UPDATE principals SET catalog_role = 'catalog_owner'")

    installation.host.candidate_start_side_effect = promote_owner
    installation.host.service_start_side_effect = promote_owner
    result = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert result.outcome == OUTCOME_ROLLBACK_FAILED
    assert gate(result.report, "cutover_readiness")["status"] == "passed"
    assert gate(result.report, "rollback_database_restored")["status"] == "passed"
    assert gate(result.report, "rollback_readiness")["status"] == "failed"
    assert result.report["rollback"]["service_contained"] is True
    with pytest.raises(DatabaseReadinessError) as failure:
        check_database_readiness(Settings(database_url=url))
    assert failure.value.revision == SCHEMA_REVISION
    assert failure.value.code == "catalog_owner_missing"


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        ("SELECT 1/0", "rollback_database_restored_failed"),
        (
            # The ready fixture owns every object. Remove its grant first so
            # this transaction reaches the digest check, not an FK failure.
            "SET LOCAL search_path = public; "
            "DELETE FROM object_grants WHERE object_id = 'object-0'; "
            "DELETE FROM catalog_objects WHERE id = 'object-0'",
            "rollback_database_digest_mismatch",
        ),
    ],
)
def test_failed_archive_reported_even_if_replacement_or_comparison_fails(
    tmp_path: Path, release_db, monkeypatch, statement, error
) -> None:
    installation = _migrating_installation(tmp_path, release_db, image={"service_check_ok": False})
    run = release_backup.run

    def inject_fault(*args, **kwargs):
        if args[0] == "psql" and "--single-transaction" in args:
            # pg_restore leaves an empty search path; catalog triggers need public.
            args = (*args, "-c", statement)
        return run(*args, **kwargs)

    monkeypatch.setattr(release_backup, "run", inject_fault)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    validate(outcome.report, json_schema("report"))
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    rollback = outcome.report["rollback"]
    assert rollback["rollback_error"] == {"gate": "rollback_database_restored", "code": error}
    assert rollback["database_restored"] is False
    archive = next(installation.layout["backups"].iterdir()) / "failed.dump"
    with restored_archive(archive) as db:
        ids = db.exec_driver_sql("SELECT id FROM catalog_objects ORDER BY id").scalars().all()
        assert ids == ["migrated-object", "object-0", "object-1", "object-2"]
    assert rollback["failed_database_preserved"] is True


@pytest.mark.parametrize("existing", [True, False])
def test_failed_archive_must_be_completed_by_this_attempt(
    tmp_path: Path, release_db, monkeypatch, existing
) -> None:
    installation = Installation(tmp_path, release_db, image={"service_check_ok": False})
    installation.seed_running_release()
    if existing:

        def preexisting(_image):
            directory = next(installation.layout["backups"].iterdir())
            (directory / "failed.dump").write_bytes(b"prior evidence")

        installation.host.service_start_side_effect = preexisting
    else:
        sync = release_backup.fsync_directory

        def fail_final_sync(directory):
            if (directory / "failed.dump").exists():
                raise OSError("directory sync failed")
            sync(directory)

        monkeypatch.setattr(release_backup, "fsync_directory", fail_final_sync)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    assert outcome.report["error"] == (
        "rollback_evidence_exists" if existing else "rollback_database_restored_failed"
    )
    archive = next(installation.layout["backups"].iterdir()) / "failed.dump"
    assert archive.is_file()
    if existing:
        assert archive.read_bytes() == b"prior evidence"
    assert outcome.report["rollback"]["failed_database_preserved"] is False
    assert outcome.report["rollback"]["database_restored"] is False


@pytest.mark.parametrize(
    ("operation", "code"),
    [
        ("container", "command_unavailable"),
        ("stop", "command_unavailable"),
        ("rm", "command_unavailable"),
        ("rm", "rollback_containment_failed"),
    ],
)
def test_containment_exceptions_keep_the_original_and_rollback_failures(
    tmp_path: Path, release_db, monkeypatch, operation, code
) -> None:
    installation = _migrating_installation(
        tmp_path, release_db, image={"service_integrity_ok": False}
    )
    installation.old_image.service_readiness = "never"
    host = installation.host
    run = host.run
    rollback_probed = False

    def fail_containment(argv, *, timeout_seconds, context=None):
        nonlocal rollback_probed
        if argv[0] == sys.executable and READINESS_PROBE in argv:
            rollback_probed = host.containers["blockwart"].image == OLD_IMAGE
        if rollback_probed and argv[1] == operation:
            if code == "command_unavailable":
                raise ReleaseError(code)
            raise UnicodeError("undecodable runtime output")
        return run(argv, timeout_seconds=timeout_seconds, context=context)

    monkeypatch.setattr(host, "run", fail_containment)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    report = outcome.report
    validate(report, json_schema("report"))
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
    assert report["error"] == "rollback_readiness_timeout"
    rollback = report["rollback"]
    assert rollback["original_error"] == "cutover_integrity_failed"
    assert rollback["triggered_by"] == {
        "gate": "cutover_integrity",
        "code": "cutover_integrity_failed",
    }
    assert rollback["rollback_error"] == {
        "gate": "rollback_readiness",
        "code": "rollback_readiness_timeout",
    }
    assert rollback["containment_error"] == {"gate": "rollback_containment", "code": code}
    assert rollback["service_contained"] is False
    assert "undecodable runtime output" not in canonical_json_text(report)


def test_failed_rollback_verification_contains_the_unverified_service(
    tmp_path: Path,
    release_db,
) -> None:
    installation = _migrating_installation(
        tmp_path, release_db, image={"service_integrity_ok": False}
    )
    installation.old_image.service_readiness = "never"

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
    assert outcome.report["error"] == "rollback_readiness_timeout"
    validate(outcome.report, json_schema("report"))
    assert outcome.exit_code == EXIT_ROLLBACK_FAILED
    assert outcome.report["rollback"]["original_error"] == "cutover_integrity_failed"
    assert outcome.report["rollback"]["service_contained"] is True
    assert "containment_error" not in outcome.report["rollback"]
    assert "blockwart" not in installation.host.containers
    assert gate(outcome.report, "rollback_readiness")["status"] == "failed"
    backup_directory = next(installation.layout["backups"].iterdir())
    assert (backup_directory / "failed.dump").is_file()


def test_rollback_never_runs_a_database_downgrade(tmp_path: Path, release_db) -> None:
    installation = _migrating_installation(
        tmp_path, release_db, image={"service_integrity_ok": False}
    )

    installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    for command in installation.host.calls:
        assert "downgrade" not in command


# ----------------------------------------------------------------------
# stale state, hooks, retention
# ----------------------------------------------------------------------
def test_stale_current_expectation_fails_before_mutation(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current="some-other-release")

    assert outcome.report["error"] == "stale_current_pointer"
    assert gate(outcome.report, "current_pointer_verified")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []


def test_expect_none_rejects_an_existing_current_release(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "stale_current_pointer"


def test_running_image_drift_from_the_current_pointer_fails_closed(
    tmp_path: Path, release_db
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    installation.host.start_container("blockwart", NEW_IMAGE)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "current_pointer_image_drift"
    assert list(installation.layout["backups"].iterdir()) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mounts", (("bind", "/wrong/data", "/data", True),)),
        ("published_ports", (("8000/tcp", "0.0.0.0", "8000"),)),
        ("restart_policy", "always"),
        ("environment", ("BLOCKWART_DATABASE_URL=postgresql+psycopg2://example.invalid/wrong",)),
    ],
)
def test_actual_current_runtime_layout_drift_fails_before_mutation(
    tmp_path: Path, release_db, field: str, value: Any
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    setattr(installation.host.containers["blockwart"], field, value)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.report["error"] == "current_runtime_layout_drift"
    assert gate(outcome.report, "current_pointer_verified")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []
    assert not any(call[1] == "build" for call in installation.host.calls if len(call) > 1)
    assert "/wrong" not in canonical_json_text(outcome.report)


@pytest.mark.parametrize("difference", ["mount", "network", "overlay"])
def test_safe_overlay_is_not_a_supported_managed_layout(
    tmp_path: Path, release_db, difference: str
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    current = installation.host.containers["blockwart"]
    if difference in {"mount", "overlay"}:
        current.mounts += (("bind", "/example/runtime", "/safe-control", False),)
    if difference in {"network", "overlay"}:
        # Docker reports the primary Compose network, not the full membership list.
        current.network_mode = "example_default"
    if difference == "overlay":
        current.environment += (
            "BLOCKWART_SAFE_URL=http://credential-safe:8200",
            "BLOCKWART_SAFE_AUTH_FILE=/safe-control/broker.json",
        )

    # Planning validates the source and specification, not the running service.
    assert installation.workflow.plan().outcome == OUTCOME_PLANNED
    result = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert result.report["error"] == "current_runtime_layout_drift"
    assert gate(result.report, "current_pointer_verified")["status"] == "failed"
    assert list(installation.layout["backups"].iterdir()) == []
    assert installation.host.containers["blockwart"] is current
    assert not any(
        call[1] in {"build", "stop", "rm", "run"}
        for call in installation.host.calls
        if len(call) > 1
    )
    assert "/safe-control" not in canonical_json_text(result.report)


def test_unmanaged_running_service_is_rejected(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.host.start_container("blockwart", OLD_IMAGE)

    outcome = installation.workflow.apply(expect_current="none")

    assert outcome.report["error"] == "unmanaged_service_state"


def test_unsafe_permissions_and_symlinked_state_are_rejected(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    installation.layout["data"].chmod(0o770)

    outcome = installation.workflow.plan()

    assert outcome.report["error"] == "unsafe_data_directory"

    other = tmp_path / "other-state"
    other.mkdir(mode=0o750)
    installation.layout["state"].symlink_to(other, target_is_directory=True)
    with pytest.raises(ReleaseError) as failure:
        ReleaseWorkflow(installation.spec, runner=installation.host, clock=installation.clock)
    assert failure.value.code == "unsafe_state_root"


def test_hook_receives_only_allowlisted_non_secret_context(tmp_path: Path, release_db) -> None:
    hook = tmp_path / "verify.sh"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")
    installation = Installation(
        tmp_path,
        release_db,
        spec={"hooks": [{"name": "post-verify", "argv": [str(hook), "--check"]}]},
    )
    installation.seed_running_release()

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_SUCCEEDED
    assert outcome.report["hooks"] == [{"name": "post-verify", "status": "passed", "code": None}]
    assert installation.host.hook_contexts == [
        {
            "BLOCKWART_RELEASE_ID": installation.workflow.release_id,
            "BLOCKWART_RELEASE_SOURCE_COMMIT": COMMIT,
            "BLOCKWART_RELEASE_IMAGE_DIGEST": NEW_IMAGE,
            "BLOCKWART_RELEASE_MANIFEST_DIGEST": outcome.report["manifest_digest"],
            "BLOCKWART_RELEASE_SCHEMA_REVISION": SCHEMA_REVISION,
            "BLOCKWART_RELEASE_OUTCOME": "verified",
        }
    ]
    hook_call = [command for command in installation.host.calls if command[0] == str(hook)]
    assert hook_call == [(str(hook), "--check")]


@pytest.mark.parametrize(
    ("behaviour", "code"), [("fail", "hook_failed"), ("timeout", "hook_timeout")]
)
def test_hook_failure_rolls_back_before_the_pointers_move(
    tmp_path: Path, release_db, behaviour: str, code: str
) -> None:
    hook = tmp_path / "verify.sh"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")
    installation = _migrating_installation(
        tmp_path,
        release_db,
        spec={"hooks": [{"name": "post-verify", "argv": [str(hook)], "timeout_seconds": 5}]},
    )
    installation.host.hook_results[str(hook)] = behaviour

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["error"] == code
    assert outcome.report["hooks"] == [{"name": "post-verify", "status": "failed", "code": code}]
    assert installation.host.containers["blockwart"].image == OLD_IMAGE
    assert installation.workflow.store.read_pointer(CURRENT_POINTER).release_id == (
        PREVIOUS_RELEASE_ID
    )


def test_retention_never_removes_the_active_or_rollback_release(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db, spec={"state": {"retention": 2}})
    installation.seed_running_release()
    store = installation.workflow.store
    for index in range(4):
        stale = store.bundle_dir(f"stale-release-{index}")
        stale.mkdir(mode=0o750, parents=True)
        (stale / "manifest.json").write_text("{}", encoding="utf-8")

    report = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID).report

    remaining = {path.name for path in store.releases_dir.iterdir()}
    assert installation.workflow.release_id in remaining
    assert PREVIOUS_RELEASE_ID in remaining
    assert report["retention"]["removed"]
    assert all(name.startswith("stale-release-") for name in report["retention"]["removed"])


def test_image_tag_housekeeping_failure_is_nonfatal(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch,
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()

    def refuse_write(_tags):
        raise OSError("tag storage unavailable")

    monkeypatch.setattr(installation.workflow.store, "write_image_tags", refuse_write)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.outcome == OUTCOME_SUCCEEDED, outcome.report["error"]
    assert gate(outcome.report, "retention_applied")["code"] == "retention_incomplete"
    assert installation.images[f"blockwart:rollback-{PREVIOUS_RELEASE_ID}"].digest == OLD_IMAGE
    assert installation.images[outcome.report["image"]["tag"]].digest == NEW_IMAGE


@pytest.mark.parametrize("failure", ["image", "backups"])
def test_retention_retries_original_managed_tags_after_bundle_deletion(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    installation = Installation(tmp_path, release_db)
    first = installation.seed_running_release().release_id
    host = installation.host
    first_tag = f"blockwart:{first}"
    first_pin = f"second:rollback-{first}"
    host.images[first_tag] = installation.old_image

    def apply(repository: str, previous: str):
        spec = build_spec(
            installation.layout, image={"repository": repository}, state={"retention": 2}
        )
        workflow = ReleaseWorkflow(spec, runner=host, clock=installation.clock)
        outcome = workflow.apply(expect_current=previous)
        assert outcome.outcome == OUTCOME_SUCCEEDED, outcome.report["error"]
        validate(outcome.report, json_schema("report"))
        return outcome.report

    second = apply("second", first)["release_id"]
    third = apply("third", second)["release_id"]
    unrelated = (f"fourth:{first}", f"fourth:rollback-{first}", f"fifth:{first}")
    for tag in unrelated:
        host.images[tag] = installation.old_image
    assert first_tag in host.images and first_pin in host.images

    def refuse_backups(*args, **kwargs):
        raise OSError("backup housekeeping unavailable")

    original = host._container

    def refuse_removal(command):
        if command[1:] == ("image", "rm", first_pin):
            return CommandResult(command, 1, "", "image in use")
        return original(command)

    with monkeypatch.context() as patch:
        if failure == "backups":
            patch.setattr(release_workflow, "prune_managed_backups", refuse_backups)
        else:
            patch.setattr(host, "_container", refuse_removal)
        report = apply("fourth", third)
    assert not installation.workflow.store.bundle_dir(first).exists()
    assert gate(report, "retention_applied")["code"] == "retention_incomplete"
    assert first_pin in host.images
    if failure == "backups":
        assert first_tag in host.images

    fourth = report["release_id"]
    retry = apply("fifth", fourth)
    assert gate(retry, "retention_applied")["status"] == "passed"
    assert first_pin in retry["retention"]["image_references_removed"]
    assert first_tag not in host.images and first_pin not in host.images
    assert f"second:{second}" not in host.images and f"third:rollback-{second}" not in host.images
    for tag in (
        *unrelated, f"third:{third}", f"fourth:rollback-{third}", f"fourth:{fourth}",
        f"fifth:rollback-{fourth}", retry["image"]["tag"],
    ):
        assert tag in host.images


def test_interrupted_bundle_deletion_resumes_before_backup_and_tag_cleanup(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch,
) -> None:
    installation = Installation(tmp_path, release_db, image={"candidate_check_ok": False})
    workflow, host = installation.workflow, installation.host
    failed = workflow.apply(expect_current="none")
    assert gate(failed.report, "candidate_db_check")["status"] == "failed"
    stale_tag = failed.report["image"]["tag"]
    stale_bundle = workflow.store.bundle_dir(workflow.release_id)
    installation.new_image.candidate_check_ok = True
    interrupted = []
    original = shutil.rmtree

    def interrupt_removal(path, *args, **kwargs):
        if (Path(path) / "manifest.sha256").is_file():
            interrupted.append(Path(path))
            raise OSError("transient deletion failure")
        return original(path, *args, **kwargs)

    def apply(repository: str, previous: str):
        installation.clock.advance(1)
        spec = build_spec(
            installation.layout, image={"repository": repository}, state={"retention": 2}
        )
        result = ReleaseWorkflow(spec, runner=host, clock=installation.clock).apply(
            expect_current=previous
        )
        assert result.outcome == OUTCOME_SUCCEEDED, result.report["error"]
        return result.report

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", interrupt_removal)
        second = apply("second", "none")
    assert gate(second, "retention_applied")["code"] == "retention_incomplete"
    assert stale_tag in host.images
    (pending,) = interrupted
    assert (pending / "manifest.sha256").is_file()

    third = apply("third", second["release_id"])
    assert gate(third, "retention_applied")["status"] == "passed"
    assert pending != stale_bundle
    assert not pending.exists() and not stale_bundle.exists()
    assert third["retention"]["backup_directories_removed"]
    assert stale_tag in third["retention"]["image_references_removed"]
    assert stale_tag not in host.images
    for report in (second, third):
        assert workflow.store.verify_bundle(report["release_id"]) == report["manifest_digest"]
        assert report["image"]["tag"] in host.images


def test_report_failure_restores_complete_pointer_pair_with_existing_bundles(
    tmp_path: Path,
    release_db,
) -> None:
    installation = Installation(tmp_path, release_db, spec={"state": {"retention": 2}})
    current = installation.seed_running_release()
    store = installation.workflow.store
    older_id = "bbbbbbbbbbbb-eeeeeeeeeeee"
    artifacts = {
        "build": {"release": older_id},
        "contract": {"release": older_id},
        "source": {"release": older_id},
    }
    manifest = {
        "manifest_version": 1,
        "release_id": older_id,
        "contract_digest": "e" * 64,
        "source": {"commit": "c" * 40, "tree": "e" * 40, "clean": True},
        "image": {
            "repository": "blockwart",
            "tag": f"blockwart:{older_id}",
            "digest": OLD_IMAGE,
            "runtime": "docker",
            "mode": "build",
            "build_revision": "c" * 40,
        },
        "schema": {
            "expected_revision": SCHEMA_REVISION,
            "packaged_revision": SCHEMA_REVISION,
        },
        "artifacts": [
            {"name": name, "sha256": json_artifact_digest(artifacts[name])}
            for name in ("build", "contract", "source")
        ],
    }
    record = store.write_bundle(older_id, manifest=manifest, artifacts=artifacts)
    older = Pointer(
        release_id=older_id,
        generation=1,
        manifest_digest=record.manifest_digest,
        image_digest=OLD_IMAGE,
        source_commit="c" * 40,
        schema_revision=SCHEMA_REVISION,
        runtime_layout_digest=runtime_layout_digest(installation.spec, build_revision="c" * 40),
        updated_at="2026-07-01T00:00:00Z",
    )
    store.write_pointers(current=current, previous=older)
    store.append_history(
        {
            "generation": 1,
            "release_id": older_id,
            "image_digest": OLD_IMAGE,
            "manifest_digest": record.manifest_digest,
            "source_commit": "c" * 40,
            "outcome": OUTCOME_SUCCEEDED,
            "committed_at": older.updated_at,
        }
    )

    def refuse_report(_name: str, _payload: Any) -> str:
        raise ReleaseError("report_storage_failed", gate="completion_report")

    store.write_report = refuse_report  # type: ignore[method-assign]
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)

    assert outcome.outcome == OUTCOME_ROLLED_BACK
    restored_current = store.read_pointer(CURRENT_POINTER)
    restored_previous = store.read_pointer(PREVIOUS_POINTER)
    assert restored_current == current
    assert restored_previous == older
    assert outcome.report["rollback"]["pointers_restored"] is True
    assert outcome.report["pointers"] == {"current": current.summary(), "previous": older.summary()}
    assert restored_current is not None and store.bundle_dir(restored_current.release_id).is_dir()
    assert restored_previous is not None and store.bundle_dir(restored_previous.release_id).is_dir()


def test_staging_identity_failure_allows_retry(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    installation = Installation(tmp_path, release_db)
    workflow = installation.workflow
    store = workflow.store
    staging = store.releases_dir / f".{workflow.release_id}.staging"
    original = Path.lstat
    injected = False

    def fail_identity(path: Path) -> os.stat_result:
        nonlocal injected
        if path == staging and not injected:
            injected = True
            raise OSError("transient staging identity failure")
        return original(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", fail_identity)
        outcome = workflow.apply(expect_current="none")
    assert injected
    assert outcome.report["error"] == "bundle_write_failed"
    assert not staging.exists()
    assert workflow.apply(expect_current="none").outcome == OUTCOME_SUCCEEDED


def test_staging_identity_failure_preserves_empty_replacement(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = Installation(tmp_path, release_db).workflow
    staging = workflow.store.releases_dir / f".{workflow.release_id}.staging"
    original = Path.lstat
    replacement = None

    def swap(path: Path) -> os.stat_result:
        nonlocal replacement
        if path == staging and replacement is None:
            staging.rename(staging.with_suffix(".original"))
            staging.mkdir()
            replacement = original(staging)
            raise OSError("transient staging identity failure")
        return original(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", swap)
        outcome = workflow.apply(expect_current="none")
    assert replacement is not None
    assert gate(outcome.report, "bundle_written")["status"] == "failed"
    assert os.path.samestat(replacement, staging.lstat())


def test_staging_retries_transient_initial_stat(
    tmp_path: Path, release_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    workflow = Installation(tmp_path, release_db).workflow
    staging = workflow.store.releases_dir / f".{workflow.release_id}.staging"
    original = os.stat
    injected = False

    def fail_once(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        nonlocal injected
        if path == staging and not injected and kwargs.get("follow_symlinks") is False:
            injected = True
            raise OSError("transient staging identity failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", fail_once)
    assert workflow.apply(expect_current="none").outcome == OUTCOME_SUCCEEDED
    assert injected
    assert not staging.exists()


def test_legacy_or_ambiguous_environment_fails_before_backup(tmp_path: Path, release_db) -> None:
    installation = Installation(tmp_path, release_db)
    document = spec_document(installation.layout, service={"database_filename": "old.sqlite3"})
    with pytest.raises(ReleaseError, match="postgresql_environment_file_required"):
        parse_spec(document)
    for value in ("sqlite:///old.sqlite3", "", "postgresql://example.invalid/"):
        installation.layout["env"].write_text(f"BLOCKWART_DATABASE_URL={value}\n")
        result = installation.workflow.apply(expect_current="none")
        assert result.report["error"] == "explicit_postgresql_url_required"
        assert "example.invalid" not in canonical_json_text(result.report)
        assert not installation.host.calls
    assert not list(installation.layout["backups"].iterdir())


def test_empty_database_never_bootstrapped_by_release(tmp_path: Path, pg_url_factory) -> None:
    url = pg_url_factory()
    installation = Installation(tmp_path, url)
    result = installation.workflow.apply(expect_current="none")
    assert result.report["error"] == "database_backup_failed"
    assert "cutover_service_stopped" not in gate_names(result.report)
    assert not list(installation.layout["backups"].iterdir())
    with connect(url) as db:
        assert db.exec_driver_sql("SELECT to_regclass('alembic_version')").scalar_one() is None


@pytest.mark.parametrize("timeout", [True, False])
def test_service_inspection_failure_is_not_first_install(
    tmp_path: Path, release_db, monkeypatch, timeout
) -> None:
    installation = Installation(tmp_path, release_db)
    host = installation.host
    inspect = host._container_inspect

    def fail_inspection(command, arguments):
        if arguments[-1] == "blockwart":
            return CommandResult(command, 1, "", "daemon unavailable", timed_out=timeout)
        return inspect(command, arguments)

    monkeypatch.setattr(host, "_container_inspect", fail_inspection)
    outcome = installation.workflow.apply(expect_current="none")
    assert gate(outcome.report, "current_pointer_verified")["status"] == "failed"
    assert not any(c[1] == "build" for c in host.calls)
    assert "database_backup" not in gate_names(outcome.report)


@pytest.mark.parametrize("seed", [False, True])
def test_service_name_taken_during_rehearsal(tmp_path: Path, release_db, seed) -> None:
    installation = Installation(tmp_path, release_db)
    host = installation.host
    if seed:
        installation.seed_running_release()
    host.candidate_start_side_effect = lambda _: host.start_container("blockwart", OLD_IMAGE)

    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID if seed else "none")
    assert outcome.outcome == OUTCOME_FAILED
    assert gate(outcome.report, "cutover_service_stopped")["status"] == "failed"
    assert "cutover_database_snapshot" not in gate_names(outcome.report)
    assert not any(c[1] == "stop" for c in host.calls)
    assert host.containers["blockwart"].image == OLD_IMAGE


@pytest.mark.parametrize("during", ["stop", "rollback"])
def test_name_reuse_never_removes_another_service(
    tmp_path: Path, release_db, monkeypatch, during
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    host = installation.host
    predecessor = host.containers["blockwart"].container_id
    run = host._container
    other = None

    def replace(command):
        nonlocal other
        result = run(command)
        if other is None and (
            (during == "stop" and command[1] == "stop")
            or (during == "rollback" and command[1] == "exec" and command[-1] == "integrity")
        ):
            host.start_container("blockwart", OLD_IMAGE)
            other = host.containers["blockwart"]
        return result

    if during == "rollback":
        installation.new_image.service_integrity_ok = False
    monkeypatch.setattr(host, "_container", replace)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert other is not None and host.containers.get("blockwart") is other
    assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
    assert not outcome.report["rollback"]["service_contained"]
    assert "rollback_database_restored" not in gate_names(outcome.report)
    if during == "stop":
        assert "cutover_database_snapshot" not in gate_names(outcome.report)
    assert [c[-1] for c in host.calls if c[1] == "stop"] == [predecessor]
    assert not any(
        c[1] == "rm" and c[-1] in ("blockwart", other.container_id) for c in host.calls
    )


@pytest.mark.parametrize("phase", ["cutover", "rollback", "before_contain", "after_contain"])
def test_inconclusive_inspection_stops_release_gate(
    tmp_path: Path, release_db, monkeypatch, phase
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    host = installation.host
    inspect = host._container_inspect
    installation.new_image.service_check_ok = False
    installation.old_image.service_check_ok = False

    def inspect_at_gate(command, arguments):
        if arguments[-1] == "blockwart":
            checks = sum(c[1] == "exec" and c[-1] == "check" for c in host.calls)
            if (
                (phase == "cutover" and host.build_context_entries and checks == 0)
                or (phase == "rollback" and checks == 1)
                or (phase == "before_contain" and checks == 2)
                or (phase == "after_contain" and checks == 2 and "blockwart" not in host.containers)
            ):
                return CommandResult(command, 1, "", "daemon unavailable")
        return inspect(command, arguments)

    monkeypatch.setattr(host, "_container_inspect", inspect_at_gate)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    if phase in {"cutover", "rollback"}:
        assert gate(outcome.report, f"{phase}_service_stopped")["status"] == "failed"
        assert not any(g.startswith(f"{phase}_database") for g in gate_names(outcome.report))
    else:
        assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
        assert not outcome.report["rollback"]["service_contained"]
        assert outcome.report["rollback"]["containment_error"]["gate"] == "rollback_containment"


@pytest.mark.parametrize("phase", ["candidate", "cutover", "rollback", "recover"])
@pytest.mark.parametrize("exit_code", [1, None])
def test_latest_probe_must_succeed(
    tmp_path: Path, release_db, monkeypatch, phase, exit_code
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    host = installation.host
    health = host._health_payload
    if phase == "rollback":
        installation.new_image.service_check_ok = False
    attempts = 0

    def with_probe(container):
        nonlocal attempts
        payload = health(container)
        candidate = "-candidate-" in container.name
        if (
            (phase in {"candidate", "recover"} and candidate)
            or (phase == "cutover" and not candidate and container.image == NEW_IMAGE)
            or (phase == "rollback" and container.image == OLD_IMAGE)
        ):
            attempts += 1
            if phase != "recover" or attempts == 1:
                payload["Log"].insert(0, {"End": "2020-01-01T00:00:00Z", "ExitCode": 0})
                if exit_code is None:
                    del payload["Log"][-1]["ExitCode"]
                else:
                    payload["Log"][-1]["ExitCode"] = exit_code
                    payload["FailingStreak"] = 1
        return payload

    monkeypatch.setattr(host, "_health_payload", with_probe)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    if phase == "recover":
        assert outcome.outcome == OUTCOME_SUCCEEDED and attempts == 2
    else:
        assert gate(outcome.report, f"{phase}_health")["status"] == "failed"
        if phase == "candidate":
            assert "cutover_service_stopped" not in gate_names(outcome.report)


@pytest.mark.parametrize("change", ["exit", "image", "none"])
def test_service_rechecked_after_successful_hook(
    tmp_path: Path, release_db, monkeypatch, change
) -> None:
    hook = tmp_path / "verify.sh"
    hook.write_text("#!/bin/sh\n", encoding="utf-8")
    installation = Installation(
        tmp_path, release_db, spec={"hooks": [{"name": "verify", "argv": [str(hook)]}]}
    )
    installation.seed_running_release()
    host = installation.host
    run_hook = host._hook

    def after_hook(command, context):
        result = run_hook(command, context)
        if change == "exit":
            host.containers["blockwart"].status = "exited"
        if change == "image":
            host.containers["blockwart"].image = OLD_IMAGE
        return result

    monkeypatch.setattr(host, "_hook", after_hook)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    history = installation.workflow.store.read_history()
    successes = [
        item for item in history
        if item["release_id"] == installation.workflow.release_id
        and item["outcome"] == OUTCOME_SUCCEEDED
    ]
    if change == "none":
        assert outcome.outcome == OUTCOME_SUCCEEDED
        assert len(successes) == 1
    else:
        assert outcome.outcome == OUTCOME_ROLLED_BACK
        assert gate(outcome.report, "pointers_committed")["status"] == "failed"
        assert not successes
        assert installation.workflow.store.read_pointer(CURRENT_POINTER).release_id == (
            PREVIOUS_RELEASE_ID
        )


@pytest.mark.parametrize("phase", ["cutover", "rollback"])
@pytest.mark.parametrize("timeout", [False, True])
def test_service_start_failure_after_creation(
    tmp_path: Path, release_db, monkeypatch, phase, timeout
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    host = installation.host
    if phase == "rollback":
        installation.new_image.service_check_ok = False
    run = host._container
    leftover = None

    def fail_after_create(command):
        nonlocal leftover
        result = run(command)
        if command[1] == "start" or (
            command[1:3] == ("run", "--detach") and "blockwart" in command
        ):
            service = host.containers["blockwart"]
            if service.image == (NEW_IMAGE if phase == "cutover" else OLD_IMAGE):
                leftover = service.container_id
                service.status = "running" if timeout else "created"
                return CommandResult(command, 1, "", "start interrupted", timed_out=timeout)
        return result

    monkeypatch.setattr(host, "_container", fail_after_create)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert leftover is not None
    assert gate(outcome.report, f"{phase}_service_started")["status"] == "failed"
    assert any(c[1] == "rm" and c[-1] == leftover for c in host.calls)
    if phase == "cutover":
        assert outcome.outcome == OUTCOME_ROLLED_BACK
        assert host.containers["blockwart"].image == OLD_IMAGE
    else:
        assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
        assert outcome.report["rollback"]["service_contained"]
        assert "blockwart" not in host.containers


@pytest.mark.parametrize("occupied", [False, True])
def test_renamed_start_timeout_contains_only_the_created_id(
    tmp_path: Path, release_db, monkeypatch, occupied
) -> None:
    installation = Installation(tmp_path, release_db)
    installation.seed_running_release()
    host = installation.host
    run = host._container
    created = replacement = None

    def rename_on_start(command):
        nonlocal created, replacement
        result = run(command)
        if command[1] == "start" and created is None:
            created = host.containers.pop("blockwart")
            created.name = "renamed"
            host.containers["renamed"] = created
            if occupied:
                host.start_container("blockwart", OLD_IMAGE)
                replacement = host.containers["blockwart"]
            return CommandResult(command, 124, "", "", timed_out=True)
        return result

    monkeypatch.setattr(host, "_container", rename_on_start)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.outcome == OUTCOME_ROLLBACK_FAILED
    assert "rollback_database_restored" not in gate_names(outcome.report)
    assert created is not None and "renamed" not in host.containers
    assert any(c[1] == "rm" and c[-1] == created.container_id for c in host.calls)
    assert host.containers.get("blockwart") is replacement
    assert outcome.report["rollback"]["service_contained"] is not occupied
    if occupied:
        assert not any(
            c[1] in {"rm", "stop"} and c[-1] in {"blockwart", replacement.container_id}
            for c in host.calls
        )


def test_create_and_start_share_fractional_deadline(
    tmp_path: Path, release_db, monkeypatch
) -> None:
    installation = Installation(tmp_path, release_db, spec={"timeouts": {"cutover_seconds": 1}})
    installation.seed_running_release()
    host = installation.host
    run = host.run
    budgets = []

    def delayed(argv, *, timeout_seconds, context=None):
        result = run(argv, timeout_seconds=timeout_seconds, context=context)
        if not budgets and argv[1] == "create":
            installation.clock.advance(0.8)
        if not budgets and argv[1] == "start":
            budgets.append(timeout_seconds)
            installation.clock.advance(0.7)
        return result

    monkeypatch.setattr(host, "run", delayed)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.outcome == OUTCOME_ROLLED_BACK
    assert outcome.report["rollback"]["triggered_by"]["code"] == "cutover_timeout"
    assert budgets == pytest.approx([0.2])


@pytest.mark.parametrize("late_inspection", [False, True])
def test_health_cannot_pass_after_deadline(
    tmp_path: Path, release_db, monkeypatch, late_inspection
) -> None:
    installation = Installation(
        tmp_path, release_db,
        spec={"timeouts": {"health_seconds": 45, "poll_interval_seconds": 20}},
    )
    installation.seed_running_release()
    installation.new_image.candidate_health = (
        ("starting", None), ("starting", None), ("healthy", "fresh")
    ) if late_inspection else (
        ("starting", None), ("starting", None), ("starting", None), ("healthy", "fresh")
    )
    host = installation.host
    run = host.run
    budgets = []

    def inspect(argv, *, timeout_seconds, context=None):
        result = run(argv, timeout_seconds=timeout_seconds, context=context)
        if "{{json .State.Health}}" in argv:
            budgets.append(timeout_seconds)
            if late_inspection and len(budgets) == 3:
                installation.clock.advance(6)
        return result

    monkeypatch.setattr(host, "run", inspect)
    outcome = installation.workflow.apply(expect_current=PREVIOUS_RELEASE_ID)
    assert outcome.outcome == OUTCOME_FAILED
    assert gate(outcome.report, "candidate_health")["status"] == "failed"
    assert "cutover_service_stopped" not in gate_names(outcome.report)
    assert budgets == pytest.approx([45, 25, 5])


@pytest.mark.parametrize("probe", ["candidate", "published", "health"])
@pytest.mark.parametrize("scenario", ["immediate_failure", "late_success", "at_deadline", "retry"])
def test_probe_deadline_and_retry_budget(tmp_path: Path, release_db, monkeypatch, probe, scenario):
    interval = 0.25 if scenario == "retry" else 60
    installation = Installation(
        tmp_path,
        release_db,
        spec={
            "timeouts": {
                "readiness_seconds": 1,
                "health_seconds": 1,
                "poll_interval_seconds": interval,
            }
        },
    )
    workflow = installation.workflow
    clock = installation.clock
    ready_at = clock.now()
    budgets = []

    def respond(argv, *, timeout_seconds, context=None):
        budgets.append(timeout_seconds)
        if scenario == "immediate_failure" or (scenario == "retry" and len(budgets) == 1):
            if scenario == "retry":
                clock.advance(0.25)
            return CommandResult(tuple(argv), 1, "", "")
        clock.advance({"late_success": 1.1, "at_deadline": 1.0, "retry": 0.125}[scenario])
        if probe == "health":
            payload = {
                "Status": "healthy",
                "Log": [{"ExitCode": 0, "End": clock.now().isoformat()}],
            }
        else:
            payload = {"ok": True, "revision": SCHEMA_REVISION, "build_revision": COMMIT}
        return CommandResult(tuple(argv), 0, json.dumps(payload), "")

    monkeypatch.setattr(installation.host, "run", respond)

    def check():
        if probe == "health":
            workflow._await_health(
                "blockwart",
                gate="cutover_health",
                prefix="cutover",
                timeout_seconds=workflow.spec.timeouts.health_seconds,
                not_before=ready_at,
            )
        else:
            observation = workflow._await_readiness(
                gate="candidate_readiness" if probe == "candidate" else "cutover_readiness",
                candidate_container="candidate" if probe == "candidate" else None,
                prefix="candidate" if probe == "candidate" else "cutover",
                timeout_seconds=workflow.spec.timeouts.readiness_seconds,
                expected_revision=SCHEMA_REVISION,
                expected_build_revision=COMMIT,
            )
            assert observation.revision == SCHEMA_REVISION
            assert observation.build_revision == COMMIT

    if scenario == "retry":
        check()
        assert budgets == pytest.approx([1.0, 0.5])
        assert clock.slept == [0.25]
    else:
        with pytest.raises(ReleaseError, match="timeout|health_unavailable"):
            check()
        assert clock.slept == ([1.0] if scenario == "immediate_failure" else [])
        assert budgets == [1.0]
