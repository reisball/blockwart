#!/usr/bin/env bash
# Keep Node test dependencies outside the application and Docker context.
set -euo pipefail
tools=$(mktemp -d)
trap 'rm -rf -- "$tools"' EXIT
cp tests/browser/package*.json "$tools/"
npm ci --prefix "$tools" --ignore-scripts --no-audit --no-fund
export NODE_PATH="$tools/node_modules"
BLOCKWART_CHROMIUM=$(command -v google-chrome)
export BLOCKWART_CHROMIUM
PYTEST_ADDOPTS='' python -m pytest -q -s tests/test_ui_shared_layout.py tests/browser/inventory.py
