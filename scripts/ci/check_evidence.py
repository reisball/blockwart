"""Reconcile full-job JUnit reports against an independent pytest collection."""

import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

Case = tuple[str, str]
EXPORTER = "tests.test_gitea_migration_export"
REQUIRED = {
    *(("tests.test_graph_recovery", f"test_forward_recovery[{origin}]")
      for origin in ("clean", "postgresql", "sqlite")),
    ("tests.test_graph_recovery", "test_interrupted_clean_install_leaves_empty_database"),
    ("tests.test_graph_recovery", "test_prepare_import_is_explicit_and_never_converts_legacy"),
    ("tests.test_postgresql_compat_regressions",
     "test_postgresql_fresh_migrations_match_model_schema"),
    ("tests.test_safe_postgresql", "test_pg_conditional_dispatch_has_one_winner"),
    ("tests.test_responsibility_ui_320",
     "test_owner_scope_change_events_preserve_old_grants_and_do_not_leak_csrf"),
    ("tests.test_safe_native_audit", "test_native_expiry_relogin_and_revocation"),
    ("tests.test_safe_native_audit", "test_native_audit_fault_leaves_catalog_and_login_usable"),
    ("tests.test_safe_native_audit", "test_native_lost_response_is_joinable_and_reconciled"),
    *(("tests.test_safe_native_audit",
       f"test_native_presend_failures_retain_retryable_intent[{variant}]")
      for variant in ("login", "source")),
    ("tests.test_safe_maintenance",
     "test_real_fresh_maintenance_survives_root_revocation_restart_and_expiry"),
    *(("tests.test_safe_maintenance",
       f"test_real_interrupted_maintenance_bootstrap_resumes_same_credentials[{variant}]")
      for variant in ("planned", "custom-secret-response", "verified", "root-revoked")),
}


class Inventory:
    def __init__(self) -> None:
        self.cases: set[Case] = set()
        self.skipped: list[str] = []

    def collect(self, args: list[str]) -> None:
        code = pytest.main(["--collect-only", "-qq", "-o", "addopts=", *args], plugins=[self])
        if self.skipped:
            raise SystemExit("Skipped collection: " + ", ".join(self.skipped))
        if code:
            raise SystemExit("Incomplete test collection")

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        # Skipped collectors contribute no items, so JUnit cannot catch them later.
        if report.skipped:
            self.skipped.append(report.nodeid)

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        for item in session.items:
            # Convert only the path and class names. Parameters may contain "::".
            address, bracket, params = item.nodeid.partition("[")
            path, *classes, name = address.split("::")
            module = path.removesuffix(".py").replace("/", ".")
            case = (".".join([module, *classes]), name + bracket + params)
            if case in self.cases:
                raise SystemExit(f"Duplicate collection: {case}")
            self.cases.add(case)


def check(reports: list[str], collected: set[Case], *, run_export: bool) -> None:
    expected = collected | REQUIRED
    exporter = {case for case in collected if case[0] == EXPORTER}
    if run_export and not exporter:
        raise SystemExit("Missing execution: Gitea exporter not collected")
    if not run_export:
        expected -= exporter

    _check_reports(reports, expected)
    print(f"Full proof: {len(expected)} distinct tests including PostgreSQL, Node and OpenBao")


def _check_reports(reports: list[str], expected: set[Case]) -> None:
    passed: set[Case] = set()
    for report in reports:
        for case in ET.parse(Path(report)).iter("testcase"):
            identity = (case.attrib["classname"], case.attrib["name"])
            for outcome in ("skipped", "failure", "error"):
                if case.find(outcome) is not None:
                    raise SystemExit(f"Full proof {outcome}: {identity}")
            if identity in passed:
                raise SystemExit(f"Duplicate execution: {identity}")
            passed.add(identity)
    if missing := expected - passed:
        raise SystemExit(f"Missing execution: {len(missing)} cases, e.g. {min(missing)}")
    if extra := passed - expected:
        raise SystemExit(f"Unexpected execution: {min(extra)}")



def main(reports: list[str]) -> None:
    # Do not inherit a subset selection from the test process.
    os.environ.pop("PYTEST_ADDOPTS", None)
    inventory = Inventory()
    inventory.collect(["tests"])
    check(reports, inventory.cases, run_export=os.environ.get("RUN_EXPORT") != "false")


def exporter_only() -> None:
    """Complete an otherwise full proof from an exporter-unrelated pull request."""
    os.environ.pop("PYTEST_ADDOPTS", None)
    inventory = Inventory()
    with tempfile.TemporaryDirectory() as directory:
        report = str(Path(directory) / "exporter.xml")
        if pytest.main(
            ["-q", "-o", "addopts=", "--junitxml", report, "tests/test_gitea_migration_export.py"],
            plugins=[inventory],
        ):
            raise SystemExit("Exporter test run failed")
        if not inventory.cases or any(module != EXPORTER for module, _ in inventory.cases):
            raise SystemExit("Expected standalone exporter tests")
        _check_reports([report], inventory.cases)


if __name__ == "__main__":
    if sys.argv[1:] == ["--exporter-only"]:
        exporter_only()
    else:
        main(sys.argv[1:])
