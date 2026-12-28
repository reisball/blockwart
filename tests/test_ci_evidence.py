"""CI must distinguish executed tests from absent or skipped prerequisites."""

import runpy
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

checker = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ci/check_evidence.py"))
check = checker["check"]
EXPORTER = checker["EXPORTER"]
REQUIRED = checker["REQUIRED"]

EXPORT = (EXPORTER, "test_export")
PG = ("tests.test_safe_postgresql", "test_network_gap_releases_locks_and_rechecks_policy[True-ui]")
PROOF = REQUIRED | {EXPORT, PG}


def report(path, cases, outcome=None):
    suite = ET.Element("testsuite")
    for module, name in cases:
        child = ET.SubElement(suite, "testcase", classname=module, name=name)
        if outcome:
            ET.SubElement(child, outcome)
    ET.ElementTree(suite).write(path)
    return str(path)


def test_full_proof_requires_successful_execution(tmp_path, capsys):
    reports = [report(tmp_path / "one.xml", REQUIRED), report(tmp_path / "two.xml", {EXPORT, PG})]
    check(reports, PROOF, run_export=True)
    output = capsys.readouterr().out
    assert "PostgreSQL" in output and "OpenBao" in output
    with pytest.raises(SystemExit, match="Duplicate execution"):
        check(reports + reports, PROOF, run_export=True)


@pytest.mark.parametrize("missing", sorted(PROOF))
def test_missing_group_is_not_a_pass(tmp_path, missing):
    # Replacing a parameter with a similar name must not satisfy the proof.
    replacement = (missing[0], missing[1] + "_other")
    cases = (PROOF - {missing}) | {replacement}
    with pytest.raises(SystemExit, match="Missing execution"):
        check([report(tmp_path / "report.xml", cases)], PROOF, run_export=True)


def test_missing_backend_or_exporter_module_is_not_a_pass(tmp_path):
    for module in ("tests.test_safe_postgresql", "tests.test_graph_recovery", EXPORTER):
        cases = {case for case in PROOF if case[0] != module}
        with pytest.raises(SystemExit, match="Missing execution"):
            check([report(tmp_path / "report.xml", cases)], cases, run_export=True)


def test_only_explicit_exporter_exclusion_allows_omission(tmp_path):
    reports = [report(tmp_path / "report.xml", PROOF - {EXPORT})]
    check(reports, PROOF, run_export=False)
    with pytest.raises(SystemExit, match="Missing execution"):
        check(reports, PROOF, run_export=True)


@pytest.mark.parametrize("outcome", ["skipped", "failure", "error"])
def test_skip_outside_the_compatibility_module_is_not_a_pass(tmp_path, outcome):
    reports = [
        report(tmp_path / "one.xml", PROOF),
        report(tmp_path / "two.xml", {("tests.test_ownerless_recovery", "test_pg")}, outcome),
    ]
    with pytest.raises(SystemExit, match=outcome):
        check(reports, PROOF, run_export=True)
