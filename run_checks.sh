#!/usr/bin/env bash
# Full acceptance pipeline for the multi-layer fabric nesting tool:
#   1. build native engine
#   2. three-way correctness verification (sample roll + 720 orderings + fuzz)
#   3. unit tests (exact geometry + independent rigorous oracle)
#   4. lay-adjustment assistant: 20-order locked-pose reconciliation + gates
#   5. 128 layers x 600k pieces performance / ratio / memory gates
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "== [1/5] build native engine =="
./scripts/build_native.sh

echo "== [2/5] correctness verification =="
python3 -m fabric_nesting.cli verify

echo "== [2b] native per-layer cut ids on the sample roll =="
python3 -m fabric_nesting.cli sample

echo "== [3/5] unit tests =="
python3 -m unittest discover -s tests -v

echo "== [4/5] lay adjustment assistant review (20 orders x 30 plans) =="
python3 -m fabric_nesting.cli assistant-review --threads 4

echo "== [5/5] benchmark gates =="
python3 -m fabric_nesting.cli bench --runs 3

echo
echo "ALL CHECKS PASSED."
echo "  assistant report: $ROOT/reports/assistant_review.json"
echo "  benchmark report: $ROOT/reports/benchmark_report.json"
