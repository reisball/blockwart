#!/usr/bin/env bash
# Print one native PostgreSQL 17 bin directory. Never wrap individual release commands:
# they run with a clean environment and need direct access to private Unix sockets.
set -euo pipefail

if (( EUID == 0 )); then
  echo 'Run the full proof as a non-root user: initdb refuses root.' >&2
  exit 1
fi

check_tools() {
  local bin=$1 tool version
  local LC_ALL=C
  export LC_ALL
  for tool in pg_dump pg_restore psql initdb postgres; do
    [[ -x "$bin/$tool" ]] || return 1
    version=$("$bin/$tool" --version) || return 1
    [[ "$version" == "$tool (PostgreSQL) 17."* ]] || return 1
    echo "$version" >&2
  done
  for tool in pg_dump pg_restore; do
    "$bin/$tool" --help | grep -F -- '--restrict-key=' >/dev/null || return 1
  done
}

# Prefer a complete installation on PATH, then Ubuntu's versioned package directory.
packaged=/usr/lib/postgresql/17/bin
if initdb=$(command -v initdb) && check_tools "${initdb%/*}"; then
  echo "${initdb%/*}"
elif check_tools "$packaged"; then
  echo "$packaged"
elif [[ ${1:-} == --provision && ( ${GITHUB_ACTIONS:-} == true || ${GITEA_ACTIONS:-} == true ) ]]; then
  # Only on disposable Ubuntu runners. Do not start a second server on port 5432.
  (
    apt=(sudo -n env DEBIAN_FRONTEND=noninteractive apt-get)
    "${apt[@]}" update
    "${apt[@]}" install -y --no-install-recommends postgresql-common ca-certificates curl
    if ! apt-cache show postgresql-17 >/dev/null 2>&1; then
      sudo -n /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
    fi
    sudo -n mkdir -p /etc/postgresql-common/createcluster.d
    conf=$(sudo -n mktemp /etc/postgresql-common/createcluster.d/blockwart-XXXXXX.conf)
    trap 'sudo -n rm -f -- "$conf"' EXIT
    echo 'create_main_cluster = false' | sudo -n tee "$conf" >/dev/null
    "${apt[@]}" install -y --no-install-recommends postgresql-17 postgresql-client-17
  ) >&2
  check_tools "$packaged"
  echo "$packaged"
else
  echo 'Need PostgreSQL 17 server and client tools with --restrict-key on PATH.' >&2
  exit 1
fi
