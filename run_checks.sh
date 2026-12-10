#!/usr/bin/env bash
# Full acceptance pipeline for the multi-layer fabric nesting tool:
#   1. build native engine
#   2. three-way correctness verification (sample roll + 720 orderings + fuzz)
#   3. unit tests (exact geometry + independent rigorous oracle)
#   4. 128 layers x 600k pieces performance / ratio / memory gates
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "== [1/4] build native engine =="
./scripts/build_native.sh

echo "== [2/4] correctness verification =="
python3 -m fabric_nesting.cli verify

echo "== [2b] native per-layer cut ids on the sample roll =="
python3 -m fabric_nesting.cli sample

echo "== [3/4] unit tests =="
python3 -m unittest discover -s tests -v

echo "== [4/4] benchmark gates =="
python3 -m fabric_nesting.cli bench --runs 3

echo
echo "ALL CHECKS PASSED. Report: $ROOT/reports/benchmark_report.json"
