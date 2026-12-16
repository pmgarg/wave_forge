# WINNF-TIME: Time Service, package 1 (status)

Status: items 1–7 of the package plus compiler rule W-TIME-01 are implemented and tested on the
host (last update 20:25 UTC). Done.
Spec: docs/review/07-winnf-facilities-gap-analysis.md §6 "Package 1", gap rows S1–S13 in §3.2.
The design follows WInnForum TS-3004 concepts (Time Service Facility PIM) with WaveForge names.
WaveForge is TS-3004-aligned in these areas; no third party has checked it against the specification.

## What was implemented

1. **Runtime API** (`runtime/include/wf/wf.h`, section "WINNF-TIME", ABI 1, appended only).
   - Timebase ids `WF_TB_MONOTONIC`, `WF_TB_TERMINAL`, `WF_TB_TAI`, `WF_TB_UTC`,
     `WF_TB_SPECIFIC0 + n` (16), `WF_TB_XCVR0 + n` (16); `wf_time`, `wf_time_ref`;
     uncertainty codes `WF_TIME_UNCERTAINTY_{MAX_NS,BEYOND,UNKNOWN,UNDEFINED}`; flags; source ids.
   - `wf_time_now`, `wf_time_convert`, `wf_time_provide`, `wf_time_last_reference`,
     `wf_time_forget`, `wf_time_rate_uncertainty_ppb` / `_set_`, `wf_time_rate_ppb`,
     `wf_time_resolution_ns`, `wf_time_tai_utc_offset` / `_set_`, `wf_time_subscribe` /
     `wf_time_unsubscribe`, `wf_time_timebase_str`.
   - `runtime/src/wf_time.c`: static seqlock table per timebase (atomics only, no allocation,
     no data race under TSan); linear maps from terminal time with rate (ppb, optional estimate
     from successive references); TAI/UTC one joint estimate with a leap-second offset;
     uncertainty = reference + stamping (clock resolution) + rate uncertainty × elapsed.
   - OSAL: `wf_osal_now_ns`, `wf_osal_time_resolution_ns` (POSIX `CLOCK_MONOTONIC`;
     FreeRTOS simulator host clock; FreeRTOS target: tick count, resolution one tick).
   - Marker `docs/review/wp/WF-TIME-API-READY` for package 2.
2. **Timers at an absolute time**: `wf_timer_config.oneshot` (appended field) and
   `wf_timer_start_at` in `runtime/src/wf_context.c`. Periodic semantics unchanged
   (`test_context` green); `period_us == 0` still refused for periodic timers.
3. **Tests**: `runtime/tests/test_time.c`, in `WF_PORTABLE_TESTS` and `WF_TIMING_TESTS`
   (runs as `test_time` and `test_time_freertos`).
4. **PL time counter**: `hdl/wf_time_counter.sv` (64-bit ns, Q8.24 increment, LOAD only while
   disabled, TIME_LO read latches TIME_HI, PPS capture via 2-flop synchroniser, strobe capture,
   one-shot alarm, STATUS W1C, VERSION) + `hdl/tb/tb_wf_time_counter.cpp` + Makefile target.
   The FPGA backend copies every `hdl/*.sv` into `gen/fpga/rtl/lib`, so two FPGA tests that
   listed the library files by name now derive the list from `hdl/*.sv`.
5. **Board packs**: optional `timebases[]` in `schemas/board-pack.schema.json` (fields of
   §4.2); rules P-040 (unique ids, readable_from names domains) and P-041 (pl_counter needs an
   FPGA domain; host_monotonic only on host packs) in `host/wf/packsdk.py`; `format_pack`
   writes one timebase per line. Entries in all four packs: host_sim `host_monotonic`,
   resolution 1 ns, rate uncertainty null, readable from apu/rpu/pl; zcu102, zcu111,
   linux_fpga_generic `pl_counter` with resolution, rate, counter_hz and mmio_base null.
6. **Model**: optional `timer.mode` (`periodic`/`oneshot`) and `timer.timebase`
   (`monotonic`/`terminal`) in `schemas/model.schema.json`, carried by the native generator:
   `.oneshot = true` in the timer config, one-shots not started with the component and stopped
   at deactivate, `<Comp>_<timer>_start_at(self, const wf_time *)`, `<Comp>_<timer>_cancel`,
   `<COMP>_TIMER_<ID>_TIMEBASE`. A model without the new keys generates no new code.
