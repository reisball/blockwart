#!/usr/bin/env bash
# A missing or ambiguous proof deliberately leaves 'verified' unset.
set -euo pipefail

read -r _ base head extra < <(git rev-list --parents -n 1 HEAD)
if [[ -z "$head" || -n "$extra" || "$base" != "$PUSH_BASE" ]] ||
   ! git diff --quiet "$head" HEAD --; then
  echo "Direct push or changed merge result. Running all checks."
  exit 0
fi

# Match both parents to the most recent PR run of this workflow. A successful
# workflow alone is insufficient because draft jobs can be skipped.
workflow="repos/$GITHUB_REPOSITORY/actions/workflows/blockwart.yml"
if ! run=$(gh api "$workflow/runs?event=pull_request&head_sha=$head&per_page=1" |
    jq -er --arg base "$base" --arg head "$head" '
      .workflow_runs[0] | select(.conclusion == "success" and .head_sha == $head)
      | select(any(.pull_requests[]; .base.sha == $base and .head.sha == $head))
      | .id') ||
   ! gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run/jobs" |
    jq -e 'any(.jobs[]; .name == "verify" and .conclusion == "success")' >/dev/null; then
  echo "Could not confirm a matching PR check. Running all checks."
  exit 0
fi

if ! git diff --quiet "$base" HEAD -- Cargo.lock Cargo.toml .cargo/config.toml; then
  echo "deps_changed=true" >> "$GITHUB_OUTPUT"
fi
echo "verified=true" >> "$GITHUB_OUTPUT"
echo "Verified merge matches PR run $run. Only the shared dependency cache needs checking."
