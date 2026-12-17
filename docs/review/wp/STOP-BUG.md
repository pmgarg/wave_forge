# STOP-BUG: "stop timeout" when a waveform is stopped while traffic runs

Status: fixed and verified (see Verification); unfinished items under "Known issues / future work".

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

## Contract (decided, in line with SCA LifeCycle / ControllableInterface)

- An error from a stop operation (`on_stop`, or a drain that times out) means "this component
  cannot stop": the component stays RUNNING and usable, the stop can be repeated, and the
  component is still **releasable** (runtime `COMP_STOP_FAILED`). A failed stop never blocks
  `releaseObject` or the shutdown. This was already the runtime's rule (`wf_app_release`,
  `wf_app_component_release`); the SCA adapters, the CORBA server and the test harness now agree.
- "The run did not do what it should" (incomplete, lost, corrupted, timed out) is a verdict:
  `<C>_report_result(self, false, reason)`. It fails the process ("result": "failed",
  "result_reason"), not the stop step.

## Fix

Framework:
- `component_gen.c.j2`: a failed stop says why: `"<id>: on_stop refused the stop (<status>);
  the instance stays started"` or `"<id>: stop given up: N call(s) of the instance still running
  after 1000 ms; ..."`; per-instance counters `stops_refused`, `stop_drain_timeouts` in WF_RESULT.
- `assembly.[ch].j2`: `wf_assembly_stop_failures()` builds the detail; `wf_main.c.j2` adds
  `failed_detail` to WF_RESULT when the stop step fails; `buildsys.py` appends it to the problem
  ("status failed at step stop (io): app: on_stop refused the stop (io)").
- Runtime hook (`wf.h`): `wf_component_stop_failed()` (RUNNING because the last stop failed);
  `wf_exit_code_forget_failures()` for test harnesses (see below).
- SCA C++ (`cpp_runtime_text.py`): `Resource::releaseObject` and `ApplicationManager::releaseObject`
  stop first and release also when that stop fails; a component whose stop already failed is
  not asked again.
- CORBA (`server.cpp.tmpl`, `servants.*.tmpl`, `domain.cpp.tmpl`): `releaseAll` releases
  stop-failed components and returns the release's own status; StopError text and WF_RESULT
  carry the detail; the server and domain WF_RESULT now include the verdict (`result`,
  `result_reason`) as wf_main and sca_main already did.
- Test harness (`test_harness.[ch].j2`): new `<C>_harness_result`, `_stops_refused`,
  `_stop_drain_timeouts`; reset clears counters and verdict; `shut_down` releases after a failed
  stop (as `wf_app_release`); after each test `wf_exit_code_forget_failures()` so a verdict that
  the component under test reports (a component test has no run to judge) does not make the
  test executable exit 1. `wf test` previously papered over that with a "note"; direct runs of
  the executable (tests/native/test_mutants.py, test_component_stop.py) did not.
- Generated check in `test_component_gen.c.j2` (`<C>.handlers`), changed with reason: it used
  `shut_down` and expected a refused stop to leave the component RUNNING or FAILED. Under the
  contract above a refused stop leaves it RUNNING **and releasable**, so the check now does stop
  and release separately: stop OK -> STOPPED; stop refused -> RUNNING and exactly one stop counted
  as refused or given up; then release -> RELEASED in both cases. Not loosened: it is stricter
  (exact states, counter checked, release checked). FAILED never results from a stop in the
  runtime, so accepting it was dead.

Examples (user logic, both ref copies, showcase):
- `AppSource`: on_stop reports timeout / loss / duplication / corruption / refused sends with
  `AppSource_report_result` and returns WF_OK; on_release reports
  `"app: stopped after X of Y PDUs returned (incomplete run)"`. Reason built without snprintf.
- `Modem`: same with fixed strings (shared with the RTOS implementation); `modem_release`.
- `Controller`: a refused tune is reported where it happens; on_stop returns WF_OK.

## Tests added or changed

- tests/native/test_stop_under_traffic.py (new, 8 tests): timed run ref host_linux and
  host_split, timed run showcase host_split, Ctrl+C ref host_linux and host_split,
  `--cycle-component mac`, a refused stop (patched AppSource copy) reported with instance and
  cause, a drain timeout counted and logged (patched PhyLoopback user test). Before the fix: 6
  failed, 2 errors (counters did not exist). After: 8 passed.
- tests/sca_corba/test_sca_corba_orb.py::test_stop_and_release_while_the_traffic_runs (symptom 1)
  and tests/sca_corba/test_sca_corba_stop.py (new, 2 tests: refused stop through the
  application and through the per-component Resource; release still works).
- tests/sca/cpp/sca_lifecycle_adapters.cpp: refused stop then Resource / ApplicationManager
  releaseObject (no second stop call).
- runtime/tests/test_component_stop.c: `wf_component_stop_failed` checks; the file was never
  built: now registered (runtime/tests/CMakeLists.txt, tests/runtime/test_runtime.py).
- runtime/tests/test_verdict.c: `wf_exit_code_forget_failures`.
- tests/native/test_component_stop.py: modem now stops (3 stops, 0 refused); the refusal test
  uses a patched Modem copy; host_split modem expects 3 stops.
- User tests: test_AppSource.c (both copies), test_Modem.c, test_Controller.c check the verdict.

