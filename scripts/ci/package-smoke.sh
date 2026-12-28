#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
PYTHON_BIN=${PYTHON_BIN:-python3}
: "${BLOCKWART_TEST_PG_URL:?set an explicit disposable PostgreSQL test URL}"
TEMP_DIR=$(mktemp -d)
SOURCE_DIR="$TEMP_DIR/source"

cleanup() {
  find "$TEMP_DIR" -mindepth 1 -delete
  rmdir "$TEMP_DIR"
}
trap cleanup EXIT

mkdir "$SOURCE_DIR"
tar \
  --exclude=.git \
  --exclude=.venv \
  --exclude=build \
  --exclude='*.egg-info' \
  -C "$PROJECT_ROOT" \
  -cf - \
  . | tar -C "$SOURCE_DIR" -xf -
"$PYTHON_BIN" -m build --wheel --no-isolation --outdir "$TEMP_DIR/dist" "$SOURCE_DIR"
"$PYTHON_BIN" -m venv "$TEMP_DIR/venv"
VENV_PYTHON="$TEMP_DIR/venv/bin/python"
"$VENV_PYTHON" -m pip install \
  --constraint "$PROJECT_ROOT/requirements/runtime.txt" \
  "$TEMP_DIR"/dist/blockwart-*.whl
"$VENV_PYTHON" -m pip check

mkdir "$TEMP_DIR/outside-repository"
cd "$TEMP_DIR/outside-repository"
unset PYTHONPATH
"$VENV_PYTHON" "$SOURCE_DIR/scripts/ci/package_database.py" "$TEMP_DIR"
"$VENV_PYTHON" "$SOURCE_DIR/scripts/ci/graph_smoke.py"
echo "package_smoke=passed"
