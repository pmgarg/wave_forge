#!/usr/bin/env bash
# WaveForge showcase video: one command, from a clean checkout to OUT_DIR/waveforge-showcase.mp4.
#
#   scripts/showcase_video/make_video.sh OUT_DIR
#
# Assumes `pip install -e .` and the third-party fetch scripts (third_party/fetch_freertos.sh,
# third_party/fetch_sca41_reference.sh) have been run, and that Node with Playwright/Chromium,
# ffmpeg, CMake, Ninja, omniORB and Verilator are installed.
#
# Steps:
#   1. capture.py   runs every command the video shows, for real, and stores the transcripts
#   2. tts.py       synthesises the narration of every beat (Kokoro, offline; cached)
#   3. record.cjs   records each scene in Chromium: the real Studio, terminal replays, code views
#   4. assemble.py  trims and joins the scenes, lays the narration, burns the captions, writes
#                   the .srt, chapters.txt and narration.md
#
# Environment:
#   WF_VIDEO_VOICE   Kokoro voice (default am_michael; e.g. af_heart, bm_george)
#   WF_VIDEO_CACHE   model cache (default ~/.cache/waveforge-video)
#   WF_VIDEO_WORK    intermediate files (default OUT_DIR/.work); large, never committed
#   WF_VIDEO_PORT    Studio port used while recording (default: a free port)
#   WF_VIDEO_SCENES  record only these scene ids (space separated), for iterating on one scene
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: $0 OUT_DIR" >&2
  exit 2
fi
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
mkdir -p "$1"
OUT="$(cd "$1" && pwd)"
WORK="${WF_VIDEO_WORK:-$OUT/.work}"
CACHE="${WF_VIDEO_CACHE:-$HOME/.cache/waveforge-video}"
VOICE="${WF_VIDEO_VOICE:-am_michael}"
MODEL_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
mkdir -p "$WORK" "$CACHE"

say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }

say "0. Tools"
for tool in wf node ffmpeg ffprobe cmake ninja python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 3; }
done
node -e "require('playwright')" 2>/dev/null || { echo "missing: the Node package playwright" >&2; exit 3; }
if ! python3 -c "import kokoro_onnx, soundfile" 2>/dev/null; then
  echo "installing kokoro-onnx and soundfile (text to speech, offline)"
  python3 -m pip install --quiet kokoro-onnx soundfile
fi
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
  if [ ! -s "$CACHE/$f" ]; then
    echo "fetching $f into $CACHE"
    curl -fL --retry 3 -o "$CACHE/$f.part" "$MODEL_URL/$f"
    mv "$CACHE/$f.part" "$CACHE/$f"
  fi
done
PORT="${WF_VIDEO_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')}"
echo "repo $REPO"
echo "work $WORK, voice $VOICE, Studio port $PORT"

say "1. Run the commands of the video and capture their output"
python3 "$HERE/capture.py" "$REPO" "$WORK" "$PORT"

say "2. Narration ($VOICE)"
python3 "$HERE/tts.py" "$HERE/storyboard.json" "$WORK/audio-$VOICE" "$CACHE" "$VOICE"

say "3. Record the scenes"
rm -rf "$WORK/clips"
# shellcheck disable=SC2086
node "$HERE/record.cjs" "$WORK" "$WORK/clips" "$HERE/storyboard.json" "$WORK/audio-$VOICE/durations.json" "$PORT" ${WF_VIDEO_SCENES:-}

say "4. Assemble"
python3 "$HERE/assemble.py" "$HERE/storyboard.json" "$WORK/clips" "$WORK/audio-$VOICE" "$OUT" "$WORK/assemble"

say "5. Check"
python3 - "$OUT/waveforge-showcase.mp4" <<'EOF'
import json, subprocess, sys
info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", sys.argv[1]],
                                 capture_output=True, text=True, check=True).stdout)
v = next(s for s in info["streams"] if s["codec_type"] == "video")
a = [s for s in info["streams"] if s["codec_type"] == "audio"]
fmt = info["format"]
print(f"video  {v['codec_name']} {v['width']}x{v['height']} {v['pix_fmt']} {float(v['duration']):.2f} s")
if a:
    print(f"audio  {a[0]['codec_name']} {a[0]['sample_rate']} Hz {int(a[0].get('bit_rate', 0)) // 1000} kb/s {float(a[0]['duration']):.2f} s")
    diff = abs(float(a[0]["duration"]) - float(v["duration"]))
    print(f"audio/video duration difference {diff:.3f} s -> {'ok' if diff < 0.2 else 'MISMATCH'}")
else:
    print("audio  MISSING")
print(f"file   {int(fmt['size']) / 1e6:.1f} MB, {float(fmt['duration']) / 60:.2f} min")
EOF
echo
echo "video     $OUT/waveforge-showcase.mp4"
echo "captions  $OUT/waveforge-showcase.srt"
echo "script    $OUT/narration.md"
echo "chapters  $OUT/chapters.txt"