## User-guide text (added to docs/user-guide.md, "Rules for hooks")

Say whether the run did what it should with `<Component>_report_result(self, false, "why")`,
never with an error from `on_stop`. An error from `on_stop` means "this component cannot stop":
the run then fails at step `stop` with `<instance>: on_stop refused the stop (<status>)`, the
component stays started, and it is released all the same at the end. A run stopped from outside
before it was complete (`wf run --duration-ms`, Ctrl+C, a CORBA client's `stop`) is a verdict,
best given in `on_release`, because `on_stop` also runs when the component is only stopped and
started again. The reference `AppSource` does this. A stop whose running handler or timer hook
does not return within the drain time (1 s) fails with `<instance>: stop given up: ...`; each
instance counts both kinds in the run report (`stops_refused`, `stop_drain_timeouts`).

## Verification (exact commands and results)

Each symptom repeated 20 times on deployments built with `wf build --strict`:
- `wf run <ref host_linux> --duration-ms 100` x20: 20/20 exit 1, no failed step, every instance
  RELEASED, heap violations 0, verdict `app: stopped after N of 2000 PDUs returned (incomplete run)`.
- Same on ref host_split x20: 20/20 same. Showcase host_split x20: 20/20 same, verdict
  `Modem: stopped before every frame came back (incomplete run)`.
- Ctrl+C (SIGINT after 1.5 s, `--set app.total_pdus=1000000`) on ref host_linux x20 and host_split
  x20: 40/40 exit 130, no failed step, every instance RELEASED, verdict "incomplete run".
- `wf run <ref host_linux> --cycle-component mac` x20: 20/20 component test passed (3 stops, 0
  refused, 0 calls while stopped), no stop failure, all RELEASED. The run itself still fails
  20/20 through the verdict (13x timed out, 7x PDUs lost): PDUs sent to the stopped MAC are
  dropped by design and AppSource does not resend. That is the user logic's verdict, now
  labelled correctly.
- CORBA, client `--run-ms 300`: tests/sca_corba/test_sca_corba_orb.py
  ::test_stop_and_release_while_the_traffic_runs passes (stop ok, releaseObject ok, all
  RELEASED, verdict incomplete, heap 0). It was not repeated 20 times (see below).

Suites (after the fix of the generated `<C>.handlers` check):
- `pytest tests/native tests/tooling -q`: 400 passed, 2 skipped, 1 failed:
  tests/tooling/test_transceiver_loopback.py::test_strobe_states_and_policy_in_the_run
  (`xcvr tx_state == 2` at the end). It is a timing flake in code this work does not touch: 2
  failures in 8 reruns of that file alone, passing otherwise.
- Previously failing (relay_chain x3, heap_guard, field_ranges x2, streams, test_mutants) plus
  the stop tests: `pytest tests/native/test_mutants.py test_end_to_end.py test_field_ranges.py
  test_streams.py test_stop_under_traffic.py test_component_stop.py`: 60 passed, 1 skipped.
  test_mutants failed for the same reason: the generated handlers test made AppSource's
  `on_release` report "incomplete", and before the harness forgot verdicts between tests that
  made test_AppSource exit 1.
- `pytest tests/sca tests/sca_framework -q`: 961 passed.
- `pytest tests/runtime -q`: all 11 pass across runs. Single failures seen in individual runs
  were all in code this work does not touch, and each passed on rerun:
  - test_remote_lock (another agent's test), not yet listed while it was being added;
  - test_review02_local_freertos / test_conn_retarget_freertos, FreeRTOS simulator flakes.
  The posix, ASan/UBSan and ThreadSanitizer configurations include the newly registered
  test_component_stop, which passed.
- `pytest tests/sca_corba -q`: 64 passed (including the 2 new tests in test_sca_corba_stop.py).
- `wf test --strict`: PASS on ref_waveform host_linux, host_split and host_full, and on
  sca_showcase host_linux and host_split. One host_linux attempt failed to build while
  other agents were mid-edit (runtime wf_core.c, sca framework DomainRegistration.hpp); it
  passed on retry.

## Known issues / future work

- The CORBA `--run-ms 300` symptom was checked by its automated test (and the refusal tests),
  not by 20 manual repeats. ThreadSanitizer covered the runtime suite (test_component_stop);
  a TSan build of a generated deployment running the timed runs and `--cycle-component` was
  not done before the freeze.
- `--cycle-component mac` on the reference waveform still fails its run: the stopped MAC drops
  PDUs (documented gate behaviour) and AppSource neither resends nor tolerates a gap. A
  resending AppSource (as the showcase Modem goes back after a stall) would make it pass. This
  is a user-logic change, left out on purpose.
- tests/native/fixtures (relay fixture) still use on_stop errors as their verdict; they were
  left unchanged, and `test_end_to_end.py` still expects `failed_step == "stop"` for them.
- buildsys.py still has its "the component declared the run failed during its tests" note. The
  harness now forgets verdicts between tests (`wf_exit_code_forget_failures`), so the note
  should no longer fire for generated harness tests. It is kept for test executables that do
  not use the harness.
- examples/transceiver_loopback XcvrLoopbackApp still reports "stopped before all checks ran"
  in on_stop: `--cycle-component app` there would fail the run. That is not a stop failure.
