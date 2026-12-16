# WINNF-TIME2: Time Service, package 2 (status)

Status: all five items implemented and tested on the host (see "Test results"). Spec:
docs/review/07-winnf-facilities-gap-analysis.md, rows S1, S7, S11, S12; follows on from
docs/review/wp/WINNF-TIME.md. TS-3004-aligned; not assessed by a third party.

## Gap rows after this package

| Row | Before | Now | What covers it | What still needs hardware |
|---|---|---|---|---|
| S1 terminal time | Partial | Host: covered. Board: partial | One terminal clock per host (CLOCK_MONOTONIC) read by every process; with `"time": {"shared": true}` one time table for all processes of the deployment | The PL counter (`hdl/wf_time_counter.sv`) as the terminal time read by A53, R5 and PL; its MMIO read latency |
| S7 stamps | Partial | Covered | ns send stamps in the frame (`WF_FRAME_F_STAMP_NS`, compatible), `wf_time_msg_stamp` in handlers, `time` type for fields and properties | - |
| S11 time domains | Partial | Host: covered | Shared time table across Linux and FreeRTOS-simulator processes; `E-TIME-02` refuses it for target processes | Cross-processor time on a board |
| S12 sync | Missing | Partial (simulated) | `wf_time_sync_estimate/apply` (offset, rate, uncertainty from paired reads), `wf_time_sim_*` drift simulation (offset, ppm drift, read latency, jitter) | Real PS-PL / APU-RPU counter reads, PPS capture, GNSS/PTP sources |

## What was implemented

1. **Shared time table (S1/S11).** `runtime/include/wf/wf_time_ext.h` (`wf_time_shared_open/close/active`),
   `runtime/transports/wf_time_shm.c` (POSIX shm `/wf.time.<deployment>.<WF_RUN_ID>`, header with magic,
   layout, ABI, size and owner pid; stale objects of dead owners replaced), table indirection in
   `runtime/src/wf_time.c` (a writer that dies inside its write section is detected after 1 s and taken
   over). Deployment option `"time": {"shared": true}` (schemas/model.schema.json), IR `time.owner_process`
   (first Linux process), rule `E-TIME-02` (only host processes), generated `wf_main` step `time_shared`
   (opened before `link_up`, closed after unlink). Trust model: runtime/README.md and wf_time_ext.h.
2. **Simulated sync (S12).** `runtime/src/wf_time_sync.c`: least-squares offset and rate over paired reads,
   interrupted reads dropped, uncertainty = half the read window at the stamp + largest residual; applied
   with `wf_time_sync_apply` (rate kept); per-domain drift simulation (4 domains). Real PS-PL sync stays
   hardware-dependent.
3. **ns stamps (S7).** The frame header's `flags` word was always 0 and ignored by every receiver; bit 31
   (`WF_FRAME_F_STAMP_NS`) now marks bits 0..9 as the sub-µs rest of the send time. Old receivers read µs
   as before, old frames are read in µs, a damaged rest falls back to µs. The block tag keeps µs in bits
   0..53 and the rest in bits 54..63; `wf_time_msg_stamp` gives the stamp of the message being handled.
4. **`time` type.** Message fields and properties (`host/wf/time_types.py`, `resolve.py`, `lower.py`,
   native templates, docs backend, SCA IDL). Field: `wf_time` member, 16 wire bytes
   (`i64 ns | u32 uncertainty_ns | u16 timebase | u16 flags`), decoder refuses unknown timebase ids. Property:
   lowered to a struct of the four members, C type `wf_time` (static-asserted layout), values written as
   `{"ns": .., "timebase": "tai", "uncertainty_ns": ..}`; rule `E-PROP-07`. SCA: IDL struct
   `<Msg>_<field>_time`, PRF struct of four simples (ns declared `long`: the PRF has no 64-bit type).
5. **SCA-facing time.** `gen/sca/framework/include/wf_sca/TimeService.hpp` (template
   `host/wf/generators/sca/framework/templates/TimeService.hpp.tmpl`, planner `time_service.py`): the
   TS-3004 primitives getTerminalTime, getTerminalTimeRateUncertainty, getCurrentTAI/UTC,
   getLastUpdateTAI/UTC, provideTAI/UTC (taken only when better), set/getSpecificTime, with TimeValue,
   TimeUncertainty (Beyond/Unknown codes) and RateUncertainty. README section "Time service
   (TS-3004-aligned queries)". `sca_demo` steps (`sca_demo_time.inc`, hook in `sca_demo.cpp.tmpl` after the
   freeze point): terminal time, TAI before a reference, a simulated UTC reference from the host clock
   (estimated with `wf_time_sync_estimate`, 1 ms assumed accuracy), TAI and UTC with uncertainty, last
   update, a worse reference not taken, a specific time, the reference forgotten again. Not generated for
   `sca_split_demo` (multi-process deployments).

