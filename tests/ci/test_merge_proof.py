"""Offline Git fixtures and public Actions metadata for the merge shortcut."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CI = Path(__file__).resolve().parents[2] / "scripts" / "ci"
sys.path.insert(0, str(CI))

import merge_proof  # noqa: E402
from classify_changes import classify, main  # noqa: E402


class MergeProofTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], text=True).strip()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.org")
        self.git("commit", "-q", "--allow-empty", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        self.git("switch", "-qc", "feature")
        (self.repo / "code").write_text("new")
        self.git("add", "code")
        self.git("commit", "-qm", "change")
        head = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "main")
        self.git("merge", "--no-ff", "-qm", "actual", head)
        merge = self.git("rev-parse", "HEAD")
        tree = self.git("rev-parse", "HEAD^{tree}")
        tested = self.git("commit-tree", tree, "-p", base, "-p", head, "-m", "test merge")
        self.assertNotEqual(tested, merge)
        name = "owner/project"
        repo = {"full_name": name, "private": False}
        self.event = dict(
            ref="refs/heads/main", before=base, after=merge, forced=False, repository=repo
        )
        self.env = dict(
            GITHUB_SERVER_URL="https://github.com",
            GITHUB_REF=self.event["ref"],
            GITHUB_REPOSITORY=name,
            GITHUB_SHA=merge,
        )
        self.pr = dict(
            number=7,
            merged_at="2026-01-01",
            merge_commit_sha=merge,
            base=dict(repo=repo, ref="main"),
            head=dict(repo=repo, sha=head),
        )
        ok = dict(status="completed", conclusion="success")
        self.run = dict(
            id=19,
            event="pull_request",
            path=".github/workflows/ci.yml",
            repository=repo,
            head_repository=repo,
            head_sha=head,
            run_attempt=1,
            **ok,
        )
        self.marker = dict(name=f"PR proof #7 {tested} export=true", **ok)
        self.full = dict(name="full", steps=[self.marker], **ok)
        self.jobs = [dict(name="classify", **ok), self.full, dict(name="verify", **ok)]
        self.tested = dict(
            sha=tested, tree=dict(sha=tree), parents=[dict(sha=base), dict(sha=head)]
        )
        self.responses = {
            f"{name}/commits/{merge}/pulls": [self.pr],
            f"{name}/actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}": dict(
                total_count=1, workflow_runs=[self.run]
            ),
            f"{name}/actions/runs/19/jobs": dict(jobs=self.jobs),
            f"{name}/git/commits/{tested}": self.tested,
        }
        self.read = self.enterContext(
            patch.object(merge_proof, "_get", side_effect=self.responses.__getitem__)
        )

    def result(self):
        return classify(self.repo, "push", self.event, env=self.env)

    def test_exact_merge_and_missing_exporter(self):
        result = self.result()
        self.assertEqual(result.mode, "merge")
        self.assertEqual(result.reason, "https://github.com/owner/project/actions/runs/19")
        self.assertFalse(result.run_export)
        self.marker["name"] = self.marker["name"].replace("true", "false")
        self.assertTrue(self.result().run_export)
        self.assertEqual(self.result().mode, "merge")

    def test_actual_classifier_outputs_and_summary(self):
        event, summary, output = (self.repo / name for name in ("event", "summary", "output"))
        event.write_text(json.dumps(self.event))
        with (
            patch.dict(
                os.environ,
                self.env,
                GITHUB_EVENT_NAME="push",
                GITHUB_EVENT_PATH=str(event),
                GITHUB_OUTPUT=str(output),
                GITHUB_STEP_SUMMARY=str(summary),
            ),
            patch.object(Path, "cwd", return_value=self.repo),
        ):
            main()
        self.assertEqual(output.read_text(), "mode=merge\nrun_export=false\n")
        self.assertIn("https://github.com/owner/project/actions/runs/19", summary.read_text())

    def test_mismatched_or_incomplete_proof(self):
        other = "a" * 40
        for data, key, value in [
            (self.tested, "tree", {"sha": other}),
            (self.tested, "parents", list(reversed(self.tested["parents"]))),
            (self.tested, "sha", other),
            (self.run, "event", "push"),
            (self.run, "path", "other.yml"),
            (self.run, "head_sha", other),
            (self.run, "head_repository", dict(full_name="another/fork")),
            (self.run, "run_attempt", 2),
            (self.run, "conclusion", "failure"),
            (self.run, "status", "in_progress"),
            (self.pr, "number", 8),
            (self.pr, "merged_at", None),
            (self.pr, "merge_commit_sha", other),
            (self.jobs[-1], "conclusion", "cancelled"),
            (self.full, "conclusion", "skipped"),
            (self.full, "steps", []),
            (self.full, "steps", [self.marker] * 2),
            (self.marker, "name", "PR proof malformed"),
            (self.marker, "conclusion", "skipped"),
        ]:
            with self.subTest(key=key, value=value), patch.dict(data, {key: value}):
                self.assertEqual(self.result().mode, "full")
        self.read.side_effect = TimeoutError()
        self.assertEqual(self.result().mode, "full")
        self.read.side_effect = [[], [self.pr, self.pr], [self.pr], {"total_count": 2}]
        for _ in range(3):
            self.assertEqual(self.result().mode, "full")

    def test_other_events_do_not_consult_github(self):
        for obj, change in [
            (self.event, dict(forced=True)),
            (self.event, dict(before=self.event["after"])),
            (self.event, dict(ref="refs/heads/dev")),
            (self.env, dict(GITHUB_SERVER_URL="https://example.org")),
            (self.env, dict(GITHUB_SHA="0" * 40)),
            (self.event["repository"], dict(private=True)),
        ]:
            with patch.dict(obj, change):
                self.assertEqual(self.result().mode, "full")
        self.assertEqual(
            classify(
                self.repo,
                "pull_request",
                {"pull_request": {"base": {"sha": self.event["before"]}, "head": self.pr["head"]}},
                env=self.env,
            ).mode,
            "full",
        )
        self.event["before"] = self.event["after"]
        self.git("commit", "-qam", "direct", "--allow-empty")
        (self.repo / "code").write_text("direct change")
        self.git("commit", "-qam", "direct change")
        self.env["GITHUB_SHA"] = self.event["after"] = self.git("rev-parse", "HEAD")
        self.assertEqual(self.result().mode, "full")
        self.read.assert_not_called()
