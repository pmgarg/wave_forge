# WINNF-XCVR: Transceiver facility, first slice (status)

Package 2 of docs/review/07-winnf-facilities-gap-analysis.md, section 6. WaveForge's own names
throughout; the concepts are aligned with WInnForum TS-0008 (Transceiver Facility PIM). No text
of the specification is copied: section numbers only.

Status (20:30 UTC, final unless noted): items 1-5 done and green; item 6 partly done (time-gate RTL and its
Verilator testbench; no FPGA implementation of the Transceiver component).

## Implemented

1. **Library interfaces and component**, `library/components/transceiver.json`:
   - 14 messages `Xcvr*`: sample block (channel, flags burst start/end/time valid, burst id,
     block sequence, first-sample index, `time_ns` stamp, count, 512 x i16 IQ); burst request
     (now / relative / absolute / strobed, start, delay, length, tuning preset), stop, ack with
     status codes; tune request (apply now / at a time / store only) and ack with the
     quantised values; gain lock; silence; reset; time query and reply; event; error
     (late start, underflow, overflow, overlap, late tuning, unknown burst, not supported, bad
     parameter, silenced); gain report.
   - 8 interfaces: `XcvrSamples`, `XcvrBurstControl` (create, stop), `XcvrTuning` (tune,
     lock_gain), `XcvrManagement` (reset, silence), `XcvrTime`, `XcvrEvents`, `XcvrErrors`,
     `XcvrGain`.
   - Device `Transceiver`: ports tx0, rx0, burst, tuning, mgmt, time and optional events,
     errors, gain. 12 read-only capability properties with kinds `allocation`/`query`
     (`full_duplex` is `query` only, because `allocation` needs an integer). 2 host-model
     parameters (`min_lead_time_ns`, `loopback_delay_ns`), the channel-group states `tx_state` and
     `rx_state` (0 idle, 1 tuning, 2 processing) and 8 counters.
   - Implementations `linux_c` and `rtos_c`. Each has a one-shot timer `due` (mode `oneshot`,
     timebase `terminal`, from WINNF-TIME) and a periodic backstop timer `gate`.
2. **C model**, `library/user/Transceiver/`: the logic is shared in `Transceiver_logic.h`,
   with hook files for Linux and RTOS.
   - Bursts can start now, relative to the previous burst or at an absolute time, with an
     interval overlap check (across both directions when `full_duplex` is false).
   - A late request is refused with status -2 and reported as `XcvrError` code 1. Strobed
     creation is refused as not supported.
   - Transmit blocks are held until their air time (burst start + index / rate), then looped
     back on rx0 stamped with air time + loopback delay.
   - A late block is an underflow; a full receive queue or hold buffer is an overflow.
   - Stop (at once or after N samples), reset and radio silence.
   - Tuning presets: carrier quantised to 1 kHz, gain to 500 mdB; applied now, at a time, or
     when a burst names the preset. Late tuning is refused and reported.
   - Gain lock with `XcvrGainReport`. Time access: now, or the start of the last burst.
   - Events are stamped in transceiver time.
   - Transceiver time is the terminal time, read with `wf_time_now(WF_TB_TERMINAL)`. Deadlines
     are armed with `Transceiver_due_start_at` (`wf_timer_start_at`). On start the model
     publishes `WF_TB_XCVR0` as the identity map of terminal time (`time_coupling` 2).
   - Unit tests, `library/user/Transceiver/test_Transceiver.c`, 15 tests: quantisation, bad
     values, timed and late tuning, gain lock, now/relative/absolute bursts, late burst,
     exact loopback stamps, underflow, silence, reset, stop, time access, rx overflow, channel
     group state, half duplex. They
     are deterministic through a clock override in the state, and run on POSIX (host_linux)
     and on the FreeRTOS simulator (host_split builds them against `rtos_c`).
3. **Example and template**: `examples/transceiver_loopback/` (model and user code) and
   `library/templates/6_transceiver_loopback.json`, which points at the example.
   - Deployments: `host_linux` (one process) and `host_split` (Transceiver `rtos_c` on the
     FreeRTOS simulator, application on Linux, `shm_ring`).
   - The Transceiver files in the example are byte-identical copies of the library files,
     and its definitions equal the library entry; a test checks both.
   - The application `XcvrLoopbackApp`:
     - tunes and locks the gain;
     - creates an immediate burst whose second block is sent late on purpose (underflow);
     - reads T0, then creates a receive burst, 8 bursts at absolute times
       T0 + 50 ms + k * 2 ms, one relative burst (+1 ms after the previous one) and one in the
       past (refused as late);
     - checks every returned stamp exactly, and the block content;
     - then exercises silence (a transmit burst is refused), stop, reset and the last start
       time, and declares the verdict.
   - The delivery lag is reported as informational host timing (`max_rx_lag_us`, about
     80 us on host_linux with the one-shot timer).
