# WINNF-XCVR: Transceiver facility, first slice (status)

Package 2 of docs/review/07-winnf-facilities-gap-analysis.md section 6. WaveForge's own names
throughout; concepts aligned with WInnForum TS-0008 (Transceiver Facility PIM). No text of the
specification is copied; section numbers only.

Status: in progress (19:52 UTC). Items 1-3 done and green; items 4-6 next.

## Implemented

1. **Library interfaces and component** `library/components/transceiver.json`:
   - 14 messages `Xcvr*` (sample block with burst id, first-sample index, `time_ns` stamp,
     burst flags; burst request/stop/ack; tune request/ack; gain lock; silence; reset; time
     query/reply; event; error; gain report);
   - 8 interfaces `XcvrSamples`, `XcvrBurstControl` (create, stop), `XcvrTuning` (tune,
     lock_gain), `XcvrManagement` (reset, silence), `XcvrTime`, `XcvrEvents`, `XcvrErrors`,
     `XcvrGain`;
   - device `Transceiver` with ports tx0, rx0, burst, tuning, mgmt, time and optional events,
     errors, gain; 12 capability properties (read-only, `allocation`/`query` kinds; `full_duplex`
     is `query` only because `allocation` needs an integer), 2 host-model parameters
     (`min_lead_time_ns`, `loopback_delay_ns`) and 8 counters; implementations `linux_c` and
     `rtos_c`.
2. **C model** `library/user/Transceiver/` (shared `Transceiver_logic.h`, hook files for Linux
   and RTOS): bursts now / relative / absolute with interval overlap check; late requests
   refused (status -2) with `XcvrError` code 1; strobed creation refused as not supported;
   transmit blocks held until air time (burst start + index / rate) and looped back on rx0
   stamped air time + loopback delay; late blocks are underflows (code 2); rx queue full is an
   overflow (code 3); stop (at once or after N samples), reset, radio silence; tune with
   presets, quantisation (1 kHz carrier, 500 mdB gain), apply now / at a time / store only, late
   tuning (code 5); gain lock with `XcvrGainReport`; time access (now, last burst start);
   events for start/stop/silence/reset/tuning. Transceiver time = terminal time read with
   `wf_time_now(WF_TB_TERMINAL)` (package WINNF-TIME API); the model also publishes
   `WF_TB_XCVR0` as the identity map of terminal time (time_coupling 2).
   Unit tests `library/user/Transceiver/test_Transceiver.c` (13 tests: quantisation, bad
   values, timed and late tuning, gain lock, now/relative/absolute, late burst, exact
   loopback stamps, underflow, silence, reset, stop, time access, rx overflow), deterministic
   through a clock override in the state.
3. **Example and template** `examples/transceiver_loopback/` (model + user logic; the
   Transceiver files are byte-identical copies of the library ones, checked by a test) and
   `library/templates/6_transceiver_loopback.json` (points at the example). The application
   `XcvrLoopbackApp` tunes, creates an immediate burst whose second block is sent late on
   purpose (underflow), reads T0, creates a receive burst, 8 bursts at absolute times
   T0 + 20 ms + k * 2 ms, one relative (+1 ms after the previous) and one in the past (refused
   late), checks every returned stamp exactly and the content, then exercises silence, stop,
   reset and the last-start time, and declares the verdict.

## Tests run (exact results)

- `python3 -m wf validate examples/transceiver_loopback/model.json`: 0 errors, 0 warnings.
- `wf generate ... --deployment host_linux`, `wf build --strict`, `wf test --strict`:
  RESULT: PASS; component tests 2 passed (test_Transceiver 48 tests, 0 failed; test_XcvrLoopbackApp
  37 tests, 0 failed), system acceptance passed, dropped 0, heap violations 0.
- `python3 -m pytest tests/tooling/test_transceiver_loopback.py -q`: 7 passed.
- `python3 -m pytest tests/studio/test_studio_library.py -q`: 10 passed (transceiver fragment included).
- `python3 -m pytest tests/studio/test_studio_v2.py -k transceiver_loopback`: 1 passed (template
  created through the Studio API, generated, built, run; every connection carried traffic).

## Hardware-dependent (not done, not faked)

No RF front end is driven. A real AD9361 / RFDC driver, measured tuning durations, lead times
and stamping uncertainty need hardware; the capability values in the library entry are
host-model values.
