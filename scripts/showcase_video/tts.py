#!/usr/bin/env python3
"""Synthesise the narration of every beat of the storyboard.

    tts.py STORYBOARD AUDIO_DIR CACHE_DIR COST_FILE

Speech comes from tts_engine.synthesize (engine chosen with WF_VIDEO_TTS, see tts_engine.py).
Every result is cached in CACHE_DIR/tts/<sha256 of engine, model, voice, text>.wav (+ .json with the
transcript and the usage), so a re-render only synthesises beats whose text or voice changed.
When the engine returns a transcript, it is compared with the text (case, punctuation, number
formatting and spelled-out letters ignored); more than MAX_DIFF differing words -> one retry, then
the difference is reported. Writes AUDIO_DIR/<beat>.wav, AUDIO_DIR/durations.json and COST_FILE.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tts_engine import settings, synthesize  # noqa: E402

MAX_DIFF = 3
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def spoken(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + spoken(n % 100))
    if n < 1000000:
        return spoken(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + spoken(n % 1000))
    return str(n)


def words(text: str) -> list[str]:
    t = text.lower().replace("’", "'")
    t = re.sub(r"(\d+)\.(\d+)", lambda m: f"{m.group(1)} point {' '.join(m.group(2))}", t)
    t = re.sub(r"\d+", lambda m: f" {spoken(int(m.group(0)))} ", t)
    t = re.sub(r"[-_/]", " ", t)
    t = re.sub(r"'s\b", "s", t)
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    out: list[str] = []
    for w in t.split():          # spelled-out letters: "s c a" and "sca" compare equal
        if len(w) == 1 and w not in ("a",) and out and out[-1].isalpha() and out[-1].startswith("#"):
            out[-1] += w
        elif len(w) == 1 and w != "a":
            out.append("#" + w)
        else:
            out.append(w)
    return [w.lstrip("#") for w in out]


def differing(text: str, transcript: str) -> int:
    a, b = words(text), words(transcript)
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    same = sum(m.size for m in sm.get_matching_blocks())
    return max(len(a), len(b)) - same


def cost_of(usage) -> float:
    if not usage:
        return 0.0
    return float(usage.get("cost") or 0.0)


def main() -> int:
    board, audio, cache, cost_file = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) / "tts", Path(sys.argv[4])
    audio.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    s = settings()
    durations, problems, spent, reused, made = {}, [], 0.0, 0, 0
    ledger = []
    for scene in json.loads(board.read_text())["scenes"]:
        for beat in scene["beats"]:
            text = beat["say"]
            key = hashlib.sha256(json.dumps([s["engine"], s["model"], s["voice"], text]).encode()).hexdigest()
            wav, meta_path = cache / f"{key}.wav", cache / f"{key}.json"
            if wav.exists() and meta_path.exists():
                meta = json.loads(meta_path.read_text())
                reused += 1
            else:
                meta = None
                for attempt in (1, 2):
                    seconds, transcript, usage = synthesize(text, wav)
                    spent += cost_of(usage)
                    made += 1
                    diff = differing(text, transcript) if transcript is not None else 0
                    meta = {"seconds": round(seconds, 3), "transcript": transcript, "usage": usage, "differing_words": diff,
                            "attempts": attempt, **s}
                    ledger.append(f"{beat['id']} attempt {attempt}: {seconds:.1f} s, cost {cost_of(usage):.4f}, differing words {diff}")
                    print(f"[tts] {beat['id']:4s} {seconds:5.1f}s diff={diff} cost={cost_of(usage):.4f}  {text[:60]}", flush=True)
                    if diff <= MAX_DIFF:
                        break
                meta_path.write_text(json.dumps(meta, indent=1))
            if meta.get("differing_words", 0) > MAX_DIFF:
                problems.append(f"{beat['id']}: {meta['differing_words']} words differ\n  text:       {text}\n  transcript: {meta['transcript']}")
            shutil.copyfile(wav, audio / f"{beat['id']}.wav")
            durations[beat["id"]] = {"seconds": meta["seconds"], "hash": key[:16]}
    (audio / "durations.json").write_text(json.dumps(durations, indent=1))
    total = sum(v["seconds"] for v in durations.values())
    # The cost of every call ever made for the cached beats, plus this run's calls.
    all_cost = sum(cost_of(json.loads(p.read_text()).get("usage")) for p in cache.glob("*.json"))
    report = [f"engine {s['engine']}, model {s['model']}, voice {s['voice']}",
              f"beats {len(durations)}, narration {total:.1f} s; synthesised now {made} call(s), reused from cache {reused}",
              f"cost of this run's calls: ${spent:.4f} (from the usage fields)",
              f"cost recorded for all cached clips: ${all_cost:.4f}",
              *ledger]
    if problems:
        report += ["", "TRANSCRIPT MISMATCHES after one retry:", *problems]
    cost_file.parent.mkdir(parents=True, exist_ok=True)
    cost_file.write_text("\n".join(report) + "\n")
    print("\n".join(report[:4]))
    for p in problems:
        print("[tts] WARNING", p, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
