#!/usr/bin/env bash
# Full CI only: run real clients from the service image, independent of host packages.
set -euo pipefail
tool=${0##*/}
case "$tool" in
  pg_dump|pg_restore) ;;
  *) exit 2 ;;
esac
: "${BLOCKWART_CI_PG_WORKDIR:?missing isolated test directory}"
exec docker run --rm -i --network host --user "$(id -u):$(id -g)" \
  --volume "$BLOCKWART_CI_PG_WORKDIR:$BLOCKWART_CI_PG_WORKDIR" \
  --env PGHOST --env PGPORT --env PGDATABASE --env PGUSER --env PGPASSWORD \
  --entrypoint "$tool" postgres:17 "$@"
