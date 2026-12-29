#!/usr/bin/env bash
# Internal worker. package_database.py provides a new database for this run.
set -euo pipefail
TEMP_DIR=${1:?missing package smoke directory}
SOURCE_DIR="$TEMP_DIR/source"
VENV_PYTHON="$TEMP_DIR/venv/bin/python"
SERVER_PID=
export BLOCKWART_DATABASE_URL=${BLOCKWART_SMOKE_DATABASE_URL:?missing disposable database}
unset BLOCKWART_SMOKE_DATABASE_URL

cleanup() {
  if [[ -n "$SERVER_PID" ]] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID"
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

"$TEMP_DIR/venv/bin/blockwart-db" upgrade
# A seed never creates an ownerless object, so the first identity is
# bootstrapped before the seed and named as the explicit first Owner.
printf '%s\n' 'package-smoke-owner-password' | \
  "$TEMP_DIR/venv/bin/blockwart-auth" \
    bootstrap-owner \
    --login package.owner \
    --display-name "Package Owner" \
    --password-stdin \
    --catalog-owner
seed_status=0
seed_log=$("$TEMP_DIR/venv/bin/blockwart-seed" --seed "$SOURCE_DIR/seeds/pilot_objects.yaml" 2>&1) \
  || seed_status=$?
if [[ "$seed_status" != 2 ]] || ! grep -Fxq 'seed_error=owner_principal_required' <<<"$seed_log"; then
  echo "package_smoke_error=unexpected_seed_refusal status=$seed_status" >&2
  exit 1
fi
"$TEMP_DIR/venv/bin/blockwart-seed" \
  --seed "$SOURCE_DIR/seeds/pilot_objects.yaml" \
  --owner-login package.owner
"$TEMP_DIR/venv/bin/blockwart-db" owners
# A pre-#232 import could write an object without any Owner. Such a legacy
# catalog must stay non-ready until the protected pre-start adoption repairs it
# for an explicit catalog owner with an explicit reason.
"$VENV_PYTHON" - <<'PY'
import os

from sqlalchemy.orm import Session

from blockwart.db.session import build_engine, transaction
from blockwart.schemas.catalog import CatalogObjectIn
from blockwart.services.catalog import upsert_object

engine = build_engine(os.environ["BLOCKWART_DATABASE_URL"])
try:
    with Session(engine) as session, transaction(session):
        upsert_object(
            session,
            CatalogObjectIn(
                id="package-smoke-legacy-offline",
                kind="host",
                label="Package Smoke Legacy Offline",
                data={"schema_version": 1},
            ),
        )
finally:
    engine.dispose()
PY
owners_status=0
owners_log=$("$TEMP_DIR/venv/bin/blockwart-db" owners 2>&1) || owners_status=$?
if [[ "$owners_status" != 1 ]] || ! grep -q '^database_owners_attention ' <<<"$owners_log" || \
   ! grep -q '^ownerless_object .*"object_id":"package-smoke-legacy-offline"' <<<"$owners_log"; then
  echo "package_smoke_error=unexpected_owners_report status=$owners_status" >&2
  exit 1
fi
start_status=0
timeout 60 "$TEMP_DIR/venv/bin/blockwart-start" >"$TEMP_DIR/legacy-start.log" 2>&1 || start_status=$?
if [[ "$start_status" != 1 ]] || \
   ! grep -Fxq 'startup_error=owner_coverage_incomplete' "$TEMP_DIR/legacy-start.log"; then
  echo "package_smoke_error=unexpected_startup_refusal status=$start_status" >&2
  sed -n '1,50p' "$TEMP_DIR/legacy-start.log" >&2
  exit 1
fi
ADOPTION_REASON="Package smoke legacy upgrade"
adoption_preview=$(
  "$TEMP_DIR/venv/bin/blockwart-db" adopt-owners \
    --owner-login package.owner \
    --reason "$ADOPTION_REASON"
)
printf '%s\n' "$adoption_preview"
if [[ "$adoption_preview" != *'"object_id":"package-smoke-legacy-offline"'* ]] || \
   [[ "$adoption_preview" != *" ownerless=1 adopted=0 remaining=1 "* ]]; then
  echo "package_smoke_error=adoption_preview_mismatch" >&2
  exit 1
fi
adoption_digest=$(
  printf '%s\n' "$adoption_preview" |
    sed -n 's/.* plan_digest=\(sha256:[0-9a-f]\{64\}\) .*/\1/p'
)
for expected_adopted in 1 0; do
  adoption_result=$(
    "$TEMP_DIR/venv/bin/blockwart-db" --apply adopt-owners \
      --owner-login package.owner \
      --reason "$ADOPTION_REASON" \
      --request-id package-smoke-adoption \
      --expect-plan-digest "$adoption_digest"
  )
  printf '%s\n' "$adoption_result"
  if [[ "$adoption_result" != *" adopted=$expected_adopted remaining=0 "* ]]; then
    echo "package_smoke_error=adoption_apply_mismatch" >&2
    exit 1
  fi
done
"$TEMP_DIR/venv/bin/blockwart-db" owners
"$TEMP_DIR/venv/bin/blockwart-start" >"$TEMP_DIR/server.log" 2>&1 &
SERVER_PID=$!

if ! "$VENV_PYTHON" "$SOURCE_DIR/scripts/ci/installed_package_smoke.py"; then
  sed -n '1,200p' "$TEMP_DIR/server.log" >&2
  exit 1
fi
"$TEMP_DIR/venv/bin/blockwart-db" check
"$TEMP_DIR/venv/bin/blockwart-db" integrity
"$TEMP_DIR/venv/bin/blockwart-db" interfaces
"$TEMP_DIR/venv/bin/blockwart-db" placements
"$TEMP_DIR/venv/bin/blockwart-db" monitoring
"$TEMP_DIR/venv/bin/blockwart-db" networks
"$TEMP_DIR/venv/bin/blockwart-db" projects
"$TEMP_DIR/venv/bin/blockwart-db" runbooks
"$TEMP_DIR/venv/bin/blockwart-knowledge-plan" \
  --manifest "$SOURCE_DIR/examples/knowledge-plan/manifest.json" \
  --source-root "$SOURCE_DIR/examples/knowledge-plan/sources" \
  --implementation-commit 1111111111111111111111111111111111111111 \
  --implementation-tree 2222222222222222222222222222222222222222
"$TEMP_DIR/venv/bin/blockwart-knowledge-apply" --print-schema apply-result >/dev/null
"$TEMP_DIR/venv/bin/blockwart-knowledge-apply" --print-schema backup-receipt >/dev/null
"$TEMP_DIR/venv/bin/blockwart-knowledge-apply" --print-schema rollback-result >/dev/null
"$TEMP_DIR/venv/bin/blockwart-source-coverage" --print-schema manifest >/dev/null
"$TEMP_DIR/venv/bin/blockwart-source-coverage" --print-schema target-evidence >/dev/null
"$TEMP_DIR/venv/bin/blockwart-source-coverage" --print-schema result >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema spec >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema manifest >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema report >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema pointer >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema status >/dev/null
"$TEMP_DIR/venv/bin/blockwart-release" --print-schema error >/dev/null
