#!/bin/bash
# Resume only within the same local experiment. Archive local_pair before a fresh run.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=src
dest=benchmarks/results/local_pair
python scripts/matched.py --local
for id in 250 329 5703 4670; do
  if [[ ! -f "$dest/real/$id.json" ]]; then
    bash scripts/pilot.sh --local --case "$id"
  fi
done
for version in v1 v2; do
  python -m benchmarks.independent "$dest/$version"
done
python -m benchmarks.compare --local
