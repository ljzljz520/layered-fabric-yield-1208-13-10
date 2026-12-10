#!/usr/bin/env bash
# Build the native C++17 batch census engine.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/build"
g++ -O3 -std=c++17 -shared -fPIC -pthread \
  "$ROOT/fabric_nesting/native/nls_core.cpp" \
  -o "$ROOT/build/libnls.so"
echo "[build] $ROOT/build/libnls.so"
