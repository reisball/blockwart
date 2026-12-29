#!/usr/bin/env bash
set -euo pipefail

IMAGE=${1:?usage: container-smoke.sh IMAGE EXPECTED_BUILD_REVISION}
EXPECTED_BUILD_REVISION=${2:?usage: container-smoke.sh IMAGE EXPECTED_BUILD_REVISION}
RUN_ID="blockwart-ci-$(python3 -c 'from uuid import uuid4; print(uuid4().hex)')"
PG_CONTAINER="$RUN_ID-db"
DB_BASE="postgresql+psycopg2://blockwart:blockwart@db:5432"
EMPTY_CONTAINER="$RUN_ID-empty"
MIGRATED_CONTAINER="$RUN_ID-migrated"
LEGACY_CONTAINER="$RUN_ID-legacy"

cleanup() {
  local status=$? failed=0 name remaining
  # A previous check can already have removed a container. A failed
  # removal is safe only when a successful listing confirms absence.
  for name in "$EMPTY_CONTAINER" "$MIGRATED_CONTAINER" "$LEGACY_CONTAINER" "$PG_CONTAINER"; do
    if ! docker rm -fv "$name" >/dev/null 2>&1; then
      if ! remaining=$(docker container ls --all --format '{{.Names}}') || \
         grep -Fxq "$name" <<<"$remaining"; then
        echo "container_smoke_cleanup_error=container name=$name" >&2
        failed=1
      fi
    fi
  done
  if ! docker network rm "$RUN_ID" >/dev/null 2>&1; then
    if ! remaining=$(docker network ls --format '{{.Name}}') || \
       grep -Fxq "$RUN_ID" <<<"$remaining"; then
      echo "container_smoke_cleanup_error=network name=$RUN_ID" >&2
      failed=1
    fi
  fi
  if (( status != 0 )); then
    exit "$status"
  fi
  return "$failed"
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
assert payload["revision"] == "20261223_0034"
assert payload["checks"]["graph"] == "ok"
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
# Isolate image checks from the pytest service. Never publish PostgreSQL.
docker network create --internal "$RUN_ID" >/dev/null
docker run -d --name "$PG_CONTAINER" --network "$RUN_ID" --network-alias db \
  -e POSTGRES_USER=blockwart -e POSTGRES_PASSWORD=blockwart -e POSTGRES_DB=empty_catalog \
  postgres:17 >/dev/null
pg() {
  docker exec "$PG_CONTAINER" "$@"
}
for _ in $(seq 1 45); do
  pg pg_isready -h 127.0.0.1 -U blockwart -d empty_catalog && break
  sleep 1
done
pg pg_isready -h 127.0.0.1 -U blockwart -d empty_catalog

# An uninitialized database must not be bootstrapped by application startup.
check_empty_start() {
  local error=$1
  local empty_state empty_result empty_log
  docker run -d \
    --name "$EMPTY_CONTAINER" \
    -e BLOCKWART_ENV=production \
    --network "$RUN_ID" -e BLOCKWART_DATABASE_URL="$DB_BASE/empty_catalog" \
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
  if [[ "$empty_log" != *"startup_error=$error"* ]]; then
    printf '%s\n' "$empty_log" >&2
    exit 1
  fi
  docker rm -fv "$EMPTY_CONTAINER" >/dev/null
}

check_empty_start schema_revision_mismatch
docker run --rm --network "$RUN_ID" -e BLOCKWART_DATABASE_URL="$DB_BASE/empty_catalog" \
  --entrypoint blockwart-db "$IMAGE" upgrade
check_empty_start owner_catalog_empty

pg createdb -U blockwart legacy
docker run --rm -i --network "$RUN_ID" -e BLOCKWART_DATABASE_URL="$DB_BASE/legacy" \
  --entrypoint python "$IMAGE" - <<'PY'
import os

from alembic import command
from sqlalchemy import create_engine, text

from blockwart.db.graph_storage import SOURCE_REVISION
from blockwart.db.migrations import BASELINE_REVISION, build_alembic_config

database_url = os.environ["BLOCKWART_DATABASE_URL"]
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
# Upgrade the legacy fixture to the supported pre-cutover revision.
command.upgrade(build_alembic_config(database_url), SOURCE_REVISION)
PY

pg pg_dump -U blockwart -Fc -f /tmp/legacy.dump legacy
for db in backup migrated; do
  pg createdb -U blockwart "$db"
  pg pg_restore -U blockwart --single-transaction -d "$db" /tmp/legacy.dump
done
candidate=(--network "$RUN_ID" -e BLOCKWART_DATABASE_URL="$DB_BASE/migrated")
migrate() {
  docker run --rm "${candidate[@]}" \
    -e BLOCKWART_MIGRATION_SOURCE_URL="$DB_BASE/legacy" \
    -e BLOCKWART_MIGRATION_BACKUP_URL="$DB_BASE/backup" \
    -e BLOCKWART_MIGRATION_TARGET_URL="$DB_BASE/migrated" \
    --entrypoint blockwart-db "$IMAGE" migrate-graph "$@"
}
preview=$(migrate)
printf '%s\n' "$preview"
[[ "$preview" == *'"status":"ready"'* && "$preview" == *'"catalog_objects":2'* ]]
result=$(migrate --apply)
printf '%s\n' "$result"
[[ "$result" == *'"status":"migrated"'* && "$result" == *'"catalog_objects":2'* ]]
docker run --rm "${candidate[@]}" --entrypoint blockwart-db "$IMAGE" upgrade
# The upgraded legacy catalog has no Owner grant. Select its catalog owner
# explicitly, prove the new release still refuses to start, then repair it with
# the protected pre-start adoption for that explicit principal and reason.
printf '%s\n' 'container-smoke-owner-password' | docker run --rm -i \
  "${candidate[@]}" \
  --entrypoint blockwart-auth \
  "$IMAGE" create-human \
  --login container.owner \
  --display-name "Container Owner" \
  --password-stdin
docker run --rm \
  "${candidate[@]}" \
  --entrypoint blockwart-auth \
  "$IMAGE" bootstrap-catalog-owner --login container.owner
legacy_status=0
legacy_log=$(
  timeout 90 docker run \
    --name "$LEGACY_CONTAINER" \
    -e BLOCKWART_ENV=production \
    "${candidate[@]}" \
    "$IMAGE" 2>&1
) || legacy_status=$?
if [[ "$legacy_status" != 1 ]] || \
   ! grep -Fxq 'startup_error=owner_coverage_incomplete' <<<"$legacy_log"; then
  printf 'unexpected legacy startup refusal: status=%s\n' "$legacy_status" >&2
  printf '%s\n' "$legacy_log" >&2
  exit 1
fi

adopt_owners() {
  docker run --rm \
    "${candidate[@]}" \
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
  "${candidate[@]}" \
  "$IMAGE" >/dev/null
wait_for_candidate "$MIGRATED_CONTAINER"
docker exec -i "$MIGRATED_CONTAINER" python - <<'PY'
import os

from sqlalchemy import create_engine, text

from blockwart.db.graph_storage import check_graph_types

engine = create_engine(os.environ["BLOCKWART_DATABASE_URL"])
with engine.connect() as connection:
    data_json = connection.execute(
        text("SELECT data_json FROM catalog_objects WHERE id = 'ci-legacy'")
    ).scalar_one()
    runbook_data_json = connection.execute(
        text("SELECT data_json FROM catalog_objects WHERE id = 'ci-legacy-runbook'")
    ).scalar_one()
    check_graph_types(connection)
engine.dispose()
assert data_json == '{"schema_version":1,"future":{"preserve":true}}'
assert runbook_data_json == '{"schema_version":1,"steps":["Preserve exactly."]}'
PY
pg pg_amcheck -U blockwart --install-missing migrated
echo "container_migration=preserved integrity=ok"

trap - EXIT
cleanup
echo "container_smoke=passed empty_catalog=fail_closed legacy_adoption=ok migrated_database=ok"
