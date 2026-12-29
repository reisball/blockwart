"""Exercise profile selection and exact host evidence without a network or packages."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ci"))

import merge_proof  # noqa: E402
from classify_changes import classify  # noqa: E402
from focus import CLIENT, GRAPH, PRESENTATION, TESTS  # noqa: E402

CONTRACT_FILES = {
    "docs/runbooks.md",
    "src/blockwart/ui/locales/de.json",
    "src/blockwart/ui/locales/en.json",
}
GUIDE = "docs/graph-explorer.md"
CSS = "src/blockwart/ui/static/app.css"
GRAPH_TEMPLATE = "src/blockwart/ui/templates/graph_explorer.html"


class FocusedProof(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, *args], text=True).strip()

    def change(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text((path.read_text() if path.exists() else "") + "change\n")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "ci@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        for path in (
            GRAPH
            | PRESENTATION
            | CONTRACT_FILES
            | {
                GUIDE,
                "docs/agent-skill.md",
                "docs/mcp-tool-assessment.md",
                "examples/agent-skill/blockwart/SKILL.md",
            }
        ):
            self.change(path)
        self.base = self.commit()

    def result(self, head):
        event = {"pull_request": {"base": {"sha": self.base}, "head": {"sha": head}}}
        return classify(self.root, "pull_request", event)

    def test_client_diff_including_added_examples_and_actual_merge(self):
        for name in CLIENT:
            self.change(name)
        head = self.commit()
        self.assertEqual(self.result(head).profile, "client")
        self.git("checkout", "-q", "--detach", self.base)
        self.git("merge", "--no-ff", "-qm", "preview", head)
        self.assertEqual(self.result(head).mode, "focused")
        self.change("src/blockwart/services/read_access.py")
        self.git("add", ".")
        self.git("commit", "-q", "--amend", "--no-edit")
        self.assertEqual(self.result(head).mode, "full")

    def test_bounded_profiles(self):
        for names, mode, profile in (
            ([GUIDE], "docs", ""),
            (PRESENTATION, "focused", "presentation"),
            (GRAPH | PRESENTATION | {GUIDE}, "focused", "graph"),
        ):
            with self.subTest(profile=profile):
                self.git("reset", "--hard", self.base)
                for name in names:
                    self.change(name)
                head = self.commit()
                result = self.result(head)
                self.assertEqual((result.mode, result.profile), (mode, profile))
                self.assertEqual(classify(self.root, "schedule", {}).mode, "full")
                self.assertEqual(classify(self.root, "workflow_dispatch", {}).mode, "full")
                if profile:
                    self.assertEqual(
                        classify(self.root, "push", {"before": self.base, "after": head}).mode,
                        "full",
                    )

    def test_existing_translation_and_runbook_contracts_need_full(self):
        for name in sorted(CONTRACT_FILES):
            with self.subTest(path=name):
                self.git("reset", "--hard", self.base)
                self.assertTrue((self.root / name).is_file())
                self.change(name)
                head = self.commit()
                push = classify(self.root, "push", {"before": self.base, "after": head})
                self.assertEqual((self.result(head).mode, push.mode), ("full", "full"))

    def test_app_css_includes_instruction_paragraph_contract(self):
        for profile in ("presentation", "graph"):
            with self.subTest(profile=profile):
                self.git("reset", "--hard", self.base)
                self.change(CSS)
                if profile == "graph":
                    self.change(GRAPH_TEMPLATE)
                result = self.result(self.commit())
                self.assertEqual((result.mode, result.profile), ("focused", profile))
                self.assertIn("project_agent_instructions", TESTS[profile])

    def test_project_context_selects_record_round_trip(self):
        self.change("src/blockwart/ui/templates/project_context.html")
        result = self.result(self.commit())
        self.assertEqual((result.mode, result.profile), ("focused", "graph"))
        # Select the complete module, including the English and German round trips.
        self.assertTrue({
            "project_work_authority", "project_context", "graph_explorer", "impact_ui",
            "graph_walk", "graph_query_limits", "graph_clients", "mcp_graph_query",
        }.issubset(TESTS[result.profile]))
        self.change("src/blockwart/ui/templates/_project_navigation.html")
        self.assertEqual(self.result(self.commit()).mode, "full")

    def test_mixed_changes_never_skip_full(self):
        for name in (
            "src/blockwart/ui/graph_explorer.py",
            "src/blockwart/services/graph_walk.py",
            "src/blockwart/db/graph_research.py",
            "alembic/versions/change.py",
            ".github/workflows/ci.yml",
            "scripts/ci/focus.py",
            "Dockerfile",
            "pyproject.toml",
            "requirements/dev.txt",
            "tests/conftest.py",
            "tests/test_mcp_client_selection.py",
            "src/blockwart/ui/static/other.css",
            "docs/graph-explorer.md\nother",
        ):
            with self.subTest(path=name):
                self.git("reset", "--hard", self.base)
                self.change(CSS)
                self.change(name)
                self.assertEqual(self.result(self.commit()).mode, "full")

    def test_renamed_deleted_symlink_and_executable_assets_need_full(self):
        path = self.root / CSS
        path.unlink()
        self.assertEqual(self.result(self.commit()).mode, "full")
        self.git("reset", "--hard", self.base)
        self.git("mv", CSS, "docs/other")
        self.assertEqual(self.result(self.commit()).mode, "full")
        self.git("reset", "--hard", self.base)
        path.chmod(0o755)
        self.assertEqual(self.result(self.commit()).mode, "full")
        path.unlink()
        path.symlink_to("explorer.css")
        self.assertEqual(self.result(self.commit()).mode, "full")

    def test_exact_focused_marker_not_a_full_proof(self):
        self.change(GRAPH_TEMPLATE)
        head = self.commit()
        self.git("checkout", "-q", "--detach", self.base)
        self.git("merge", "--no-ff", "-qm", "merged", head)
        merge = self.git("rev-parse", "HEAD")
        tree = self.git("rev-parse", "HEAD^{tree}")
        tested = self.git("commit-tree", tree, "-p", self.base, "-p", head, "-m", "preview")
        name = "owner/project"
        repo = {"full_name": name, "private": False}
        ref = "refs/heads/main"
        event = dict(before=self.base, after=merge, ref=ref, forced=False, repository=repo)
        env = dict(
            GITHUB_REPOSITORY=name,
            GITHUB_REF=ref,
            GITHUB_SHA=merge,
            GITHUB_SERVER_URL="https://github.com",
        )
        ok = dict(status="completed", conclusion="success")
        marker = dict(name=f"Focused proof #9 {tested} profile=graph", **ok)
        job = dict(name="focused", steps=[marker], **ok)
        jobs = [dict(name="classify", **ok), job, dict(name="verify", **ok)]
        commit = dict(
            sha=tested, tree=dict(sha=tree), parents=[dict(sha=self.base), dict(sha=head)]
        )
        pr = dict(
            merged_at="2026-01-01",
            number=9,
            merge_commit_sha=merge,
            base=dict(repo=repo, ref="main"),
            head=dict(repo=repo, sha=head),
        )
        run = dict(
            id=19,
            event="pull_request",
            path=".github/workflows/ci.yml",
            repository=repo,
            head_repository=repo,
            head_sha=head,
            run_attempt=1,
            **ok,
        )

        def result():
            replies = [[pr], dict(total_count=1, workflow_runs=[run]), dict(jobs=jobs), commit]
            with patch.object(merge_proof, "_get", side_effect=replies):
                return classify(self.root, "push", event, env=env)

        accepted = result()
        self.assertEqual(
            (accepted.mode, accepted.profile, accepted.run_export), ("merge", "graph", False)
        )
        for obj, change in (
            (marker, dict(name=f"PR proof #9 {tested} export=true")),
            (marker, dict(name=f"Focused proof #9 {tested} profile=client")),
            (job, dict(conclusion="cancelled")),
            (job, dict(steps=[])),
            (commit, dict(tree=dict(sha="a" * 40))),
            (commit, dict(parents=list(reversed(commit["parents"])))),
        ):
            with patch.dict(obj, change):
                self.assertEqual(result().mode, "full")
        with patch.object(
            merge_proof,
            "_get",
            side_effect=[[pr], dict(total_count=1, workflow_runs=[run]), dict(jobs=jobs), commit],
        ):
            self.assertIsNone(merge_proof.find_proof(self.root, event, env))

    def test_metadata_retries_are_bounded(self):
        for code, count in ((404, 3), (503, 3), (403, 1)):
            error = HTTPError("https://example.invalid", code, "", {}, None)
            with (
                patch.object(merge_proof, "urlopen", side_effect=error) as get,
                patch("merge_proof.time.sleep") as sleep,
            ):
                with self.assertRaises(HTTPError):
                    merge_proof._get("sample")
                self.assertEqual((get.call_count, sleep.call_count), (count, count - 1))