4. **RTOS model**: the `rtos_c` implementation (same logic) runs in `host_split`, and its unit
   tests run on the FreeRTOS simulator.
5. **Board-pack data**: an optional `rf_frontends[]` in `schemas/board-pack.schema.json`.
   - Fields: id, chip, qualification, `values` (host_model / nominal / imported / measured),
     description, channel counts, duplex, carrier, rate and gain ranges, tuning duration,
     stream bits, `control_path` (host_loopback_model / linux_iio / pl_registers /
     rfdc_driver), control and stream domains.
   - New pack rules in `host/wf/packsdk.py`. P-042: unique ids, known domains, ranges in
     order. P-043: `measured` needs a qualified pack, and a host model needs a host pack.
   - Entries:
     - `host_sim`: the loopback model, values `host_model`, equal to the library defaults
       (a test checks this);
     - `zcu102`: an AD9361 FMC entry, qualification illustrative, values `nominal`;
     - `zcu111`: an RFDC entry, qualification illustrative, values `nominal`.

     Unknown values (gain, tuning duration, stream width, RFDC carrier range) stay null.
6. **FPGA time gate (stretch, partial)**: `hdl/wf_axis_time_gate.sv`.
   - It holds a packet until `time_ns` reaches the start time carried in `s_tuser` (0: at
     once). `m_tuser` gives the release time.
   - A late packet is flagged and counted, and dropped when `drop_late` is set. Gaps in the
     source after release count as an underflow.
   - Verilator testbench `hdl/tb/tb_wf_axis_time_gate.cpp`, with a target in
     `hdl/tb/Makefile`. Cases: on time, start 0, late forwarded, inside the threshold, late
     dropped, underflow, 400 random packets with back-pressure, reset.
   - Lint is clean with `-Wall`. Mutation tests are in `tests/fpga/test_fpga_sim.py`.

## Gap table rows (docs/review/07 section 2.2)

| Row | Now | Note |
|---|---|---|
| T1 transceiver as platform component | Partial | library device with Linux/RTOS models; no RF driver, no FPGA implementation |
| T2 channels, duplex | Partial | one Tx and one Rx channel; `tx_channels`/`rx_channels`/`full_duplex` properties; half duplex refuses overlapping Tx/Rx bursts; no several channels per instance |
| T3 sample streaming | Partial | `XcvrSampleBlock` with first-sample index, `time_ns`, burst flags; no `stream` interface style, fixed block size |
| T4 burst creation and termination | Partial (software: now, relative, absolute, stop, late and overlap detection) | strobed creation refused; time gate RTL exists but not wired into a PL Transceiver |
| T5 tuning | Partial (host model: presets, timed retune, quantisation, late tuning) | no front-end driver |
| T6 gain | Partial | lock and time-stamped reports; no AGC model |
| T7 reset, radio silence | Covered in the host models | |
| T8 events, errors | Partial | vocabulary with codes and stamps; no per-error reaction policy |
| T9 transceiver time | Partial | time access (now, last start), `time_coupling`, `WF_TB_XCVR0`; no PL counter in the loop |
| T10 strobing | Missing | |
| T11 standard properties | Partial | standard property set exists; no `E-XCVR-01` compiler check against the pack |
| T12 range checks | Partial | done in the model logic with status codes, not generated |
| T13 channel state machine | Partial | `tx_state`/`rx_state` (idle, tuning, processing) as read-only properties; no RESETTING state, no state events |
| T14 deployment | unchanged (Covered in substance) | |
| T15 board-pack RF data | Covered (illustrative/nominal values) | real values need hardware imports |

## Files

New:
- `library/components/transceiver.json`
- `library/user/Transceiver/`: `Transceiver_state.h`, `Transceiver_logic.h`,
  `Transceiver_linux_c.c`, `Transceiver_rtos_c.c`, `test_Transceiver.c`
- `examples/transceiver_loopback/model.json`
- `examples/transceiver_loopback/user/`: `Transceiver/*` (copies of the library files) and
  `XcvrLoopbackApp/*`
- `library/templates/6_transceiver_loopback.json`
- `hdl/wf_axis_time_gate.sv`, `hdl/tb/tb_wf_axis_time_gate.cpp`
- `tests/tooling/test_transceiver_loopback.py`, `tests/packs/test_rf_frontends.py`
- this file

Edited (small, marked WINNF-XCVR):
- `schemas/board-pack.schema.json`: `rf_frontends`
- `host/wf/packsdk.py`: rules P-042/P-043, `_check_rf_frontends`, `format_pack` key
- `packs/boards/host_sim.json`, `zcu102.json`, `zcu111.json`: one `rf_frontends` entry each
- `hdl/tb/Makefile`: time-gate target
- `tests/packs/test_validate.py`: negative cases
- `tests/packs/test_new.py`: the scaffold key-order check ignores `rf_frontends`
- `tests/fpga/test_fpga_sim.py`: lint, testbench summary and mutation checks
- `tests/studio/test_studio_v2.py`: the template list includes `transceiver_loopback`