6b. **Pack to runtime and compiler** (P3 items done early): the IR carries `board.timebases`
   when the pack declares them; the generated `wf_main` calls
   `wf_time_set_rate_uncertainty_ppb(N)` when the domain's terminal timebase states a rate
   (all four packs say null, so no generated output changes); compiler warning **W-TIME-01**
   (`host/wf/resolve.py`) when a connection with a deadline crosses domains that share no
   declared timebase (not judged when the pack has no `timebases`); explanation in
   `host/wf/agent/checks.py`, mention in `docs/design.md`.
7. **Library (stretch)**: `library/components/time_service.json` (`TimeService`, service;
   provides `references`, optional uses `notify`, interface `TimeReferences`) and
   `library/components/sim_gnss_source.json` (`SimGnssSource`, host simulation only), with
   reference logic in `library/user/TimeService/` and `library/user/SimGnssSource/`.

## TS-3004 / gap-table rows (docs/review/07 §3.2)

| Row | Status now | Note |
|---|---|---|
| S1 terminal time | PARTIAL | ns API, never stepped, non-decreasing; still per process on the host; RTOS resolution is the tick; one platform-wide terminal time needs the PL counter read by software (hardware) |
| S2 rate uncertainty | FULL (host) | `wf_time_rate_uncertainty_ppb`, pack `timebases[].rate_uncertainty_ppb`, TimeService property; value on a board must be measured |
| S3 system time TAI/UTC | FULL (host) | joint estimate, epoch 2000-01-01, leap-second offset, last reference |
| S4 standard time provision | PARTIAL | `wf_time_provide` + source ids + SimGnssSource; real GNSS/PPS/PTP need hardware |
| S5 reference notification | FULL (host) | `wf_time_subscribe`; TimeService `notify` port |
| S6 specific times | FULL | `WF_TB_SPECIFIC0 + n`, set and get through the same API |
| S7 time stamps / references | PARTIAL | `wf_time`, `wf_time_ref`; frame header still µs (ABI 1) |
| S8 accuracy reporting | FULL (host) | uncertainty model with reserved codes and saturation |
| S9 timers on terminal time | FULL | one-shot, `start_at`, model `mode`/`timebase` |
| S10 monotonic vs time of day | FULL | separate ids; conversion only through `wf_time_convert`; timers convert once when armed |
| S11 multiple time domains | PARTIAL | pack `timebases[].readable_from`, compiler warning W-TIME-01; domains are still separate clocks on a board |
| S12 distribution / PS–PL sync | MISSING | hardware (UG1085 check, offset/rate estimation by MMIO reads) |
| S13 FPGA delivery of terminal time | PARTIAL | counter RTL + Verilator TB; not yet wired to generated cores (`time_ns` input, `tuser` stamps) |

## Files changed

New: `runtime/src/wf_time.c`, `runtime/tests/test_time.c`, `hdl/wf_time_counter.sv`,
`hdl/tb/tb_wf_time_counter.cpp`, `tests/native/test_time_timers.py`,
`tests/native/fixtures/time_alarm/**`, `library/components/time_service.json`,
`library/components/sim_gnss_source.json`, `library/user/TimeService/**`,
`library/user/SimGnssSource/**`, `docs/review/wp/WF-TIME-API-READY`, this file.

Edited (small marked blocks): `runtime/include/wf/wf.h`, `runtime/include/wf/wf_osal.h`,
`runtime/src/wf_internal.h`, `runtime/src/wf_context.c`, `runtime/platform/posix/wf_osal_posix.c`,
`runtime/platform/freertos/wf_osal_freertos.c`, `runtime/CMakeLists.txt`,
`runtime/tests/CMakeLists.txt`, `runtime/README.md`, `hdl/tb/Makefile`,
`schemas/board-pack.schema.json`, `schemas/model.schema.json`, `host/wf/packsdk.py`,
`packs/boards/{host_sim,zcu102,zcu111,linux_fpga_generic}.json`,
`host/wf/generators/native/view.py`, native templates `component.h.j2`,
`component_internal.h.j2`, `component_gen.c.j2`, `assembly.c.j2`,
`host/wf/generators/native/templates/wf_main.c.j2`, `host/wf/resolve.py`,
`host/wf/agent/checks.py`, `docs/design.md`, `docs/contracts.md`,
`tests/fpga/test_fpga_generate.py`, `tests/fpga/test_fpga_sim.py`, `tests/packs/test_validate.py`,
`tests/packs/test_new.py`, `tests/runtime/test_runtime.py`. New test file `tests/core/test_time_rules.py`.

