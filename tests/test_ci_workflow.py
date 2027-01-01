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


def test_workflow_proof_wiring() -> None:
    config = workflow()
    # PyYAML's YAML 1.1 loader treats the Actions "on" key as boolean True.
    triggers = config.get("on", config.get(True))
    assert triggers == {
        "pull_request": None,
        "push": {"branches": ["main"]},
        "schedule": [{"cron": "23 2 * * *"}],
        "workflow_dispatch": None,
    }
    assert config["concurrency"] == {
        "group": (
            "blockwart-ci-${{ github.event_name }}-"
            "${{ github.event.pull_request.number || github.run_id }}"
        ),
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
    assert config["permissions"] == {"contents": "read"}
    jobs = config["jobs"]
    assert set(jobs) == {"classify", "docs", "focused", "regression", "full", "merge", "verify"}
    assert jobs["classify"]["steps"][0]["with"]["fetch-depth"] == 0
    assert jobs["classify"]["outputs"] == {
        "mode": "${{ steps.changes.outputs.mode }}",
        "profile": "${{ steps.changes.outputs.profile }}",
        "inventory": "${{ steps.plan.outputs.inventory }}",
    }
    plan = jobs["classify"]["steps"][-1]
    assert plan["id"] == "plan"
    assert plan["if"] == "steps.changes.outputs.mode == 'full'"
    assert "python scripts/ci/regression.py plan" in plan["run"]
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
    confirm = merge["steps"][-1]["run"]
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in confirm
    assert "unittest discover -s tests/ci" in confirm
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
    for heavyweight in ("pip install", "pytest", "docker", "package-smoke", "container-smoke"):
        assert heavyweight not in commands
    steps = jobs["full"]["steps"]
    for name in ("focused", "regression"):
        assert jobs[name]["needs"] == "classify"
        assert jobs[name]["services"] == jobs["full"]["services"]
        assert jobs[name]["env"] == jobs["full"]["env"]
    focused = jobs["focused"]
    assert (
        focused["if"]
        == "needs.classify.outputs.mode == 'focused' && github.event_name == 'pull_request'"
    )
    exercise, receipt = focused["steps"][-2:]
    assert exercise["env"]["PROFILE"] == "${{ needs.classify.outputs.profile }}"
    assert 'python scripts/ci/focus.py "$PROFILE"' in exercise["run"]
    assert receipt["name"] == (
        "Focused proof #${{ github.event.number }} ${{ github.sha }} "
        "profile=${{ needs.classify.outputs.profile }}"
    )
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in receipt["run"]
    regression = jobs["regression"]
    assert regression["if"] == jobs["full"]["if"]
    assert regression["timeout-minutes"] == 60
    assert regression["strategy"] == {"fail-fast": False, "matrix": {"part": [0, 1, 2, 3]}}
    assert regression["outputs"] == {
        f"part{i}": "${{ steps.proof.outputs.part" + str(i) + " }}" for i in range(4)
    }
    proof = regression["steps"][-1]
    assert proof["id"] == "proof"
    assert proof["env"] == {
        "EXPECTED_INVENTORY": "${{ needs.classify.outputs.inventory }}",
        "PART": "${{ matrix.part }}",
    }
    script = proof["run"]
    launch = script.index('python scripts/ci/regression.py run "$PART"')
    assert script.index('test "$(git rev-parse HEAD)" = "$GITHUB_SHA"') < launch
    assert 'BLOCKWART_DATABASE_URL="$BLOCKWART_TEST_PG_URL"' in script
    setup = script.index("pg_bin=$(./scripts/ci/pg-client.sh --provision)")
    assert setup < script.index('export PATH="$pg_bin:$PATH"') < launch
    assert "ln -s" not in script
    assert script.index('if [ "$PART" = 0 ]') < script.index('--export-bao "$proof/bao"')
    assert script.index('BLOCKWART_TEST_BAO_BINARY="$proof/bao"') < script.index("fi\n") < launch
    assert launch < script.index('echo "part$PART=passed" >> "$GITHUB_OUTPUT"')
    full = "\n".join(step.get("run", "") for step in steps)
    assert "BLOCKWART_CI_PG_WORKDIR" not in full + script
    assert "actionlint .github/workflows/ci.yml" in full
    package = full.index("./scripts/ci/package-smoke.sh")
    assert full.index("update_openapi_contract.py --check") < package
    assert full.index("node tests/test_create_field_order.js") < package
    assert package < full.index("docker build") < full.index("./scripts/ci/container-smoke.sh")
    marker = steps[-1]
    assert marker["if"] == "github.event_name == 'pull_request'"
    assert marker["name"] == "PR proof #${{ github.event.number }} ${{ github.sha }}"
    assert 'test "$(git rev-parse HEAD)" = "$GITHUB_SHA"' in marker["run"]
    runner = (ROOT / "scripts/ci/run-tests.sh").read_text()
    assert "check_evidence.py" in runner
    gate = jobs["verify"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == {"classify", "docs", "full", "merge", "focused", "regression"}
    assert gate["steps"][0]["env"] == {
        "CLASSIFY_RESULT": "${{ needs.classify.result }}",
        "MODE": "${{ needs.classify.outputs.mode }}",
        "DOCS_RESULT": "${{ needs.docs.result }}",
        "FULL_RESULT": "${{ needs.full.result }}",
        "MERGE_RESULT": "${{ needs.merge.result }}",
        "FOCUSED_RESULT": "${{ needs.focused.result }}",
        "REGRESSION_RESULT": "${{ needs.regression.result }}",
        "PARTS": ":".join("${{ needs.regression.outputs.part" + str(i) + " }}" for i in range(4)),
    }


def test_project_context_profile_collects_both_record_round_trips(monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(ROOT / "scripts/ci"))
    from focus import TESTS, profile

    selected = profile({"src/blockwart/ui/templates/project_context.html"}, added=set())
    assert selected == "graph"
    cases = subprocess.check_output(
        [
            sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts=",
            *(f"tests/test_{module}.py" for module in TESTS[selected]),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTEST_ADDOPTS": ""},
        text=True,
        timeout=60,
    ).splitlines()
    case = "tests/test_project_work_authority.py::test_same_project_round_trip_and_decisions"
    for language in ("en", "de"):
        assert any(node.startswith(f"{case}[{language}-") for node in cases)


def test_required_verify_fails_closed_for_every_job_outcome() -> None:
    shell = workflow()["jobs"]["verify"]["steps"][0]["run"]
    outcomes = ("success", "failure", "cancelled", "skipped", "")
    # Batch the actual shell in a loop, rather than starting 93,750 processes.
    # A non-whitespace delimiter preserves missing results, including the mode.
    expected = {
        "docs": ("success", "skipped", "skipped", "skipped", "skipped"),
        "full": ("skipped", "skipped", "skipped", "success", "success"),
        "merge": ("skipped", "success", "skipped", "skipped", "skipped"),
        "focused": ("skipped", "skipped", "success", "skipped", "skipped"),
    }
    cases = []
    parts = ["passed"] * 4
    for mode in (*expected, "", "unknown"):
        for classifier, *jobs in itertools.product(outcomes, repeat=6):
            success = classifier == "success" and tuple(jobs) == expected.get(mode)
            cases.append("|".join((mode, classifier, *jobs, ":".join(parts), str(int(success)))))
    for index in range(4):
        for fault in ("", "failed", "skipped", "cancelled"):
            incomplete = parts.copy()
            incomplete[index] = fault
            cases.append(
                "|".join(("full", "success", *expected["full"], ":".join(incomplete), "0"))
            )
    wrapper = r"""
    checked=0
    while IFS='|' read -r MODE CLASSIFY_RESULT DOCS_RESULT MERGE_RESULT \
        FOCUSED_RESULT FULL_RESULT REGRESSION_RESULT PARTS expected; do
        if gate; then ok=1; else ok=0; fi
        if [ "$ok" != "$expected" ]; then
            echo "Incorrect decision on case $checked: $MODE $CLASSIFY_RESULT $PARTS" >&2
            exit 2
        fi
        checked=$((checked+1))
    done
    echo "$checked"
    """
    result = subprocess.run(
        [
            "bash",
            "--noprofile",
            "--norc",
            "-e",
            "-o",
            "pipefail",
            "-c",
            "gate() {\n" + shell + "\n}\n" + wrapper,
        ],
        input="\n".join(cases) + "\n",
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == str(len(cases)) == "93766"


def test_real_prose_only_push_runs_the_actual_lightweight_commands(tmp_path: Path) -> None:
    # Execute the workflow's real shell in a disposable repository. Neither an
    # application install, PostgreSQL nor Docker is needed for this proof.
    inputs = [".github/workflows/ci.yml"]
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


def test_shared_controls_are_mandatory_for_ui_changes() -> None:
    jobs = workflow()["jobs"]
    script = "scripts/ci/browser-controls.sh"
    for job in ("focused", "full"):
        checks = [s for s in jobs[job]["steps"] if s.get("run") == f"bash {script}"]
        assert len(checks) == 1
        check = checks[0]
        assert not check.get("continue-on-error")
        suites = "tests/test_ui_shared_layout.py tests/browser/inventory.py"
        assert suites in (ROOT / script).read_text()
        assert check.get("if") == (
            "needs.classify.outputs.profile == 'presentation' || "
            "needs.classify.outputs.profile == 'graph'"
            if job == "focused" else None
        )
