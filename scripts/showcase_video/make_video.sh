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
#   2. tts.py       synthesises the narration of every beat through tts_engine.py; cached by
#                   sha256 of (engine, model, voice, text); cost to OUT_DIR/tts-cost.txt
#   3. record.cjs   records each scene in Chromium: the real Studio, terminal replays, code views
#   4. assemble.py  trims and joins the scenes, lays the narration, burns the captions, writes
#                   the .srt, chapters.txt and narration.md
#
# Environment:
#   WF_VIDEO_TTS        speech engine: openrouter (default; needs network, the proxy injects the key),
#                       kokoro (offline fallback) or cmd (WF_VIDEO_TTS_CMD with {text} and {wav});
#                       tts_engine.py is the one function that turns text into a wav
#   WF_VIDEO_TTS_MODEL  OpenRouter model (default openai/gpt-audio)
#   WF_VIDEO_VOICE      voice (default cedar for openrouter, am_michael for kokoro)
#   WF_VIDEO_CACHE      speech cache and Kokoro models (default ~/.cache/waveforge-video)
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
TTS="${WF_VIDEO_TTS:-openrouter}"
export WF_VIDEO_TTS="$TTS" WF_VIDEO_CACHE="$CACHE"
AUDIO="$WORK/audio"
MODEL_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
mkdir -p "$WORK" "$CACHE"

say() { printf '\n\033[1m== %s ==\033[0m\n' "$*"; }

say "0. Tools"
for tool in wf node ffmpeg ffprobe cmake ninja python3; do
  command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 3; }
done
node -e "require('playwright')" 2>/dev/null || { echo "missing: the Node package playwright" >&2; exit 3; }
python3 -c "import soundfile, numpy" 2>/dev/null || python3 -m pip install --quiet soundfile numpy
if [ "$TTS" = kokoro ]; then
  if ! python3 -c "import kokoro_onnx" 2>/dev/null; then
    echo "installing kokoro-onnx (text to speech, offline)"
    python3 -m pip install --quiet kokoro-onnx soundfile
  fi
  for f in kokoro-v1.0.onnx voices-v1.0.bin; do
    if [ ! -s "$CACHE/$f" ]; then
      echo "fetching $f into $CACHE"
      curl -fL --retry 3 -o "$CACHE/$f.part" "$MODEL_URL/$f"
      mv "$CACHE/$f.part" "$CACHE/$f"
    fi
  done
fi
PORT="${WF_VIDEO_PORT:-$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')}"
echo "repo $REPO"
echo "work $WORK, speech engine $TTS, Studio port $PORT"

say "1. Run the commands of the video and capture their output"
python3 "$HERE/capture.py" "$REPO" "$WORK" "$PORT"

say "2. Narration ($TTS)"
rm -rf "$AUDIO"
python3 "$HERE/tts.py" "$HERE/storyboard.json" "$AUDIO" "$CACHE" "$OUT/tts-cost.txt"

say "3. Record the scenes"
rm -rf "$WORK/clips"
# shellcheck disable=SC2086
node "$HERE/record.cjs" "$WORK" "$WORK/clips" "$HERE/storyboard.json" "$AUDIO/durations.json" "$PORT" ${WF_VIDEO_SCENES:-}

say "4. Assemble"
python3 "$HERE/assemble.py" "$HERE/storyboard.json" "$WORK/clips" "$AUDIO" "$OUT" "$WORK/assemble"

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
echo "script    $OUT/narration.md, per scene in $OUT/narration/scene_XX.txt"
echo "tts cost  $OUT/tts-cost.txt"
echo "chapters  $OUT/chapters.txt"