## Tests run (host, 19:40–20:25 UTC)

| Command | Result |
|---|---|
| `cmake -S runtime -B <scratch> && make -j2 && ctest -j2` | 28/28 passed (incl. `test_time`, `test_time_freertos`, `test_context`) |
| same build with `-DWF_SANITIZE=thread`, `tests/test_time`, `tests/test_context` | 207 / 1256 checks, 0 failures, 0 TSan warnings |
| `make -C hdl/tb OBJ_DIR=<scratch>` (VFLAGS `-j 2`) | 4 PASS lines, `tb_wf_time_counter: cycles=151274 latch_pairs=400 rate_changes=200 pps=20 strobes=50 alarms=20 errors=0` |
| `wf pack validate host_sim / zcu102 / zcu111 / linux_fpga_generic` | all exit 0 (linux_fpga_generic keeps its existing P-032 placeholder warning) |
| `pytest tests/core tests/packs tests/docs` | 598 passed, 1 skipped |
| `pytest tests/fpga` | 81 passed |
| `pytest tests/sca tests/sca_framework` | 682 passed |
| `pytest tests/studio tests/agent` | 366 passed (one earlier transient build failure of the sca_showcase template passed on rerun) |
| `pytest tests/native` | 136 passed, 1 skipped, 1 failed: `test_readme_names_the_c_library_calls_of_rtos_targets` wants `strncmp` named in the README; `strncmp` comes from `runtime/src/wf_event.c` / `wf_logsvc.c` (WP-B), not from this package |
| `pytest tests/runtime` | 8 passed, 3 failed: only because `test_events` (WP-B) is not yet in the expected test set of `tests/runtime/test_runtime.py`; `test_time` passes in the POSIX, ASan/UBSan and TSan configurations |
| `pytest tests/native/test_time_timers.py tests/core/test_time_rules.py` | 6 + 4 passed |
| `wf test OUT --strict`, ref_waveform host_linux | PASS, heap violations 0 |
| `wf test OUT --strict`, sca_showcase host_linux | PASS, heap violations 0 |
| `wf test OUT --strict`, tests/native/fixtures/time_alarm one | PASS, al.fired=3, al.early=0, heap violations 0 |

## What remains

- Hardware-dependent: PPS/GNSS/PTP sources, PS–PL time synchronisation, a terminal time
  shared by A53/R5/PL (reading the PL counter by MMIO), measured rate uncertainty and stamping
  latency on a board. Nothing of this is simulated as if it were real.
- Not done for time: the FPGA wrapper option that feeds `time_ns` into generated cores; drift
  simulation hook per domain; a `time` field type; a step in the generated `sca_demo`
  (no SCA-facing time API exists yet, so there is nothing honest to show there).
- `TimeService` is per process (the time table is process memory); a shared-memory table
  between domains (§4.4) is future work.

## User-guide text (for docs/user-guide.md)

> **Time service.** The runtime keeps several timebases (`wf.h`, "WINNF-TIME"): this domain's
> monotonic clock, terminal time (monotonic, never stepped), TAI and UTC (one system-time
> estimate, ns since 2000-01-01), 16 application-specific times and 16 transceiver times.
> `wf_time_now(tb, &t)` reads one with its uncertainty; `wf_time_convert` maps an instant
> between timebases; `wf_time_provide` gives TAI, UTC or a specific time a reference (value,
> terminal-time stamp, uncertainty). Until a timebase has a reference it reads as unknown
> (`WF_UNAVAILABLE`). A timer can fire once (`"mode": "oneshot"` in the model) and be armed at an
> absolute time with the generated `<Comp>_<timer>_start_at(self, &t)`; the time is converted
> once, when armed. Board packs describe their clocks in `timebases[]`. The library adds
> `TimeService` (feeds references into the runtime) and `SimGnssSource` (a host-only stand-in
> for a GNSS receiver). Real PPS, GNSS and PTP inputs need hardware and are not part of the
> host simulation; `hdl/wf_time_counter.sv` is the PL time counter, simulated in Verilator.
> The compiler warns (`W-TIME-01`) when a connection with a deadline crosses domains that share
> no timebase declared in the board pack.
