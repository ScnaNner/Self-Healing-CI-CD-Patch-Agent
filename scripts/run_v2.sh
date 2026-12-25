#!/bin/bash
# Run against an existing local Qwen4 tunnel. No automatic GPU allocation.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH" PYTHONPATH=src
shasum -a 256 -c V1.sha256
python scripts/matched.py
for id in 250 329 5703 4670; do
  bash scripts/pilot.sh --live --case "$id"
done
for version in v1 v2; do
  python -m benchmarks.independent "benchmarks/results/matched/$version"
done
python -m benchmarks.compare
