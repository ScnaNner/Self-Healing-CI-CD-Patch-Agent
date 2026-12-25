#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=src PILOT_OPA_PORT=18189
opa run --server --addr=127.0.0.1:18189 policies >.qa/new/opa.log 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
sleep 1
kill -0 "$pid"
pids=()
for id in 1678 1259 82 508; do
 python -m benchmarks.unseen live "$id" "$@" &
 pids+=($!)
done
rc=0
for child in "${pids[@]}"; do wait "$child" || rc=1; done
exit "$rc"
