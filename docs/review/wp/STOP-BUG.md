# STOP-BUG: "stop timeout" when a waveform is stopped while traffic runs

Status: root cause proven; fix in progress (this file is updated as work goes on).

## Root cause (with evidence)

The stop gate never timed out. The "timeout" came from the reference user logic.

- `AppSource_on_stop` (examples/ref_waveform) and `modem_stop` (examples/sca_showcase) return
  `WF_TIMEOUT` when they are stopped before every PDU or frame has come back ("stopped from
  outside before every PDU came back"). They use the return value of `on_stop` as the verdict
  of the run. The framework's documented contract (component.h, user_impl.c template, runtime
  README "Verdict of a run") says the opposite: an error from `on_stop` means "the stop went
  wrong, the component stays started"; the verdict goes through `<C>_report_result`.
- The manager does what the contract says: the stop "fails", the component stays RUNNING with
  its gate opened again, and the status is printed as "runtime status timeout" /
  "status failed at step stop (timeout)", which reads like a drain timeout of the runtime.
- gdb, `wf_apu_main --duration-ms 100` (ref_waveform host_linux): at the breakpoint in
  `AppSource_on_stop`, `calls_in_progress = 0`, `gate_closed = 1` (the drain had succeeded),
  `finish` -> `Value returned is WF_TIMEOUT`; the whole run took 0.109 s (no 1 s drain wait).
- gdb, `refwaveform_corba_server` + `sca_corba_client --run-ms 300`: the instruction after the
  call of `AppSource_on_stop` in `op_stop` was hit 3 times (Resource::stop, the stop inside
  Resource::releaseObject, the shutdown) with `$rax = 5` (WF_TIMEOUT). The final WF_RESULT shows
  `app` still `RUNNING`: never released.
- Framework defect exposed by it: `wf_sca::Resource::releaseObject` stops a running component
  first and returns RELEASE_ERROR without releasing when that stop fails, although the manager
  allows releasing a component whose stop failed (`COMP_STOP_FAILED`, "so that a shutdown is not
  blocked by it"). The CORBA `Server::releaseAll` also reports the failure of its implicit stop
  as a release failure. Hence "releaseObject then fails too".
- Diagnostics defect: nothing tells a stop refused by `on_stop` from a drain timeout of the
  gate; both print as "timeout".
- In the wf_main path (`wf run`, Ctrl+C) and in the CORBA server, timers and contexts are
  deactivated before `wf_app_stop`, so no handler can be inside the gate at stop time; in the
  per-component path (`--cycle-component`) the gate drained in every round.
- `--cycle-component mac` (ref_waveform): the component test itself passed (3 rounds, 0 calls
  reached user code). 28 PDUs sent to the stopped `mac` were refused by its gate (documented),
  `AppSource` does not resend, its window of 16 never reopened, its own 13 s deadline expired
  and `on_stop` returned `WF_TIMEOUT`, shown as "step stop (timeout)". So the failure was the
  user logic's verdict, but it was mislabelled as a stop failure.
