# WINNF-TIME2: Time Service, package 2 (status)

Status: in progress (last update 20:55 UTC). Items 1 (shared time table), 2 (sync estimator and
drift simulation) and 3 (ns frame stamps) implemented and tested; items 4 (`time` type) and 5
(SCA-facing time) in progress.
Spec: docs/review/07-winnf-facilities-gap-analysis.md, rows S1, S7, S11, S12; follows on from
docs/review/wp/WINNF-TIME.md. TS-3004-aligned; no third party has checked it.

## Done so far

1. Shared time table (S1/S11): `runtime/include/wf/wf_time_ext.h` (`wf_time_shared_open/close/active`),
   `runtime/transports/wf_time_shm.c`, table indirection in `runtime/src/wf_time.c`. Deployment option
   `"time": {"shared": true}` (schema), IR `time.owner_process`, rule `E-TIME-02` (host only), generated
   `wf_main` step `time_shared`. Tests: `runtime/tests/test_time_shared.c`, `tests/native/test_time_shared.py`
   (host_split-style fixture `tests/native/fixtures/time_shared`, Linux provider, RTOS reader).
2. Sync estimator and drift simulation (S12): `wf_time_sync_estimate/apply`, `wf_time_sim_*` in
   `runtime/src/wf_time_sync.c`.
3. ns stamps (S7): frame header flag `WF_FRAME_F_STAMP_NS` in the unused `flags` word; sender and
   ingress use it; `wf_time_msg_stamp` in handlers. Tests: `runtime/tests/test_time_stamps.c`.
