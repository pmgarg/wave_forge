#!/usr/bin/env bash
# Build the illustrated WaveForge user guide: run every command of the guide, take the Studio screenshots,
# fill the Markdown from the real output and print it to HTML and PDF.
#
# Usage: scripts/make_illustrated_guide.sh OUT_DIR
#
# Writes docs/guide/user-guide-illustrated.md and docs/guide/images/*.png in the checkout, and
# OUT_DIR/WaveForge-User-Guide.pdf, OUT_DIR/WaveForge-User-Guide.html (+ OUT_DIR/images/).
# Scratch (the workspace the commands run in, captures, raw screenshots) goes to a temporary directory
# that is removed at the end, or to $WF_GUIDE_WORK, which is kept.
# Needs: wf installed from this checkout, gcc/cmake/ninja, Verilator, omniORB, the FreeRTOS kernel and
# the SCA reference copy in third_party/, Node with the playwright package and its Chromium, poppler's
# pdftotext, Python "markdown" (installed with pip when missing), ImageMagick (optional, shrinks the PNGs). Exits non-zero if a command did not end as the guide says, or a picture is missing.
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: $0 OUT_DIR" >&2
  exit 2
fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$1"
OUT="$(cd "$1" && pwd)"
if [ -n "${WF_GUIDE_WORK:-}" ]; then
  WORK="$WF_GUIDE_WORK"                     # kept: the workspace, captures and raw screenshots
  mkdir -p "$WORK"
else
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/wf-guide.XXXXXX")"
  trap 'rm -rf "$WORK"' EXIT                # removed when the script ends, however it ends
fi
export WF_HOME="$ROOT"

for tool in wf node pdftotext; do
  command -v "$tool" >/dev/null || { echo "make_illustrated_guide: '$tool' is not installed" >&2; exit 3; }
done
node -e "require('playwright')" 2>/dev/null || { echo "make_illustrated_guide: node cannot load playwright" >&2; exit 3; }
python3 -c "import markdown" 2>/dev/null || python3 -m pip install --quiet markdown

echo "== 1/3 run every command of the guide (workspace $WORK/ws)"
python3 "$ROOT/scripts/guide/capture.py" "$WORK"

echo "== 2/3 Studio screenshots (headless Chromium, 1440x900 at 2x)"
rm -rf "$WORK/img"
python3 "$ROOT/scripts/guide/shots.py" "$WORK" "$WORK/img"

echo "== 3/3 Markdown, HTML and PDF"
python3 "$ROOT/scripts/guide/build_guide.py" "$WORK" "$OUT"
