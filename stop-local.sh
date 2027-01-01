#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
pid=$(cat runtime/server.pid)
if [[ "$pid" =~ ^[0-9]+$ && ( "$(readlink "/proc/$pid/exe")" = "$PWD/bin/blockwart-mcp" || "$(readlink "/proc/$pid/exe")" = "$PWD/bin/blockwart-local" ) ]] && grep -zqx BW_DIR=runtime "/proc/$pid/environ"; then
 kill -TERM "$pid"
fi
