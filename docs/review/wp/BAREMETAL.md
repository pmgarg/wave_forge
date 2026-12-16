# BAREMETAL: bare-metal target kind (review finding M6, plan item REQ-02)

Status: implemented and green (last update 20:50 UTC; work continues on parity items below).
Closes: review finding M6 and plan item REQ-02 (the owner's fourth component type), FULL for the
host simulation and the target compile/link check; running on an R5 board needs hardware (see
"What remains"). responses.md and plan.json were not edited (coordinator).

## What was implemented

- **Target kind `baremetal`** (schemas): `target_kind` of an implementation and `kind` of a board-pack
  domain accept `baremetal` (os `none`); new domain execution `baremetal_host_sim`; optional context
  field `blocking` (boolean; "handlers of this context may wait").
- **Runtime** `runtime/platform/baremetal/` (C11, no heap, no threads, no FreeRTOS):
  - `wf_osal_baremetal.c`: a single-core run-to-completion executive. Every execution context is a
    cooperative task in a static table (64 slots, `WF_BM_MAX_TASKS`) sorted by priority. The superloop
    (`wf_bm_poll`) runs one bounded step of the highest-priority task that has work (due timers, unsent
    REMOTE messages, at most 8 queued events) and starts again from the top; when nothing has work it
    idles until the earliest timer deadline. Timers and `wf_now` come from the port's tick counter.
    Locks are critical sections (IRQ mask on the target, no-ops on the host), events are flags,
    "thread" create accepts only the context entry point of the core, join reclaims the slot.
    Every wait made on the main stack (wf_main waiting for the run, wf_sleep_us, a join while a
    context stops) runs the superloop; a wait inside a handler runs it nested, skipping the tasks
    already on the stack.
  - `wf_bm_port.h`: the documented port layer (tick source, tick rate, IRQ save/restore, idle,
    console, termination) and `wf_bm_tick_isr()`.
  - `wf_bm_port_host.c`: host build. Tick source = POSIX `CLOCK_MONOTONIC` in ticks of
    1/`WF_BM_TICK_HZ` (default 10 kHz, 100 us), one thread, nanosleep idle (<= 1 ms), SIGINT/SIGTERM/
    SIGQUIT like the POSIX platform (a later signal >= 1 s after the first ends the process).
  - `wf_bm_port_target.c`: target build. All weak: software tick counter advanced by
    `wf_bm_tick_isr()` (the BSP's timer ISR), CPSR I-bit masking on ARMv7-R/A, idle returns at once
    (a BSP may WFI), console discards. `wf_main_baremetal.c`: `main()` for host and target.
  - Core hook (marked `BAREMETAL hook`) in `runtime/src/wf_context.c`: `wf_context_step_()` (one
    non-blocking pass of the context loop, same timer/flush/batch/drain semantics as `context_main`)
    and `wf_context_thread_entry_`. `context_main` itself is unchanged.
  - CMake: `wf_platform_baremetal_sim` (runtime/CMakeLists.txt, marked hook).
- **Compiler** (`host/wf/rules_baremetal.py`, called from `rules_deploy.check_deployment`, marked hook):
  - E-BM-01 more than one context of a bare-metal process has `"blocking": true`;
  - E-BM-02 CPU affinity of a bare-metal process that spans more than one core;
  - E-BM-03 a connection of a bare-metal instance bound to a transport other than direct,
    local_queue or shm_ring (unix_socket, rpmsg, axi_*);
  - E-BM-04 more tasks than the static task table (contexts + the wf_io poller);
  - I-BM-01 (info) the contexts share one stack; `stack_bytes` is not per context.
  - `baremetal` added to the software kinds of rules_deploy, rules_names, packsdk (os `none`, P-027;
    P-031 accepts a bare-metal domain on a cluster the SoC family runs an RTOS on) and the native view.
- **Generators / build**: native view maps `baremetal_host_sim` to `wf_platform_baremetal_sim`
  (no per-context static stacks); `wf build` builds and runs host-simulated bare-metal processes like
  the others, and compile-checks a target bare-metal domain with its tool chain (arm-none-eabi for
  the R5) including the executive and its weak target port, without the FreeRTOS kernel. Generated
  README and docs say what a context is on bare metal.
- **Board packs** (new files, existing packs untouched): `packs/boards/host_sim_baremetal.json`
  (experimental: apu Linux + `rpu_bm` bare-metal host simulation, shm_ring between them) and
  `packs/boards/zcu102_baremetal.json` (illustrative: the two R5F cores split, `rpu` FreeRTOS and
  `rpu_bm` bare metal).
- **Example** `examples/ref_waveform/baremetal/` (model + user code): the reference waveform with
  `MacScheduler` implementation `baremetal_c`; deployments `host_baremetal` (app + PHY in Linux,
  MAC on the bare-metal host simulation, shm_ring) and `zcu102_baremetal` (cross-build only). A
  separate model file because examples/ref_waveform/model.json is frozen by other tests.

## Test commands and results (20:50 UTC)

- `python3 -m pytest tests/baremetal -q` -> 23 passed (54 s):
  rules (E-BM-01..04, I-BM-01, schema, packs, no E-BM on the reference model), IR/view,
  runtime ctest (below), Cortex-R5 compile + link of the executive with nosys.specs (no FreeRTOS,
  no pthread symbols), `wf generate`/`wf build --strict`/`wf test --strict` of host_baremetal
  (3/3 component tests, 2000/2000 PDUs on every connection, heap violations 0), zcu102_baremetal
  build (apu cross-built, rpu_bm "checked"), SCA descriptors of host_baremetal valid against the
  SCA 4.1 DTDs.
- Runtime: `cmake -S runtime -B b -G Ninja && cmake --build b -j2 && (cd b && ctest -R baremetal)`
  -> 12/12 passed: `test_baremetal` (tick source, scheduler order, run-to-completion order, queue
  full, timers, nested wait, no threads, stop/restart, event wait, overrun coalesce, stop from a
  handler incl. self-stop and on-stack join timeout, task table full and slot reuse; 320 checks),
  `test_signal_baremetal`, and the portable suites built for the superloop: test_pool, test_context,
  test_conn, test_ingress, test_app, test_sca, test_time, test_events, test_ctl, test_loan_tag.
  (test_review02_local is not built for bare metal: its handlers wait for a gate wf_main opens later,
  which needs threads.)
- `wf test out --strict` of host_baremetal: RESULT: PASS, heap violations 0.

## What remains

- Hardware: the R5 tick timer, the interrupt controller hookup, a linker script / start-up file and
  the reserved-DDR + IPI shm_ring implementation are board work (weak port functions documented in
  `runtime/platform/baremetal/wf_bm_port.h`); nothing has run on an R5.
- The SCA AEP checks of the agent do not select a profile for `baremetal` (no POSIX at all there).

## User-guide text (for docs/user-guide.md)

**Bare-metal components.** A domain of kind `baremetal` (os `none`) runs its components without an
operating system: one core, one stack, no threads. Each execution context becomes a cooperative
run-to-completion task of one superloop; the loop runs the highest-priority task that has a due timer
or a queued event, one bounded step at a time, and idles until the next timer otherwise. Give the
implementation `"target_kind": "baremetal"` and place it on such a domain:

    wf generate examples/ref_waveform/baremetal/model.json --deployment host_baremetal --out out/host_baremetal
    wf test out/host_baremetal --strict          # MAC on the bare-metal simulator, linked over shm_ring

On the host the executive runs as a process (`host_sim_baremetal` board); `zcu102_baremetal` compiles
the R5 image with arm-none-eabi-gcc and the weak port functions of `runtime/platform/baremetal`
(tick timer, interrupts, idle, console) that a board support package overrides. Handlers must not
wait; one context per process may be marked `"blocking": true` if it must (E-BM-01). The compiler also
refuses an affinity across cores (E-BM-02) and transports other than direct, local_queue and
shm_ring (E-BM-03).
