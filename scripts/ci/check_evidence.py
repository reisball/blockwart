"""Check pytest's JUnit output for mandatory full-job execution evidence."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def main(reports: list[str]) -> None:
    passed: set[tuple[str, str]] = set()
    for report in reports:
        for case in ET.parse(Path(report)).iter("testcase"):
            module = case.attrib["classname"].split(".")[-1]
            name = case.attrib["name"]
            for outcome in ("skipped", "failure", "error"):
                if case.find(outcome) is not None:
                    raise SystemExit(f"Full proof {outcome}: {module}::{name}")
            passed.add((module, name))

    # A green process (even with zero skips) is not evidence if a module was
    # excluded. Use a real migration, not the dialect-only compilation test.
    required = (
        ("PostgreSQL", "test_postgresql_compat_regressions",
         "test_postgresql_fresh_migrations_match_model_schema", 1),
        ("Node", "test_responsibility_ui_320",
         "test_owner_scope_change_events_preserve_old_grants_and_do_not_leak_csrf", 1),
        ("OpenBao audit", "test_safe_native_audit", "test_native_", 5),
        ("OpenBao maintenance", "test_safe_maintenance", "test_real_", 5),
    )
    for label, module, prefix, minimum in required:
        count = sum(m == module and n.startswith(prefix) for m, n in passed)
        if count < minimum:
            raise SystemExit(f"Missing execution: {label} ({count}/{minimum})")
        print(f"{label}: {count} required checks observed")
    print(f"Full proof: {len(passed)} distinct tests, no skips")


if __name__ == "__main__":
    main(sys.argv[1:])
