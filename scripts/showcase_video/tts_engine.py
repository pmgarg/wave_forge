#!/usr/bin/env python3
"""The one place where text becomes speech: synthesize(text, wav_path) -> (seconds, transcript, usage).

    tts_engine.py TEXT_FILE OUT_WAV          (command line: the same function)

The engine is chosen with WF_VIDEO_TTS:
  openrouter (default)  OpenRouter audio model (tts_openrouter.py). Model WF_VIDEO_TTS_MODEL (default
                        openai/gpt-audio), voice WF_VIDEO_VOICE (default cedar). The network proxy
                        injects the API key. Returns the model's transcript of what it said, and the
                        usage (with the cost) of the call.
  kokoro                Kokoro ONNX, offline fallback. Models kokoro-v1.0.onnx and voices-v1.0.bin in
                        WF_VIDEO_CACHE (default ~/.cache/waveforge-video); voice WF_VIDEO_VOICE
                        (default am_michael); speed WF_VIDEO_TTS_SPEED (default 1.0). No transcript.
  cmd                   any other engine: WF_VIDEO_TTS_CMD is a shell command with the placeholders
                        {text} (a file holding the text) and {wav} (the wav to write).
Any sample rate and channel count is accepted; the result is converted to 24 kHz mono.
To add an engine, add a function _engine_<name>(text, wav) returning (transcript, usage).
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
DEFAULT_VOICE = {"openrouter": "cedar", "kokoro": "am_michael"}
# The audio model is a chat model: tell it to read, word for word, and nothing else.
VERBATIM_STYLE = ("You are a voice-over narrator reading a script for a technical product demo video. "
                  "Read the script you are given aloud exactly as written, word for word, from the first word to the last. "
                  "Do not greet, do not add, drop, reorder or paraphrase any word, and say nothing else. "
                  "Letters written with spaces, such as S C A or R T O S, are spoken as separate letters. "
                  "Speak naturally and warmly, like an engineer presenting to colleagues, at a calm, clear pace.")
VERBATIM_USER = "Script:\n\n{text}"


def engine() -> str:
    return os.environ.get("WF_VIDEO_TTS", "openrouter")


def settings() -> dict:
    """The engine and its settings: with the text, the cache key of every synthesised beat."""
    name = engine()
    s = {"engine": name, "model": "", "voice": ""}
    if name == "openrouter":
        s["model"] = os.environ.get("WF_VIDEO_TTS_MODEL", "openai/gpt-audio")
        s["voice"] = os.environ.get("WF_VIDEO_VOICE", DEFAULT_VOICE[name])
    elif name == "kokoro":
        s["model"] = "kokoro-v1.0@" + os.environ.get("WF_VIDEO_TTS_SPEED", "1.0")
        s["voice"] = os.environ.get("WF_VIDEO_VOICE", DEFAULT_VOICE[name])
    elif name == "cmd":
        s["model"] = os.environ.get("WF_VIDEO_TTS_CMD", "")
    return s


def _engine_openrouter(text: str, wav: Path):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from tts_openrouter import speak
    s = settings()
    _, transcript, usage = speak(VERBATIM_USER.format(text=text), str(wav), model=s["model"], voice=s["voice"], style=VERBATIM_STYLE)
    return transcript, usage


def _engine_kokoro(text: str, wav: Path):
    global _kokoro
    import soundfile as sf
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        cache = Path(os.environ.get("WF_VIDEO_CACHE", Path.home() / ".cache" / "waveforge-video"))
        _kokoro = Kokoro(str(cache / "kokoro-v1.0.onnx"), str(cache / "voices-v1.0.bin"))
    samples, rate = _kokoro.create(text, voice=settings()["voice"], speed=float(os.environ.get("WF_VIDEO_TTS_SPEED", "1.0")), lang="en-us")
    sf.write(wav, samples, rate)
    return None, None


def _engine_cmd(text: str, wav: Path):
    template = os.environ.get("WF_VIDEO_TTS_CMD")
    if not template:
        raise SystemExit("WF_VIDEO_TTS=cmd needs WF_VIDEO_TTS_CMD, a command with {text} and {wav}")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write(text)
    try:
        subprocess.run(template.format(text=shlex.quote(f.name), wav=shlex.quote(str(wav))), shell=True, check=True)
    finally:
        os.unlink(f.name)
    return None, None


def synthesize(text: str, wav_path):
    """Speak `text` into `wav_path` (24 kHz mono wav). Returns (seconds, transcript or None, usage or None)."""
    import soundfile as sf
    wav = Path(wav_path)
    fn = globals().get(f"_engine_{engine()}")
    if fn is None:
        raise SystemExit(f"unknown WF_VIDEO_TTS engine '{engine()}'")
    raw = wav.with_suffix(".raw.wav")
    transcript, usage = fn(text, raw)
    info = sf.info(raw)
    if info.samplerate == RATE and info.channels == 1:
        raw.replace(wav)
    else:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw), "-ac", "1", "-ar", str(RATE), str(wav)], check=True)
        raw.unlink()
    return sf.info(wav).duration, transcript, usage


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: tts_engine.py TEXT_FILE OUT_WAV")
    secs, tr, usage = synthesize(Path(sys.argv[1]).read_text(), sys.argv[2])
    print(f"{secs:.2f} s; transcript: {tr}; usage: {usage}")
