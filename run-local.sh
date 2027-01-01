#!/usr/bin/env bash
set -eu
umask 077
cd "$(dirname "$0")"
mkdir -p runtime
export BW_DIR=runtime BW_PORT="${1:-39741}"
exec ./bin/blockwart-mcp >>runtime/server.log 2>&1
