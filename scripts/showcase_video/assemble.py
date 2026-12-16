#!/usr/bin/env python3
"""Assemble the recorded scenes into the showcase video, with narration, captions and chapters.

    assemble.py STORYBOARD CLIPS AUDIO OUT_DIR TMP

Reads CLIPS/<scene>.webm and CLIPS/<scene>.json (record.cjs) and AUDIO/<beat>.wav (tts.py). Writes
OUT_DIR/waveforge-showcase.mp4 (H.264 yuv420p + AAC 128k, faststart, captions burned into a bar below
the picture), OUT_DIR/waveforge-showcase.srt (the same captions, same timings), OUT_DIR/chapters.txt
and OUT_DIR/narration.md (the speaker script with timestamps).
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

W, H, PIC_H = 1600, 900, 790
FPS = 30
BAR = "0x0b0e15"


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def ts_srt(t):
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def ts_ass(t):
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ts_mm(t):
    s = int(t)
    return f"{s // 60:02d}:{s % 60:02d}"


def main() -> int:
    board = json.loads(Path(sys.argv[1]).read_text())
    clips, audio, out, tmp = (Path(a) for a in sys.argv[2:6])
    out.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    beats_text = {b["id"]: b for s in board["scenes"] for b in s["beats"]}

    # ---- 1. one segment per scene: trim to the kept frames, picture on top, caption bar below
    segs, scenes, offset = [], [], 0.0
    for spec in board["scenes"]:
        meta_path = clips / f"{spec['id']}.json"
        if not meta_path.exists():
            print(f"[assemble] scene {spec['id']} was not recorded; left out")
            continue
        meta = json.loads(meta_path.read_text())
        dur = round(meta["duration"] * FPS) / FPS
        seg = tmp / f"{spec['id']}.mp4"
        ff("-ss", f"{meta['trim_start']:.3f}", "-i", meta["video"],
           "-vf", f"fps={FPS},scale={W}:{PIC_H},tpad=stop_mode=clone:stop_duration=3,pad={W}:{H}:0:0:color={BAR},setsar=1",
           "-t", f"{dur:.3f}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p", str(seg))
        segs.append(seg)
        scenes.append({"id": spec["id"], "title": spec["title"], "start": offset, "end": offset + dur,
                       "beats": [dict(b, gstart=offset + b["start"], gend=offset + b["end"]) for b in meta["beats"]]})
        offset += dur
        print(f"[assemble] {spec['id']:11s} {dur:6.1f} s", flush=True)
    total = offset
    (tmp / "concat.txt").write_text("".join(f"file '{s}'\n" for s in segs))
    ff("-f", "concat", "-safe", "0", "-i", str(tmp / "concat.txt"), "-c", "copy", str(tmp / "picture.mp4"))

    # ---- 2. the narration track: each beat's speech starts with its caption
    rate = 24000
    track = np.zeros(int((total + 1) * rate), dtype=np.float32)
    for sc in scenes:
        for b in sc["beats"]:
            wav = audio / f"{b['id']}.wav"
            if not wav.exists():
                continue
            data, r = sf.read(wav, dtype="float32")
            if data.ndim > 1:
                data = data.mean(axis=1)
            assert r == rate, f"{wav}: {r} Hz"
            i = int(round(b["gstart"] * rate))
            room = min(len(data), int((b["gend"] - b["gstart"]) * rate), len(track) - i)
            track[i:i + room] += data[:room]
    track = track[: int(round(total * rate))]
    peak = float(np.max(np.abs(track))) or 1.0
    track *= min(1.0, 0.92 / peak)
    sf.write(tmp / "narration.wav", track, rate)

    # ---- 3. captions: ASS for the burned-in bar, SRT with the same events
    events = [(b["gstart"], b["gend"], beats_text[b["id"]]["caption"]) for sc in scenes for b in sc["beats"]]
    ass = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
           "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
           "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
           "Style: Cap,Inter,31,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,60,60,0,1",
           "Style: Tag,Inter,17,&H00B0A08A,&H00B0A08A,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,9,20,24,0,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ass.append(f"Dialogue: 1,{ts_ass(0)},{ts_ass(total)},Tag,,0,0,0,,{{\\pos(1585,797)\\an9}}WaveForge")
    for a, b, text in events:
        ass.append(f"Dialogue: 0,{ts_ass(a)},{ts_ass(b)},Cap,,0,0,0,,{{\\an5\\pos({W // 2},{PIC_H + (H - PIC_H) // 2 + 6})}}{text}")
    (tmp / "captions.ass").write_text("\n".join(ass) + "\n")
    srt = []
    for n, (a, b, text) in enumerate(events, 1):
        srt += [str(n), f"{ts_srt(a)} --> {ts_srt(b)}", text, ""]
    (out / "waveforge-showcase.srt").write_text("\n".join(srt))

    # ---- 4. chapters (text and embedded) and the speaker script
    (out / "chapters.txt").write_text("".join(f"{ts_mm(sc['start'])} {sc['title']}\n" for sc in scenes))
    meta = [";FFMETADATA1", f"title={board['title']}", ""]
    for sc in scenes:
        meta += ["[CHAPTER]", "TIMEBASE=1/1000", f"START={int(sc['start'] * 1000)}", f"END={int(sc['end'] * 1000)}", f"title={sc['title']}", ""]
    (tmp / "chapters.ffmeta").write_text("\n".join(meta))
    md = [f"# {board['title']}", "", "Speaker script by scene, with timestamps in the video.",
          "The recorded voice-over reads exactly these lines; the captions on screen are shorter summaries.", ""]
    for sc in scenes:
        md += [f"## {ts_mm(sc['start'])}–{ts_mm(sc['end'])} {sc['title']}", ""]
        for b in sc["beats"]:
            t = beats_text[b["id"]]
            md += [f"- **{ts_mm(b['gstart'])}** {t['say']}", f"  - caption: _{t['caption']}_"]
        md.append("")
    (out / "narration.md").write_text("\n".join(md))
    # The spoken text of every scene on its own, to re-synthesise it separately.
    ndir = out / "narration"
    ndir.mkdir(exist_ok=True)
    for f in ndir.glob("scene_*.txt"):
        f.unlink()
    for n, spec in enumerate(board["scenes"], 1):
        (ndir / f"scene_{n:02d}.txt").write_text("\n\n".join(b["say"] for b in spec["beats"]) + "\n")

    # ---- 5. the final encode: captions burned in, narration as AAC, chapters, faststart
    final = out / "waveforge-showcase.mp4"
    ff("-i", str(tmp / "picture.mp4"), "-i", str(tmp / "narration.wav"), "-i", str(tmp / "chapters.ffmeta"),
       "-map", "0:v", "-map", "1:a", "-map_metadata", "2", "-map_chapters", "2",
       "-vf", f"ass={tmp / 'captions.ass'}", "-c:v", "libx264", "-preset", "medium", "-crf", "24", "-pix_fmt", "yuv420p",
       "-profile:v", "high", "-r", str(FPS), "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-t", f"{total:.3f}",
       "-movflags", "+faststart", str(final))
    (tmp / "timeline.json").write_text(json.dumps({"total": total, "scenes": scenes}, indent=1))
    print(f"[assemble] {final}: {total:.1f} s, {final.stat().st_size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
