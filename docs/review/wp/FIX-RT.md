# FIX-RT: runtime review findings R14, R20, R11, F-27, n4, n5

Status: in progress (20:27 UTC).

## R14 loan ownership: implemented
- Block state word now carries a 24-bit loan tag (`runtime/src/wf_internal.h`, `wf_pool.c`).
- New tagged API `wf_loan`, `wf_pool_acquire_loan/release_loan`, `wf_conn_loan_tagged/commit_loan/cancel_loan`
  (`runtime/include/wf/wf.h`); stale handles refused with WF_INVALID and counted in `stale_loan_refused`
  (pool and connection stats, WF_RESULT connection entry).
- Pointer API unchanged (source compatible). Generated components get `<comp>_<port>_loan_tagged`,
  `_commit_loan`, `_cancel_loan`; the generated test harness holds tagged loans.
- Test: `runtime/tests/test_loan_tag.c` (POSIX and FreeRTOS simulator).
