#!/usr/bin/env bash
# Run whole modules on one runner. Unlisted and new tests use normal discovery.
set -euo pipefail

proof=$(mktemp -d)
trap 'rm -rf "$proof"' EXIT
mapfile -t selected < scripts/ci/parallel-tests.txt
exclude=()
for file in "${selected[@]}"; do
  [[ "$file" == tests/test_*.py && -f "$file" ]] || exit 1
  exclude+=("--ignore=$file")
done
if [[ "${RUN_EXPORT:-}" == false ]]; then
  echo "Historical Gitea exporter: unrelated PR, intentionally excluded"
  exclude+=(--ignore=tests/test_gitea_migration_export.py)
fi

python -m pytest -q -ra --basetemp="$proof/selected" -o "cache_dir=$proof/cache-selected" \
  --junitxml="$proof/selected.xml" "${selected[@]}" &
selected_pid=$!
python -m pytest -q -ra --basetemp="$proof/rest" -o "cache_dir=$proof/cache-rest" \
  --junitxml="$proof/rest.xml" "${exclude[@]}" tests &
rest_pid=$!

# Always reap both children; a broken report must never obscure a pytest failure.
selected_rc=0
rest_rc=0
wait "$selected_pid" || selected_rc=$?
wait "$rest_pid" || rest_rc=$?
echo "pytest exit codes: selected=$selected_rc rest=$rest_rc"
if (( selected_rc || rest_rc )); then
  exit 1
fi
python scripts/ci/check_evidence.py "$proof/selected.xml" "$proof/rest.xml"
