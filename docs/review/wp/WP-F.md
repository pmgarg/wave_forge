# WP-F: Multi-node control plane, APU <-> R5 (status)

Status: in progress (21:00 UTC). Working: runtime control-message codec + agent + client
(`runtime/include/wf/wf_ctl.h`, `runtime/src/wf_ctl.c`, ctest `test_ctl` and `test_ctl_freertos` green),
`--control` agent hook in the RTOS process's `wf_main.c`, `RemoteResource` / `ControlLink` and
`sca_split_demo` for showcase `host_split` (18 steps OK, 0 heap violations on both processes).
Pending: pytest tests, `wf test --strict` re-check, final status text.
