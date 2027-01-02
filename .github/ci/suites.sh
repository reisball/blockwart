#!/usr/bin/env bash
# One runner, one build. Keep each suite's stateful steps in order.
set -euo pipefail

server() {
  python3 tests/verify.py --parallel-ui
  python3 tests/catalog.py
}

package() {
  python3 scripts/package-local.py
  python3 tests/package_smoke.py
  python3 tests/native.py
  python3 tests/update.py
}

logs=$(mktemp -d)
declare -A jobs
server >"$logs/server" 2>&1 & jobs[server]=$!
python3 tests/browser_suite.py >"$logs/browser" 2>&1 & jobs[browser]=$!
package >"$logs/package" 2>&1 & jobs[package]=$!

result=0
for suite in server browser package; do
  if ! wait "${jobs[$suite]}"; then
    echo "::error::$suite suite failed"
    result=1
  fi
  echo "::group::$suite"
  cat "$logs/$suite"
  echo "::endgroup::"
done
exit "$result"
