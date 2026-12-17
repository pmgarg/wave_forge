# WaveForge showcase video

[`waveforge-showcase.mp4`](media/waveforge-showcase.mp4): 11 min 20 s, 1600x900 H.264, AAC audio, captions burned in and also as
`waveforge-showcase.srt`. Recorded on 17 December 2026 from the tag `showcase-final` (commit
3972e70) with `scripts/showcase_video/make_video.sh OUT_DIR`. Every command shown was run for real
at record time (`scripts/showcase_video/capture.py`); the terminal panels replay that output.

- sha256: `1b720bf880ba6b98e06be4eb406a1c5a48b5f82e324510b41ffc50898570d460`
- Narration: OpenRouter `openai/gpt-audio`, voice Cedar, 48 beats (646 s of speech); every clip
  transcribed back and compared with its script (0 differing words). No personal name is spoken or
  shown.
- In the repository: [`media/waveforge-showcase.mp4`](media/waveforge-showcase.mp4) (52 MB), with
  [captions](media/waveforge-showcase.srt), [chapters](media/chapters.txt) and the
  [illustrated user guide PDF](media/WaveForge-User-Guide.pdf). On GitHub, open the file and use
  "View raw" or the download button to play it.

## Chapters

```
00:00 Title
00:29 The problem and the idea
01:16 Studio: design
02:54 Studio: Generate, Build, Test, Run
03:32 The generated tree
04:22 The code
05:22 Build and test
05:48 The SCA layer
09:11 Move to the RTOS
10:10 Agent layer (optional)
10:44 Verified, and not claimed
```

The SCA layer (05:48 to 09:11) shows the generated descriptors (SAD, PRF), the generated IDL in
which each component interface inherits the SCA 4.1 CF interfaces, the generated C++ adapter of a
component, the generated `Resource` base class with the LifeCycle contract, the life-cycle and
device states, the 125 steps of `sca_demo`, and the same components over CORBA (omniORB).

The video describes WaveForge as SCA 4.1-aligned; it makes no compliance or certification claim,
and says that nothing has run on hardware.