## Tests run (exact results)

- `python3 -m wf validate examples/transceiver_loopback/model.json`: 0 errors, 0 warnings, 0 notes.
- `wf generate` / `wf build --strict` / `wf test --strict` on the example:
  - `host_linux`: RESULT: PASS. Component tests 2 passed (test_Transceiver 50 tests, 0
    failed; test_XcvrLoopbackApp 37 tests, 0 failed). System acceptance passed, dropped 0,
    heap violations 0.
  - `host_split`: RESULT: PASS, with the same counts; the Transceiver tests run on the
    FreeRTOS simulator.
- `python3 -m wf pack validate` for `host_sim`, `zcu102`, `zcu111`: 0 errors, 0 warnings.
  `linux_fpga_generic`: 0 errors, 1 warning (P-032, its placeholder part; it was there before
  this package).
- `python3 -m pytest tests/tooling/test_transceiver_loopback.py`: 9 passed.
- `python3 -m pytest tests/studio/test_studio_library.py`: 10 passed.
- `python3 -m pytest tests/packs`: 206 passed, 1 skipped.
- `python3 -m pytest tests/core tests/packs` (20:28 UTC): 574 passed, 1 skipped, 1 failed. The
  failure is `test_fixed_build_targets_cover_the_cmake_template`: new `platform_baremetal_sim`
  targets from another package, not from this one.
- `python3 -m pytest tests/studio` (full run at 20:05 under load): 20 failed. Re-run at
  20:25: all 11 tests that had failed in test_studio_v2/test_studio_walkthrough pass. The
  failures came from another package's SCA template being rewritten during the run
  (`sca_demo_lifecycle.inc.tmpl` missing for a while).
- `python3 -m pytest tests/studio/test_studio_v2.py -k transceiver_loopback`: 1 passed. The
  template is created through the Studio API, generated, built and run, and every connection
  carries traffic.
- `python3 -m pytest tests/fpga/test_fpga_sim.py -k "library or time_gate"`: 10 passed.
  With `-k "lint or artifact"` (together with test_fpga_generate.py): 9 passed.
- `make -C hdl/tb OBJ_DIR=<scratch>` (time-gate target):
  `PASS tb_wf_axis_time_gate: cycles=18063 packets_out=405 late_pulses=2 errors=0`.

## What remains

- **Hardware-dependent (not done, not faked).** No RF front end is driven. These need
  hardware and imports from the vendor tools: an AD9361 driver through Linux IIO or an RFDC
  driver; measured tuning durations, lead times and stamping uncertainty; the real stream
  width; the FMC/RFDC IP. The capability values in the library entry are host-model values.
  The pack entries for zcu102 and zcu111 are illustrative, with nominal values.
- **FPGA implementation of the Transceiver** (stretch). A core that puts
  `wf_axis_time_gate` and `wf_time_counter` behind tx0/rx0. Control operations would need
  the AXI4-Lite mailbox, so `W-LINK-02` stays open.
- Not done:
  - strobed creation (T10); the RESETTING state and state events (T13);
  - per-error reaction policy, an AGC model, and several channels per instance;
  - the `stream` interface style;
  - the `E-XCVR-01` compiler rule that checks a Transceiver against the pack's
    `rf_frontends`;
  - an adapter to the official IDL.

## User-guide text (for docs/user-guide.md)

### Transceiver (bursts at absolute times)

The library entry `Transceiver` (`library/components/transceiver.json`) is a transceiver
device in WaveForge terms, aligned with the WInnForum Transceiver Facility. It has:

- sample blocks (`XcvrSampleBlock`) carrying the burst id, the first-sample index and a
  `time_ns` stamp;
- burst control: start now, after the previous burst, or at an absolute transceiver time;
  stop;
- tuning presets, gain lock, radio silence, reset and time access;
- time-stamped events and errors: late start, underflow, overflow, overlap, late tuning.

Its Linux and RTOS models are a digital loopback for host runs; no RF hardware is driven. A
transmitted block comes back on `rx0` stamped with its air time plus `loopback_delay_ns`. A
request whose start is earlier than now + `min_lead_time_ns` is refused and reported on
`errors`. Transceiver time is the terminal time of the time service (`wf_time_now`), and
deadlines use a one-shot `start_at` timer.

Start from the template "Transceiver bursts at absolute times"
(`examples/transceiver_loopback`). `wf test --strict` checks every stamp and the error
reports. Board packs may describe RF front ends in `rf_frontends[]`; the zcu102 (AD9361 FMC)
and zcu111 (RFDC) entries are illustrative, with nominal values only.
