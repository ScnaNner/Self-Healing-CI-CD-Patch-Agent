#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=.:src PILOT_OPA_PORT=18191
opa run --server --addr=127.0.0.1:$PILOT_OPA_PORT policies &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$pid"
python -u -m benchmarks.local_experiment "$1"
