"""CI must distinguish executed tests from absent or skipped prerequisites."""

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def verify(tmp_path, cases):
    report = tmp_path / "report.xml"
    report.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci/check_evidence.py"), str(report)],
        capture_output=True, text=True,
    )


def case(module, name, outcome=""):
    return f'<testcase classname="tests.test_{module}" name="{name}">{outcome}</testcase>'


def proof():
    return {
        "postgres": case("postgresql_compat_regressions",
                         "test_postgresql_fresh_migrations_match_model_schema"),
        "node": case("responsibility_ui_320",
                     "test_owner_scope_change_events_preserve_old_grants_and_do_not_leak_csrf"),
        "audit": "".join(case("safe_native_audit", f"test_native_{i}") for i in range(5)),
        "maintenance": "".join(case("safe_maintenance", f"test_real_{i}") for i in range(5)),
    }


def test_full_proof_requires_successful_execution(tmp_path):
    result = verify(tmp_path, "".join(proof().values()))
    assert result.returncode == 0, result.stderr
    assert "PostgreSQL" in result.stdout and "OpenBao" in result.stdout


@pytest.mark.parametrize("missing", ["postgres", "node", "audit", "maintenance"])
def test_missing_group_is_not_a_pass(tmp_path, missing):
    cases = proof()
    del cases[missing]
    result = verify(tmp_path, "".join(cases.values()))
    assert result.returncode != 0
    assert "Missing execution" in result.stderr


def test_skip_outside_the_compatibility_module_is_not_a_pass(tmp_path):
    cases = "".join(proof().values()) + case("ownerless_recovery", "test_pg", "<skipped/>")
    result = verify(tmp_path, cases)
    assert result.returncode != 0
    assert "skipped" in result.stderr
