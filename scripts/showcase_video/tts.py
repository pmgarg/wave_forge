#!/usr/bin/env python3
"""Synthesise the narration of every beat of the storyboard.

    tts.py STORYBOARD AUDIO_DIR

Speech comes from tts_engine.synthesize (engine chosen with WF_VIDEO_TTS, see tts_engine.py).
Writes AUDIO_DIR/<beat>.wav (24 kHz mono) and AUDIO_DIR/durations.json. A wav whose text and
engine settings are unchanged is reused, so a re-run only synthesises what changed.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tts_engine import engine_id, synthesize  # noqa: E402


def main() -> int:
    board, audio = Path(sys.argv[1]), Path(sys.argv[2])
    audio.mkdir(parents=True, exist_ok=True)
    index_path = audio / "durations.json"
    old = json.loads(index_path.read_text()) if index_path.exists() else {}
    engine = engine_id()
    out = {}
    for scene in json.loads(board.read_text())["scenes"]:
        for beat in scene["beats"]:
            key = hashlib.sha256(f"{engine}|{beat['say']}".encode()).hexdigest()[:16]
            wav = audio / f"{beat['id']}.wav"
            if old.get(beat["id"], {}).get("hash") == key and wav.exists():
                out[beat["id"]] = old[beat["id"]]
                continue
            seconds = synthesize(beat["say"], wav)
            out[beat["id"]] = {"hash": key, "seconds": round(seconds, 3)}
            print(f"[tts] {beat['id']:4s} {seconds:5.1f}s  {beat['say'][:70]}", flush=True)
            index_path.write_text(json.dumps({**old, **out}, indent=1))
    index_path.write_text(json.dumps(out, indent=1))
    print(f"[tts] {len(out)} beats, {sum(v['seconds'] for v in out.values()):.1f} s of narration, engine {engine}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
