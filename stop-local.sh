#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
data="${BW_DIR:-runtime}"
pid=$(cat "$data/server.pid")
if [[ "$pid" =~ ^[0-9]+$ && ( "$(readlink "/proc/$pid/exe")" = "$PWD/bin/blockwart-mcp" || "$(readlink "/proc/$pid/exe")" = "$PWD/bin/blockwart-local" ) ]] && grep -zFqx "BW_DIR=$data" "/proc/$pid/environ"; then
 kill -TERM "$pid"
fi
