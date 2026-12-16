# WINNF-TIME: Time Service, package 1 (status)

Status: in progress. Spec: docs/review/07-winnf-facilities-gap-analysis.md §6 "Package 1" and
§3.2 (rows S1–S13). Design follows WInnForum TS-3004 concepts with WaveForge names.

## Done so far

- Runtime API (`runtime/include/wf/wf.h`, section "WINNF-TIME"), implementation
  `runtime/src/wf_time.c`, OSAL `wf_osal_now_ns` / `wf_osal_time_resolution_ns` (POSIX and
  FreeRTOS). Marker `docs/review/wp/WF-TIME-API-READY` written for package 2.
- One-shot timers (`wf_timer_config.oneshot`, appended) and `wf_timer_start_at`
  (`runtime/src/wf_context.c`); periodic semantics unchanged.
- `runtime/tests/test_time.c` in ctest (POSIX and FreeRTOS simulator), also clean under TSan.
- `hdl/wf_time_counter.sv` + `hdl/tb/tb_wf_time_counter.cpp` + Makefile target.
