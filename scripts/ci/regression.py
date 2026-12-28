"""Plan and prove one of four disjoint full-regression partitions."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

import pytest
from check_evidence import EXPORTER, REQUIRED, Case, Inventory, _check_reports

GROUPS = 4
OPENBAO = {"tests/test_safe_maintenance.py", "tests/test_safe_native_audit.py"}
EXPORT_FILE = EXPORTER.replace(".", "/") + ".py"
type Lane = dict[str, list[Case]]
type Partition = tuple[Lane, Lane]


class Suite(Inventory):
    def pytest_collection_finish(self, session: pytest.Session) -> None:
        super().pytest_collection_finish(session)
        self.weights: Counter[str] = Counter()
        for item in session.items:
            path = item.nodeid.partition("::")[0]
            # Rough scheduling units, not timing evidence. Count database setup
            # in addition to the test itself; never depend on runner-local timings.
            database = {"pg_template_name", "pg_url_factory"}.intersection(item.fixturenames)
            self.weights[path] += 1 + bool(database)


def partition(suite: Suite, run_export: bool) -> list[Partition]:
    paths = set(suite.weights)
    listed = Path("scripts/ci/parallel-tests.txt").read_text().splitlines()
    selected = set(listed)
    if len(listed) != len(selected) or selected - paths or selected & (OPENBAO | {EXPORT_FILE}):
        raise SystemExit("Invalid parallel-tests.txt: duplicate, absent or reserved module")

    expected = suite.cases | REQUIRED
    exporter = {case for case in suite.cases if case[0] == EXPORTER}
    if run_export and not exporter:
        raise SystemExit("Missing execution: Gitea exporter not collected")
    if not run_export:
        paths.discard(EXPORT_FILE)
        expected -= exporter

    # Place the native backend first, then assign largest modules to the
    # lightest group independently in each lane. Unlisted files stay in rest.
    plan: list[Partition] = [({}, {}) for _ in range(GROUPS)]
    remaining = expected.copy()
    for lane, files in enumerate((selected, paths - selected)):
        loads = [0] * GROUPS
        for path in sorted(files, key=lambda p: (p not in OPENBAO, -suite.weights[p], p)):
            index = 0 if path in OPENBAO else min(range(GROUPS), key=loads.__getitem__)
            loads[index] += suite.weights[path]
            prefix = path.removesuffix(".py").replace("/", ".") + "."
            cases = sorted(case for case in suite.cases if (case[0] + ".").startswith(prefix))
            if not cases or not remaining.issuperset(cases):
                raise SystemExit(f"Empty or overlapping module: {path}")
            remaining.difference_update(cases)
            plan[index][lane][path] = cases
    if remaining:
        raise SystemExit(f"Missing collection: {min(remaining)}")
    if any(not lane for group in plan for lane in group):
        raise SystemExit("Empty regression lane")
    return plan


def run(group: Partition, directory: Path) -> None:
    reports: list[str] = []
    with ExitStack() as stack:
        workers = []
        for label, lane in zip(("selected", "rest"), group, strict=True):
            report = str(directory / f"{label}.xml")
            reports.append(report)
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-ra",
                "-o",
                "addopts=",
                f"--basetemp={directory / label}",
                "-o",
                f"cache_dir={directory / ('cache-' + label)}",
                f"--junitxml={report}",
                *sorted(lane),
            ]
            workers.append(stack.enter_context(subprocess.Popen(command)))
        codes = [worker.wait() for worker in workers]
    print(f"pytest exit codes: selected={codes[0]} rest={codes[1]}")
    if any(codes):
        raise SystemExit("Regression worker failed")
    expected = {case for lane in group for cases in lane.values() for case in cases}
    _check_reports(reports, expected)
    print(f"Partition proof: {len(expected)} distinct tests passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan")
    commands.add_parser("run").add_argument("group", choices=list(map(str, range(GROUPS))))
    args = parser.parse_args()
    export = os.environ.get("RUN_EXPORT")
    if export not in {"true", "false"}:
        raise SystemExit("RUN_EXPORT must be true or false")

    os.environ.pop("PYTEST_ADDOPTS", None)
    suite = Suite()
    collect = ["--collect-only", "-qq", "-o", "addopts=", "-p", "no:cacheprovider", "tests"]
    if pytest.main(collect, plugins=[suite]):
        raise SystemExit("Incomplete test collection")
    plan = partition(suite, export == "true")
    # Bind the complete inventory (including omitted exporter cases), policy,
    # lane and group membership. Collection order must not affect identity.
    manifest = json.dumps([export, sorted(suite.cases), plan], sort_keys=True)
    digest = hashlib.sha256(manifest.encode()).hexdigest()
    totals = [sum(len(cases) for lane in group for cases in lane.values()) for group in plan]
    print(f"Collected {len(suite.cases)}, planned {sum(totals)}: {totals}", flush=True)
    if args.command == "plan":
        print(f"inventory={digest}")
        if output := os.environ.get("GITHUB_OUTPUT"):
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"inventory={digest}", file=stream)
        return
    if digest != os.environ.get("EXPECTED_INVENTORY"):
        raise SystemExit("EXPECTED_INVENTORY does not match the regression plan")
    if not os.environ.get("BLOCKWART_TEST_PG_URL"):
        raise SystemExit("Set BLOCKWART_TEST_PG_URL to an explicit disposable PostgreSQL test URL")
    with tempfile.TemporaryDirectory() as directory:
        run(plan[int(args.group)], Path(directory))


if __name__ == "__main__":
    main()
