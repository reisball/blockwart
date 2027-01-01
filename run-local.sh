#!/usr/bin/env bash
set -eu
umask 077
cd "$(dirname "$0")"
export BW_DIR="${BW_DIR:-runtime}"
mkdir -p "$BW_DIR"
if [[ $# -gt 0 ]]; then
  [[ "$1" =~ ^[1-9][0-9]{3,4}$ ]] && (( $1 >= 1024 && $1 <= 65535 )) || { echo "Invalid port" >&2; exit 2; }
  exec 9>"$BW_DIR/writer.lock"
  flock -n 9 || { echo "Catalog is running" >&2; exit 1; }
  python3 -c 'from access import available;import sys;available("127.0.0.1",int(sys.argv[1]))' "$1"
  printf '%s\n' "$1" > Port.txt
  exec 9>&-
  unset BW_PORT
fi
exec ./bin/blockwart-mcp >>"$BW_DIR/server.log" 2>&1
