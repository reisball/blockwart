"""Conservative, dependency-free CI routing; unknown inputs always need full proof."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from focus import profile

# Audited non-packaged prose, not a Markdown glob. README, docs/, examples and
# CHANGELOG (release evidence) deliberately remain on the full path.
PROSE_FILES = frozenset({"CONTRIBUTING.md", "SECURITY.md"})

# The historical exporter and its standalone tests consume none of these UI
# assets or guides. This list never selects docs mode; new paths, Python,
# shared fixtures, dependency and CI changes still require exporter proof.
EXPORT_UNRELATED = PROSE_FILES | {
    "docs/activity-feed.md",
    "docs/attention.md",
    "docs/internationalization.md",
    "docs/project-workspace.md",
    "docs/projects.md",
    "docs/quickstart.md",
    "docs/runbooks.md",
    "src/blockwart/ui/locales/de.json",
    "src/blockwart/ui/locales/en.json",
    "src/blockwart/ui/static/app.css",
    "src/blockwart/ui/static/create_field_order.js",
    "src/blockwart/ui/static/credential-safe.js",
    "src/blockwart/ui/static/detail.js",
    "src/blockwart/ui/static/explorer.css",
    "src/blockwart/ui/static/index.js",
    "src/blockwart/ui/static/theme.js",
    "src/blockwart/ui/templates/_language_switcher.html",
    "src/blockwart/ui/templates/_object_detail_content.html",
    "src/blockwart/ui/templates/_project_access_preview.html",
    "src/blockwart/ui/templates/activity.html",
    "src/blockwart/ui/templates/attention.html",
    "src/blockwart/ui/templates/auth.html",
    "src/blockwart/ui/templates/index.html",
    "src/blockwart/ui/templates/object_comments.html",
    "src/blockwart/ui/templates/principal_detail.html",
    "src/blockwart/ui/templates/principals.html",
    "src/blockwart/ui/templates/project_record_detail.html",
    "src/blockwart/ui/templates/project_records.html",
    "src/blockwart/ui/templates/project_workspace.html",
    "src/blockwart/ui/templates/projects.html",
    "src/blockwart/ui/templates/release_updates.html",
    "src/blockwart/ui/templates/schema_settings.html",
    "src/blockwart/ui/templates/settings.html",
    "src/blockwart/ui/templates/workspace_chronology_entry.html",
    "src/blockwart/ui/templates/workspace_search.html",
}
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")


@dataclass(frozen=True)
class Classification:
    mode: str
    reason: str
    run_export: bool = True
    profile: str = ""


def git(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def commit(repo: Path, value: object) -> str:
    if not isinstance(value, str) or not SHA.fullmatch(value) or set(value) == {"0"}:
        raise ValueError("missing or invalid commit ID")
    resolved = git(repo, "rev-parse", "--verify", value + "^{commit}").decode().strip()
    if resolved != value:
        raise ValueError("commit did not resolve exactly")
    return value


def changed_paths(repo: Path, base: str, head: str) -> set[str]:
    # Disable rename detection: both old and new names must be eligible. NUL
    # separation also handles tabs/newlines without mistaking them for paths.
    raw = git(repo, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, head)
    return {name.decode("utf-8") for name in raw.split(b"\0") if name}


def regular_or_absent(repo: Path, revision: str, path: str) -> bool:
    entry = git(repo, "ls-tree", "-z", revision, "--", path)
    return not entry or entry.startswith(b"100644 blob ")


def audited_profile(repo: Path, ranges: list[tuple[str, str]], paths: set[str]) -> str:
    if not profile(paths, added=set()):
        return ""
    # No renames, deletions, executable files, symlinks or submodules.
    added = set()
    for start, end in ranges:
        for path in paths:
            before, after = (git(repo, "ls-tree", "-z", rev, "--", path) for rev in (start, end))
            if not after.startswith(b"100644 blob "):
                return ""
            if not before:
                added.add(path)
            elif not before.startswith(b"100644 blob "):
                return ""
    return profile(paths, added=added)


def classify(
    repo: Path, event_name: str, event: object, *, env: dict | None = None
) -> Classification:
    try:
        if not isinstance(event, dict):
            raise ValueError("event is not an object")
        checkout = git(repo, "rev-parse", "HEAD").decode().strip()
        if event_name == "pull_request":
            pr = event["pull_request"]
            base = commit(repo, pr["base"]["sha"])
            head = commit(repo, pr["head"]["sha"])
            merge_bases = git(repo, "merge-base", "--all", base, head).decode().split()
            if len(merge_bases) != 1:
                raise ValueError("PR has no unique merge base")
            ranges = [(merge_bases[0], head)]
            if checkout != head:
                parents = git(repo, "show", "-s", "--format=%P", checkout).decode().split()
                if parents != [base, head]:
                    raise ValueError("checkout is neither PR head nor its expected merge")
                # Also cover the actual merge result, not only the PR branch.
                ranges.append((base, checkout))
        elif event_name == "push":
            base = commit(repo, event["before"])
            head = commit(repo, event["after"])
            if checkout != head:
                raise ValueError("checkout does not match push after")
            git(repo, "merge-base", "--is-ancestor", base, head)
            ranges = [(base, head)]
        else:
            raise ValueError("unsupported event")

        diffs = [changed_paths(repo, start, end) for start, end in ranges]
        paths = set().union(*diffs)
        if not paths:
            return Classification("full", "empty diff")
        if not all(diffs) or git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
            return Classification("full", "incomplete history or empty comparison")
        prose_only = paths <= PROSE_FILES
        selected = audited_profile(repo, ranges, paths)
        if selected and event_name == "pull_request":
            if selected == "guides":
                return Classification("docs", "audited guides only", run_export=False)
            return Classification("focused", f"audited {selected} changes", False, selected)
        if selected == "guides" and event_name == "push":
            return Classification("docs", "audited guides only")
        skip_export = event_name == "pull_request" and paths <= EXPORT_UNRELATED
        if not prose_only and not skip_export:
            if event_name == "push" and env is not None:
                from merge_proof import find_proof

                proof = find_proof(repo, event, env, selected)
                if proof:
                    return Classification("merge", proof.run_url, proof.needs_export, proof.profile)
            return Classification("full", "changes outside audited prose allowlist")
        for start, end in ranges:
            for path in paths:
                if not all(regular_or_absent(repo, revision, path) for revision in (start, end)):
                    return Classification("full", "non-regular allowlisted file")
        if prose_only:
            return Classification(
                "docs", "only audited, non-packaged prose changed", run_export=not skip_export
            )
        return Classification("full", "only exporter-unrelated PR changes", run_export=False)
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError):
        # Missing history (including shallow/new/force pushes), malformed events,
        # unexpected checkout shape or unavailable Git proof must never skip CI.
        return Classification("full", "reliable diff unavailable")


def main() -> None:
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    except (KeyError, OSError, ValueError):
        event = None
    event_name = os.environ.get("GITHUB_EVENT_NAME", "")
    result = classify(Path.cwd(), event_name, event, env=dict(os.environ))
    if result.mode == "merge" and (summary := os.environ.get("GITHUB_STEP_SUMMARY")):
        with Path(summary).open("a") as report:
            report.write(
                f"Reusing [{result.profile or 'full'} PR verification]({result.reason}). "
                f"Run exporter on main: {result.run_export}.\n"
            )
    print(f"CI path: {result.mode} ({result.reason})")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
        output.write(f"mode={result.mode}\n")
        output.write(f"run_export={str(result.run_export).lower()}\n")
        if result.profile:
            output.write(f"profile={result.profile}\n")


if __name__ == "__main__":
    main()
