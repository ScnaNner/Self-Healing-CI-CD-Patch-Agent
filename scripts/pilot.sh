#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=src
mkdir -p .qa
export PILOT_OPA_PORT="${PILOT_OPA_PORT:-18182}"
[[ "$PILOT_OPA_PORT" =~ ^[0-9]{4,5}$ ]] || exit 2
opa run --server --addr="127.0.0.1:$PILOT_OPA_PORT" policies >".qa/pilot-opa-$PILOT_OPA_PORT.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$pid"
python -m benchmarks.pilot "$@"
