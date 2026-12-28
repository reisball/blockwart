"""Exercise the real stable-gate shell and required-job wiring."""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def workflow() -> dict:
    return yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())


def test_workflow_parity_and_proof_wiring() -> None:
    assert (ROOT / ".github/workflows/ci.yml").read_bytes() == (
        ROOT / ".gitea/workflows/ci.yml"
    ).read_bytes()
    config = workflow()
    # PyYAML's YAML 1.1 loader treats the Actions "on" key as boolean True.
    triggers = config.get("on", config.get(True))
    assert triggers == {"pull_request": None, "push": {"branches": ["main"]}}
    assert config["permissions"] == {"contents": "read"}
    jobs = config["jobs"]
    assert set(jobs) == {"classify", "docs", "full", "merge", "verify"}
    assert jobs["classify"]["steps"][0]["with"]["fetch-depth"] == 0
    assert jobs["classify"]["outputs"] == {
        "mode": "${{ steps.changes.outputs.mode }}",
        "run_export": "${{ steps.changes.outputs.run_export }}",
    }
    for name in ("docs", "full"):
        assert jobs[name]["needs"] == "classify"
        assert jobs[name]["if"] == f"needs.classify.outputs.mode == '{name}'"
    merge = jobs["merge"]
    assert merge["needs"] == "classify"
    assert merge["if"] == (
        "needs.classify.outputs.mode == 'merge' && github.event_name == 'push' "
        "&& github.ref == 'refs/heads/main'"
    )
    assert "services" not in merge
    export = merge["steps"][-1]
    assert export["if"] == "needs.classify.outputs.run_export != 'false'"
    assert "check_evidence.py --exporter-only" in export["run"]
    assert "services" not in jobs["docs"]
    service = jobs["full"]["services"]["postgres"]
    assert service["image"] == "postgres:17"
    assert service["ports"] == ["5432:5432"]
    assert jobs["full"]["env"]["BLOCKWART_TEST_PG_URL"] == (
        "postgresql+psycopg2://blockwart:blockwart@127.0.0.1:5432/blockwart"
    )
    assert jobs["full"]["timeout-minutes"] == 60
    commands = "\n".join(step.get("run", "") for step in jobs["docs"]["steps"])
    assert "check_docs.py" in commands
    assert "unittest discover -s tests/ci" in commands
    assert "cmp .gitea/workflows/ci.yml .github/workflows/ci.yml" in commands
    for heavyweight in ("pip install", "pytest", "docker", "package-smoke", "container-smoke"):
        assert heavyweight not in commands
    steps = jobs["full"]["steps"]
    proof = next(step for step in steps if "bash scripts/ci/run-tests.sh" in step.get("run", ""))
    assert proof["env"]["RUN_EXPORT"] == "${{ needs.classify.outputs.run_export }}"
    full = "\n".join(step.get("run", "") for step in steps)
    launch = full.index("bash scripts/ci/run-tests.sh")
    assert full.index("update_openapi_contract.py --check") < launch
    assert full.index("node tests/test_create_field_order.js") < launch
    assert 'BLOCKWART_DATABASE_URL="$BLOCKWART_TEST_PG_URL"' in proof["run"]
    setup = full.index('pg_bin=$(./scripts/ci/pg-client.sh --provision)')
    assert setup < full.index('export PATH="$pg_bin:$PATH"') < launch
    assert "BLOCKWART_CI_PG_WORKDIR" not in full
    assert "ln -s" not in proof["run"]
    assert launch < full.index("./scripts/ci/package-smoke.sh")
    assert launch < full.index("./scripts/ci/container-smoke.sh")
    assert '--export-bao "$proof/bao"' in proof["run"]
    assert 'BLOCKWART_TEST_BAO_BINARY="$proof/bao"' in proof["run"]
    marker = steps[-1]
    assert marker["if"] == "github.event_name == 'pull_request'"
    assert marker["name"] == (
        "PR proof #${{ github.event.number }} ${{ github.sha }} "
        "export=${{ needs.classify.outputs.run_export }}"
    )
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in marker["run"]
    runner = (ROOT / "scripts/ci/run-tests.sh").read_text()
    assert "check_evidence.py" in runner
    assert 'if [[ "${RUN_EXPORT:-}" == false ]]; then' in runner
    gate = jobs["verify"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == {"classify", "docs", "full", "merge"}
    assert gate["steps"][0]["env"] == {
        "CLASSIFY_RESULT": "${{ needs.classify.result }}",
        "MODE": "${{ needs.classify.outputs.mode }}",
        "DOCS_RESULT": "${{ needs.docs.result }}",
        "FULL_RESULT": "${{ needs.full.result }}",
        "MERGE_RESULT": "${{ needs.merge.result }}",
    }


def test_required_verify_fails_closed_for_every_job_outcome() -> None:
    shell = workflow()["jobs"]["verify"]["steps"][0]["run"]
    outcomes = ("success", "failure", "cancelled", "skipped", "")
    for mode, classifier, docs, full, merge in itertools.product(
        ("docs", "full", "merge", "", "unknown"), outcomes, outcomes, outcomes, outcomes
    ):
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", shell],
            env={
                **os.environ,
                "MODE": mode,
                "CLASSIFY_RESULT": classifier,
                "DOCS_RESULT": docs,
                "FULL_RESULT": full,
                "MERGE_RESULT": merge,
            },
            capture_output=True,
        )
        expected = classifier == "success" and (docs, full, merge) == {
            "docs": ("success", "skipped", "skipped"),
            "full": ("skipped", "success", "skipped"),
            "merge": ("skipped", "skipped", "success"),
        }.get(mode)
        assert (result.returncode == 0) == expected, (mode, classifier, docs, full, merge)


