#!/usr/bin/env python3
"""The one place where text becomes speech: synthesize(text, wav_path).

    tts_engine.py TEXT_FILE OUT_WAV          (command line: the same function)

The engine is chosen with WF_VIDEO_TTS:
  kokoro (default)  Kokoro ONNX, offline and neural. Models kokoro-v1.0.onnx and voices-v1.0.bin in
                    WF_VIDEO_CACHE (default ~/.cache/waveforge-video); voice WF_VIDEO_VOICE (default
                    am_michael, e.g. af_heart, bm_george); speed WF_VIDEO_TTS_SPEED (default 1.0).
  cmd               any other engine: WF_VIDEO_TTS_CMD is a shell command with the placeholders
                    {text} (a file holding the text) and {wav} (the wav to write), for example
                    WF_VIDEO_TTS_CMD='piper --model en_US-lessac-high.onnx --output_file {wav} < {text}'.
Any sample rate and channel count is accepted; the result is converted to 24 kHz mono.
To add an engine, add a function _engine_<name>(text, wav) below.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

RATE = 24000
_kokoro = None


def engine_id() -> str:
    """Names the engine and its settings; part of the cache key of every synthesised beat."""
    name = os.environ.get("WF_VIDEO_TTS", "kokoro")
    if name == "kokoro":
        return f"kokoro|{os.environ.get('WF_VIDEO_VOICE', 'am_michael')}|{os.environ.get('WF_VIDEO_TTS_SPEED', '1.0')}"
    if name == "cmd":
        return f"cmd|{os.environ.get('WF_VIDEO_TTS_CMD', '')}"
    return name


def _engine_kokoro(text: str, wav: Path) -> None:
    global _kokoro
    import soundfile as sf
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        cache = Path(os.environ.get("WF_VIDEO_CACHE", Path.home() / ".cache" / "waveforge-video"))
        _kokoro = Kokoro(str(cache / "kokoro-v1.0.onnx"), str(cache / "voices-v1.0.bin"))
    samples, rate = _kokoro.create(text, voice=os.environ.get("WF_VIDEO_VOICE", "am_michael"),
                                   speed=float(os.environ.get("WF_VIDEO_TTS_SPEED", "1.0")), lang="en-us")
    sf.write(wav, samples, rate)


def _engine_cmd(text: str, wav: Path) -> None:
    template = os.environ.get("WF_VIDEO_TTS_CMD")
    if not template:
        raise SystemExit("WF_VIDEO_TTS=cmd needs WF_VIDEO_TTS_CMD, a command with {text} and {wav}")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(text)
    try:
        subprocess.run(template.format(text=shlex.quote(f.name), wav=shlex.quote(str(wav))), shell=True, check=True)
    finally:
        os.unlink(f.name)


def synthesize(text: str, wav_path) -> float:
    """Speak `text` into `wav_path` (24 kHz mono wav). Returns the duration in seconds."""
    import soundfile as sf
    wav = Path(wav_path)
    name = os.environ.get("WF_VIDEO_TTS", "kokoro")
    engine = globals().get(f"_engine_{name}")
    if engine is None:
        raise SystemExit(f"unknown WF_VIDEO_TTS engine '{name}'")
    raw = wav.with_suffix(".raw.wav")
    engine(text, raw)
    info = sf.info(raw)
    if info.samplerate == RATE and info.channels == 1:
        raw.replace(wav)
    else:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw), "-ac", "1", "-ar", str(RATE), str(wav)], check=True)
        raw.unlink()
    return sf.info(wav).duration


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: tts_engine.py TEXT_FILE OUT_WAV")
    print(f"{synthesize(Path(sys.argv[1]).read_text(), sys.argv[2]):.2f}")
