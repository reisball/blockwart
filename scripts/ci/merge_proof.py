"""Look up full PR proof for a public GitHub merge, without tokens or artifacts."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.request import urlopen


@dataclass(frozen=True)
class Proof:
    run_url: str
    needs_export: bool


def _get(path: str) -> dict | list:
    with urlopen(f"https://api.github.com/repos/{path}", timeout=8) as response:
        return json.load(response)


def _passed(item: dict) -> bool:
    return item["status"] == "completed" and item["conclusion"] == "success"


def _lookup(repo: str, merge: str, base: str, head: str, tree: str, get: Callable) -> Proof | None:
    # A two-parent push alone need not have been merged through a pull request.
    # Run.pull_requests may already be empty after branch deletion.
    (pr,) = get(f"{repo}/commits/{merge}/pulls")
    if not (
        pr["merged_at"]
        and pr["merge_commit_sha"] == merge
        and pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["full_name"] == repo
        and pr["head"]["repo"]["full_name"] == repo
        and pr["head"]["sha"] == head
    ):
        return None

    listing = get(f"{repo}/actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}")
    if listing["total_count"] != 1:
        return None
    (run,) = listing["workflow_runs"]
    if not (
        _passed(run)
        and run["event"] == "pull_request"
        and run["path"] == ".github/workflows/ci.yml"
        and run["repository"]["full_name"] == repo
        and run["head_repository"]["full_name"] == repo
        and run["head_sha"] == head
        and run["run_attempt"] == 1
    ):
        return None

    run_id = int(run["id"])
    jobs = get(f"{repo}/actions/runs/{run_id}/jobs")["jobs"]
    (full,) = [job for job in jobs if job["name"] == "full"]
    (verify,) = [job for job in jobs if job["name"] == "verify"]
    (classifier,) = [job for job in jobs if job["name"] == "classify"]
    if not all(_passed(job) for job in (classifier, full, verify)):
        return None
    (marker,) = [step for step in full["steps"] if step["name"].startswith("PR proof ")]
    match = re.fullmatch(r"PR proof #([0-9]+) ([0-9a-f]{40}) export=(true|false)", marker["name"])
    if not match or not _passed(marker) or int(match[1]) != pr["number"]:
        return None

    # run.head_sha is the source branch, not the merge tested by actions/checkout.
    tested = get(f"{repo}/git/commits/{match[2]}")
    if (
        tested["sha"] != match[2]
        or [p["sha"] for p in tested["parents"]] != [base, head]
        or tested["tree"]["sha"] != tree
    ):
        return None
    return Proof(f"https://github.com/{repo}/actions/runs/{run_id}", match[3] == "false")


def find_proof(repo: Path, event: dict, env: dict) -> Proof | None:
    """Any missing, ambiguous or unavailable proof keeps the normal full job."""
    try:
        if (
            env.get("GITHUB_SERVER_URL") != "https://github.com"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or event["ref"] != "refs/heads/main"
            or event["forced"] is not False
            or event["repository"]["private"] is not False
        ):
            return None
        name = env["GITHUB_REPOSITORY"]
        if name != event["repository"]["full_name"] or not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
            return None
        shape = subprocess.check_output(
            ["git", "-C", str(repo), "show", "-s", "--format=%H %T %P", "HEAD"], text=True
        )
        merge, tree, base, head = shape.split()
        if merge != event["after"] or merge != env["GITHUB_SHA"] or base != event["before"]:
            return None
        return _lookup(name, merge, base, head, tree, _get)
    except (
        HTTPException,
        OSError,
        subprocess.CalledProcessError,
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
    ) as error:
        print(f"Merge proof unavailable ({type(error).__name__}); retaining full CI")
        return None
