#!/usr/bin/env bash
set -euo pipefail

IMAGE=${1:?usage: container-smoke.sh IMAGE EXPECTED_BUILD_REVISION}
EXPECTED_BUILD_REVISION=${2:?usage: container-smoke.sh IMAGE EXPECTED_BUILD_REVISION}
RUN_ID="blockwart-ci-$$-$RANDOM"
EMPTY_VOLUME="$RUN_ID-empty"
MIGRATED_VOLUME="$RUN_ID-migrated"
EMPTY_CONTAINER="$RUN_ID-empty"
MIGRATED_CONTAINER="$RUN_ID-migrated"
LEGACY_CONTAINER="$RUN_ID-legacy"

cleanup() {
  docker rm -f "$EMPTY_CONTAINER" "$MIGRATED_CONTAINER" "$LEGACY_CONTAINER" >/dev/null 2>&1 || true
  docker volume rm "$EMPTY_VOLUME" "$MIGRATED_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

wait_for_candidate() {
  local container=$1

  local payload=
  for _ in $(seq 1 45); do
    if payload=$(
      docker exec "$container" python -c \
        "from urllib.request import urlopen; print(urlopen('http://127.0.0.1:8000/api/health/ready', timeout=7).read().decode())" \
        2>/dev/null
    ); then
      break
    fi
    sleep 1
  done
  if [[ -z "$payload" ]]; then
    docker inspect "$container" --format '{{json .State}}' >&2
    docker logs "$container" >&2
    return 1
  fi
  READY_PAYLOAD="$payload" python3 - "$EXPECTED_BUILD_REVISION" <<'PY'
import json
import os
import sys

expected_revision = sys.argv[1]
payload = json.loads(os.environ["READY_PAYLOAD"])
assert payload["ok"] is True
assert payload["build_revision"] == expected_revision
assert payload["revision"] == "20261111_0033"
assert all(value == "ok" for value in payload["checks"].values())
PY

  for _ in $(seq 1 45); do
    local health
    health=$(docker inspect "$container" --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}')
    [[ "$health" == healthy ]] && break
    if [[ "$health" == unhealthy ]]; then
      docker logs "$container" >&2
      return 1
    fi
    sleep 1
  done
  local final_state
  final_state=$(docker inspect "$container" --format '{{.State.Status}} {{.State.Health.Status}} {{.RestartCount}}')
  if [[ "$final_state" != "running healthy 0" ]]; then
    printf 'unexpected container state: %s\n' "$final_state" >&2
    docker logs "$container" >&2
    return 1
  fi
  docker exec "$container" blockwart-db check
  docker exec "$container" blockwart-db integrity
  docker exec "$container" blockwart-db interfaces
  docker exec "$container" blockwart-db placements
  docker exec "$container" blockwart-db monitoring
  docker exec "$container" blockwart-db networks
  local runbook_classification
  if runbook_classification=$(docker exec "$container" blockwart-db runbooks 2>&1); then
    printf 'legacy Runbook classification unexpectedly succeeded\n' >&2
    return 1
  fi
  if [[ "$runbook_classification" != *"missing_runbook_status"* ]] || \
     [[ "$runbook_classification" != *"database_runbooks_error"* ]]; then
    printf '%s\n' "$runbook_classification" >&2
    return 1
  fi
}

docker image inspect "$IMAGE" >/dev/null
docker run --pull=never --rm -i --network none --entrypoint python "$IMAGE" - \
  < "$(dirname "$0")/container_trust.py"
docker volume create "$EMPTY_VOLUME" >/dev/null
docker run -d \
  --name "$EMPTY_CONTAINER" \
  -e BLOCKWART_ENV=production \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$EMPTY_VOLUME:/data" \
  "$IMAGE" >/dev/null
for _ in $(seq 1 45); do
  empty_state=$(docker inspect "$EMPTY_CONTAINER" --format '{{.State.Status}}')
  [[ "$empty_state" == exited ]] && break
  sleep 1
done
empty_result=$(docker inspect "$EMPTY_CONTAINER" --format '{{.State.Status}} {{.State.ExitCode}}')
if [[ "$empty_result" != "exited 1" ]]; then
  docker logs "$EMPTY_CONTAINER" >&2
  printf 'unexpected empty-catalog state: %s\n' "$empty_result" >&2
  exit 1
fi
empty_log=$(docker logs "$EMPTY_CONTAINER" 2>&1)
if [[ "$empty_log" != *"startup_error=owner_catalog_empty"* ]]; then
  printf '%s\n' "$empty_log" >&2
  exit 1
fi
docker rm -f "$EMPTY_CONTAINER" >/dev/null

docker volume create "$MIGRATED_VOLUME" >/dev/null
docker run --rm -i \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$MIGRATED_VOLUME:/data" \
  --entrypoint python \
  "$IMAGE" - <<'PY'
from alembic import command
from sqlalchemy import create_engine, text

from blockwart.db.migrations import BASELINE_REVISION, build_alembic_config

database_url = "sqlite:////data/blockwart.sqlite3"
command.upgrade(build_alembic_config(database_url), BASELINE_REVISION)
engine = create_engine(database_url)
with engine.begin() as connection:
    connection.execute(
        text(
            "INSERT INTO catalog_objects "
            "(id, kind, label, status, summary, data_json) "
            "VALUES (:id, :kind, :label, :status, :summary, :data_json)"
        ),
        {
            "id": "ci-legacy",
            "kind": "system",
            "label": "CI Legacy",
            "status": "active",
            "summary": "Must survive container startup migration.",
            "data_json": '{"schema_version":1,"future":{"preserve":true}}',
        },
    )
    connection.execute(
        text(
            "INSERT INTO catalog_objects "
            "(id, kind, label, status, summary, data_json) "
            "VALUES (:id, :kind, :label, :status, :summary, :data_json)"
        ),
        {
            "id": "ci-legacy-runbook",
            "kind": "runbook",
            "label": "CI Legacy Runbook",
            "status": "active",
            "summary": "Free-form legacy Runbook must survive migration unchanged.",
            "data_json": '{"schema_version":1,"steps":["Preserve exactly."]}',
        },
    )
engine.dispose()
print(f"container_fixture=baseline revision={BASELINE_REVISION}")
PY

docker run --rm \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$MIGRATED_VOLUME:/data" \
  --entrypoint blockwart-db \
  "$IMAGE" upgrade
# The upgraded legacy catalog has no Owner grant. Select its catalog owner
# explicitly, prove the new release still refuses to start, then repair it with
# the protected pre-start adoption for that explicit principal and reason.
printf '%s\n' 'container-smoke-owner-password' | docker run --rm -i \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$MIGRATED_VOLUME:/data" \
  --entrypoint blockwart-auth \
  "$IMAGE" create-human \
  --login container.owner \
  --display-name "Container Owner" \
  --password-stdin
docker run --rm \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$MIGRATED_VOLUME:/data" \
  --entrypoint blockwart-auth \
  "$IMAGE" bootstrap-catalog-owner --login container.owner
if legacy_log=$(
  timeout 90 docker run \
    --name "$LEGACY_CONTAINER" \
    -e BLOCKWART_ENV=production \
    -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
    -v "$MIGRATED_VOLUME:/data" \
    "$IMAGE" 2>&1
); then
  printf '%s\n' "$legacy_log" >&2
  printf 'ownerless legacy catalog unexpectedly started\n' >&2
  exit 1
fi
docker rm -f "$LEGACY_CONTAINER" >/dev/null 2>&1 || true
if [[ "$legacy_log" != *"startup_error=owner_coverage_incomplete"* ]]; then
  printf '%s\n' "$legacy_log" >&2
  exit 1
fi

adopt_owners() {
  docker run --rm \
    -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
    -v "$MIGRATED_VOLUME:/data" \
    --entrypoint blockwart-db \
    "$IMAGE" "$@" adopt-owners \
    --owner-login container.owner \
    --reason "Container smoke legacy upgrade"
}
adoption_preview=$(adopt_owners)
printf '%s\n' "$adoption_preview"
if [[ "$adoption_preview" != *'"object_id":"ci-legacy"'* ]] || \
   [[ "$adoption_preview" != *'"object_id":"ci-legacy-runbook"'* ]] || \
   [[ "$adoption_preview" != *" ownerless=2 adopted=0 remaining=2 "* ]]; then
  printf 'unexpected legacy adoption preview\n' >&2
  exit 1
fi
adoption_digest=$(
  printf '%s\n' "$adoption_preview" |
    sed -n 's/.* plan_digest=\(sha256:[0-9a-f]\{64\}\) .*/\1/p'
)
for expected_adopted in 2 0; do
  adoption_result=$(
    adopt_owners --apply \
      --request-id container-smoke-adoption \
      --expect-plan-digest "$adoption_digest"
  )
  printf '%s\n' "$adoption_result"
  if [[ "$adoption_result" != *" adopted=$expected_adopted remaining=0 "* ]]; then
    printf 'unexpected legacy adoption result\n' >&2
    exit 1
  fi
done

docker run -d \
  --name "$MIGRATED_CONTAINER" \
  -e BLOCKWART_ENV=production \
  -e BLOCKWART_DATABASE_URL=sqlite:////data/blockwart.sqlite3 \
  -v "$MIGRATED_VOLUME:/data" \
  "$IMAGE" >/dev/null
wait_for_candidate "$MIGRATED_CONTAINER"
docker exec -i "$MIGRATED_CONTAINER" python - <<'PY'
from sqlalchemy import create_engine, text

engine = create_engine("sqlite:////data/blockwart.sqlite3")
with engine.connect() as connection:
    data_json = connection.execute(
        text("SELECT data_json FROM catalog_objects WHERE id = 'ci-legacy'")
    ).scalar_one()
    runbook_data_json = connection.execute(
        text("SELECT data_json FROM catalog_objects WHERE id = 'ci-legacy-runbook'")
    ).scalar_one()
    integrity = connection.exec_driver_sql("PRAGMA integrity_check").scalar_one()
engine.dispose()
assert data_json == '{"schema_version":1,"future":{"preserve":true}}'
assert runbook_data_json == '{"schema_version":1,"steps":["Preserve exactly."]}'
assert integrity == "ok"
print("container_migration=preserved integrity=ok")
PY

echo "container_smoke=passed empty_catalog=fail_closed legacy_adoption=ok migrated_database=ok"
