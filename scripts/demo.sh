#!/usr/bin/env bash
# WaveForge showcase: from model to a running, tested SCA-targeting waveform on Linux.
# Usage: scripts/demo.sh [deployment] [out-dir]      (default: host_linux, a fresh temp dir)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MODEL="$ROOT/examples/ref_waveform/model.json"
DEPLOYMENT="${1:-host_linux}"
if [ -n "${2:-}" ]; then
  OUT="$2"                                  # an output directory you asked for is kept
else
  DEMO_TMP="$(mktemp -d)"                   # otherwise everything goes to a temporary directory
  trap 'rm -rf "$DEMO_TMP"' EXIT            # that is removed when the script ends, however it ends
  OUT="$DEMO_TMP/$DEPLOYMENT"
fi

step() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }

step "1. Validate the model"
wf validate "$MODEL"

step "2. Deployments in this model"
wf deployments "$MODEL"

step "3. Generate code for deployment '$DEPLOYMENT'"
wf generate "$MODEL" --deployment "$DEPLOYMENT" --out "$OUT"

step "4. Generated structure"
(cd "$OUT" && find gen -type f | LC_ALL=C sort | sed 's/^/  /')

step "5. SCA output"
if [ -d "$OUT/gen/sca" ]; then
  (cd "$OUT/gen/sca" && find . -type f | LC_ALL=C sort | sed 's/^/  /')
else
  echo "  (no SCA output: standard is not sca or the SCA backend is not installed)"
fi

step "6. User code (never overwritten)"
(cd "$ROOT/examples/ref_waveform" && find user -type f | LC_ALL=C sort | sed 's/^/  /')

step "7. Build with the heap guard"
wf build "$OUT" --strict

step "8. Component tests and system run"
wf test "$OUT" --strict

step "Done"
if [ -n "${DEMO_TMP:-}" ]; then
  echo "Generated tree was in a temporary directory and is removed now."
  echo "To keep it: scripts/demo.sh $DEPLOYMENT <out-dir>"
else
  echo "Generated tree: $OUT"
fi
