#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=src PILOT_OPA_PORT=18189
if [ "$1" = live ]; then
  opa run --server --addr=127.0.0.1:18189 policies >.qa/fresh/opa.log 2>&1 &
  pid=$!
  trap 'kill "$pid" 2>/dev/null || true' EXIT
  sleep 1
  kill -0 "$pid"
fi
pids=()
for id in 3865 1712 1485 4301; do
  python -m benchmarks.fresh "$1" "$id" &
  pids+=($!)
done
rc=0
for child in "${pids[@]}"; do wait "$child" || rc=1; done
exit "$rc"
