"""Finite PR profiles. No globs, user-provided pytest arguments or test exclusions."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

GUIDES = frozenset(
    {
        "docs/activity-feed.md",
        "docs/attention.md",
        "docs/decisions.md",
        "docs/graph-explorer.md",
        "docs/graph-queries.md",
        "docs/graph-relationships.md",
        "docs/internationalization.md",
        "docs/object-comments.md",
        "docs/projects.md",
        "docs/project-workspace.md",
        "docs/project-management.md",
        "docs/project-research.md",
        "docs/project-experiments.md",
        "docs/project-research-links.md",
        "docs/research-journeys.md",
        "docs/runbooks.md",
        "docs/network-paths.md",
    }
)
CLIENT = frozenset(
    {
        "docs/agent-skill.md",
        "docs/mcp-tool-assessment.md",
        "docs/mcp-workflow-comparison.md",
        "examples/agent-skill/blockwart/SKILL.md",
        "examples/agent-skill/blockwart/references/graph-and-research.md",
        "examples/mcp/client-selection.json",
        "tests/test_mcp_client_selection.py",
    }
)
PRESENTATION = frozenset(
    {
        "src/blockwart/ui/static/app.css",
        "src/blockwart/ui/static/explorer.css",
        "src/blockwart/ui/locales/de.json",
        "src/blockwart/ui/locales/en.json",
    }
)
GRAPH = frozenset(
    {
        "src/blockwart/ui/static/graph.css",
        "src/blockwart/ui/static/graph.js",
        "src/blockwart/ui/templates/graph_explorer.html",
        "src/blockwart/ui/templates/_impact.html",
        "src/blockwart/ui/templates/project_context.html",
    }
)
UI_TESTS = (
    "stylesheet_cache",
    "personalized_html_cache",
    "settings_html_cache",
    "ui",
    "kind_registry_parity",
    "ui_auth_source",
)
TESTS = {
    "client": (
        "mcp_client_selection",
        "mcp_agent_workflows",
        "mcp_manifest_contract",
        "project_agent_instructions",
    ),
    "presentation": UI_TESTS + ("graph_explorer", "impact_ui", "project_context"),
    "graph": UI_TESTS
    + (
        "graph_explorer",
        "impact_ui",
        "project_context",
        "graph_walk",
        "graph_query_limits",
        "graph_clients",
        "mcp_graph_query",
    ),
}


def profile(paths: set[str], *, added: set[str]) -> str:
    """Only existing regular files, except introductions of named client examples."""
    if not paths or not added <= CLIENT:
        return ""
    if paths <= GUIDES:
        return "guides"
    if paths <= CLIENT:
        return "client"
    if paths <= PRESENTATION:
        return "presentation"
    if paths & GRAPH and paths <= GRAPH | PRESENTATION | {
        "docs/graph-explorer.md",
        "docs/graph-queries.md",
    }:
        return "graph"
    return ""


def check_guides(names: frozenset[str]) -> None:
    from check_docs import check_document

    for name in sorted(names):
        if name.endswith(".md") and (errors := check_document(Path.cwd(), name)):
            raise SystemExit("\n".join(errors))


def check_translations() -> None:
    from string import Formatter

    from blockwart.ui.i18n import (
        DEFAULT_LOCALE,
        load_catalog,
        supported_locales,
        validate_locale_catalogs,
    )

    validate_locale_catalogs()
    formatter = Formatter()

    def fields(message: str) -> set[str]:
        return {key for _, key, _, _ in formatter.parse(message) if key is not None}

    default = load_catalog(DEFAULT_LOCALE)
    for locale in supported_locales():
        for key, message in load_catalog(locale).items():
            if fields(message) != fields(default[key]):
                raise SystemExit(f"Translation field mismatch: {locale}/{key}")


def run(name: str) -> None:
    if name == "guides":
        check_guides(GUIDES)
        return
    if name not in TESTS:
        raise SystemExit("Unknown focused profile")
    check_guides(CLIENT if name == "client" else GUIDES)
    if name != "client":
        check_translations()
    import pytest
    from check_evidence import Inventory, _check_reports

    os.environ.pop("PYTEST_ADDOPTS", None)
    if not os.environ.get("BLOCKWART_TEST_PG_URL"):
        raise SystemExit("Missing disposable PostgreSQL test service")
    args = ["-o", "addopts=", *(f"tests/test_{module}.py" for module in TESTS[name])]
    inventory = Inventory()
    if pytest.main(["--collect-only", "-qq", *args], plugins=[inventory]) or not inventory.cases:
        raise SystemExit("Incomplete focused collection")
    modules = {address.split(".")[1] for address, _ in inventory.cases}
    if modules != {f"test_{module}" for module in TESTS[name]}:
        raise SystemExit("Missing or unexpected focused test module")
    with tempfile.TemporaryDirectory() as work:
        report = str(Path(work) / "focused.xml")
        subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-ra", f"--junitxml={report}", *args],
            check=True,
        )
        _check_reports([report], inventory.cases)
    print(f"Focused proof: {name}, {len(inventory.cases)} cases (not full coverage)")


if __name__ == "__main__":
    run(sys.argv[1])