## Files

New: runtime/include/wf/wf_time_ext.h, runtime/src/wf_time_internal.h, runtime/src/wf_time_sync.c,
runtime/transports/wf_time_shm.c, runtime/tests/test_time_shared.c, runtime/tests/test_time_stamps.c,
host/wf/time_types.py, host/wf/generators/sca/framework/time_service.py,
host/wf/generators/sca/framework/templates/{TimeService.hpp.tmpl,sca_demo_time.inc.tmpl},
tests/native/test_time_shared.py, tests/native/test_time_type.py, tests/native/fixtures/{time_shared,time_type}/,
tests/sca/test_sca_time_type.py, tests/sca_framework/test_fw_time.py, tests/sca_framework/time_service_check.cpp.

Edited (small, marked WINNF-TIME2): runtime/src/{wf_time.c,wf_context.c,wf_mq.c,wf_conn.c,wf_ingress.c},
runtime/CMakeLists.txt, runtime/tests/CMakeLists.txt, runtime/tests/test_conn.c and test_freertos_sim.c
(frame `flags` checks allow the ns flag), runtime/README.md, schemas/model.schema.json, host/wf/resolve.py,
host/wf/lower.py, host/wf/agent/checks.py (E-TIME-02, E-PROP-07), host/wf/generators/native/view.py and
templates (wf_main, message.h, message_codec.c, component.h, test_component_gen.c),
host/wf/generators/docs/__init__.py, host/wf/generators/sca/code.py (IDL), framework/__init__.py and
readme.py (hooks), templates/sca_demo.cpp.tmpl (two hook lines), tests/runtime/test_runtime.py (test sets),
tests/sca_framework/fw_support.py (file sets), docs/contracts.md, docs/user-guide.md.

## Test results

Host only; nothing needs hardware. Last run of every package that covers the files touched:

- `pytest tests/runtime -q`: 11 passed, run twice (default, FreeRTOS simulator, POSIX-only, ASan+UBSan,
  TSan, aarch64 cross build run under qemu-aarch64, no-allocator checks). `test_time_shared`: 946 checks,
  `test_time_stamps`: 78 checks (POSIX, `_freertos`, `_baremetal`); also 8 runs each under qemu-aarch64.
  The sync checks now use bounds derived from the measured read windows plus injected-stamp cases, so they
  hold on emulated or loaded machines.
- `pytest tests/core tests/packs -q`: 617 passed, 1 skipped.
- `pytest tests/native -q`: 297 passed, 1 skipped, 2 failed in `test_cpp_pmr.py` (another package's
  template was missing mid-edit); those 2 pass on a rerun. Mine: `test_time_type.py` 80, `test_time_shared.py` 9.
- `pytest tests/sca tests/docs tests/agent -q`: 752 passed, 4 failed, all on the showcase `Controller`
  built-in test `tune_in_band` that another package is adding (examples/sca_showcase is being edited);
  not related to this package. `tests/sca/test_sca_time_type.py`: 9 passed.
- `pytest tests/sca_framework -q`: 556 passed (`test_fw_time.py` 17, `time_service_check.cpp` 49 checks).
- `pytest tests/sca_corba -q`: 61 passed.
- `wf test --strict`: examples/sca_showcase host_linux and host_split, examples/transceiver_loopback
  host_split: rc 0, heap violations 0, no shared memory left.

## User-guide text (added to docs/user-guide.md, "Time and transceivers")

A short list: `"time": {"shared": true}`, the `time` type and its value form, ns send stamps and
`wf_time_msg_stamp`, `wf_time_sync_estimate` with the drift simulation, and `wf_sca/TimeService.hpp`.

## Hardware-dependent (not done here)

- The PL time counter as the terminal time of A53, R5 and PL; reading it over MMIO and bounding that
  latency (the estimator is ready for the reads).
- A time table shared between processors (the shared table is host shared memory only; `E-TIME-02`).
- PPS capture, GNSS, PTP and NTP sources; the demo's UTC reference is the host clock, marked simulated.