def test_real_prose_only_push_runs_the_actual_lightweight_commands(tmp_path: Path) -> None:
    # Execute the workflow's real shell in a disposable repository. Neither an
    # application install, PostgreSQL nor Docker is needed for this proof.
    inputs = [
        ".github/workflows/ci.yml",
        ".gitea/workflows/ci.yml",
    ]
    inputs += [
        str(path.relative_to(ROOT))
        for directory in ("scripts/ci", "tests/ci")
        for path in (ROOT / directory).glob("*.py")
    ]
    for name in inputs:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, destination)

    # Real eligible prose is deliberately not a full-suite fixture: future valid
    # links or eligible deletions must not make this isolated proof fail.
    (tmp_path / "CONTRIBUTING.md").write_text(
        "# Contributing\n\nRead the [security policy](SECURITY.md).\n"
    )
    (tmp_path / "SECURITY.md").write_text("# Security\n\nSynthetic disclosure guidance.\n")

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True
        ).stdout.strip()

    git("init", "--initial-branch=main")
    git("config", "user.email", "ci@example.invalid")
    git("config", "user.name", "CI fixture")
    git("config", "commit.gpgsign", "false")
    git("add", ".")
    git("commit", "-m", "Synthetic baseline")
    before = git("rev-parse", "HEAD")
    contributing = tmp_path / "CONTRIBUTING.md"
    contributing.write_text(contributing.read_text() + "\nProse-only CI acceptance example.\n")
    git("add", "CONTRIBUTING.md")
    git("commit", "-m", "Synthetic prose-only change")
    after = git("rev-parse", "HEAD")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"before": before, "after": after}))
    output = tmp_path / "output"
    classifier = subprocess.run(
        [sys.executable, str(tmp_path / "scripts/ci/classify_changes.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_OUTPUT": str(output),
        },
    )
    assert classifier.returncode == 0, classifier.stderr
    assert output.read_text() == "mode=docs\nrun_export=true\n"
    docs_command = workflow()["jobs"]["docs"]["steps"][-1]["run"]
    # Make the workflow's `python` resolve to this test's known Python 3.12.
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    (bin_directory / "python").symlink_to(sys.executable)
    proof = subprocess.run(
        ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", docs_command],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{bin_directory}:{os.environ['PATH']}"},
    )
    assert proof.returncode == 0, proof.stdout + proof.stderr
    assert "Audited prose:" in proof.stdout
    assert "test_pr_uses_merge_base_not_push_before_or_last_commit" in proof.stderr
    assert "\nOK\n" in proof.stderr
