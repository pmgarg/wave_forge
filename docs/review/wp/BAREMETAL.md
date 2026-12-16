# BAREMETAL: bare-metal target kind (review finding M6, plan item REQ-02)

Status: implemented and green (see "Test commands and results"). The full target kind is done for
the host simulation and the target compile/link check. Running on an R5 board needs hardware (see
"What remains"). Closes review finding M6 and plan item REQ-02 (the owner's fourth component type).
responses.md, plan.json and docs/user-guide.md were not edited (the user-guide text is at the end).

## What was implemented

- **Target kind `baremetal`** (schemas, marked hooks): `target_kind` of an implementation and `kind`
  of a board-pack domain accept `baremetal` (os `none`); new domain execution `baremetal_host_sim`;
  optional context field `blocking` (boolean: "handlers of this context may wait").
- **Runtime** `runtime/platform/baremetal/` (C11, no heap, no threads, no FreeRTOS):
  - `wf_osal_baremetal.c` is a single-core run-to-completion executive. Every execution context is
    a cooperative task in a static table (64 slots, `WF_BM_MAX_TASKS`), sorted by priority, then
    by creation order.
    - The superloop (`wf_bm_poll`) runs one bounded step of the highest-priority task that has
      work: due timers, unsent REMOTE messages, then at most 8 queued events. It then starts again
      from the top. When nothing has work it idles until the earliest timer deadline, in steps of
      at most 1 s.
    - Timers and `wf_now` come from the port's tick counter.
    - Locks are critical sections: they mask IRQs on the target and do nothing on the host.
      Events are flags.
    - Thread create accepts only the context entry point of the core: WF_INVALID otherwise,
      WF_STATE for a context that already runs, WF_EXHAUSTED when the table is full. Join
      reclaims the slot.
    - Every wait on the main stack (wf_main waiting for the run, `wf_sleep_us`, a join while a
      context stops) runs the superloop. A wait inside a handler runs it nested and skips the
      tasks already on the stack. A join of a task that is on the stack returns WF_TIMEOUT
      instead of hanging.
  - `wf_bm_port.h` documents the port layer: tick source, tick rate, IRQ save/restore, idle,
    console, termination, and `wf_bm_tick_isr()`. It also declares `wf_bm_get_stats()` (tasks,
    passes, steps, idles, maximum nesting).
  - `wf_bm_port_host.c` is the host build:
    - The tick source is POSIX `CLOCK_MONOTONIC` in ticks of 1/`WF_BM_TICK_HZ` (default 10 kHz,
      100 us).
    - One thread; idle is a nanosleep of at most 1 ms.
    - SIGINT, SIGTERM and SIGQUIT behave as on the POSIX platform: a second signal at least 1 s
      after the first ends the process.
  - `wf_bm_port_target.c` is the target build. Everything in it is weak:
    - a software tick counter, advanced by `wf_bm_tick_isr()` from the BSP's timer ISR;
    - CPSR I-bit masking on ARMv7-R/A;
    - idle returns at once (a BSP may execute WFI);
    - the console discards output.
  - `wf_main_baremetal.c` is `main()` for both the host and the target build.
  - Core hook in `runtime/src/wf_context.c` (marked `BAREMETAL hook`): `wf_context_step_()` does
    one non-blocking pass of the context loop, with the same timer, flush, batch and drain
    semantics as `context_main`. It sits next to `wf_context_thread_entry_`. `context_main` itself
    is unchanged.
  - CMake target `wf_platform_baremetal_sim` (runtime/CMakeLists.txt, marked hook).
    `rules_names.FIXED_BUILD_TARGETS` knows its two names, so E-NAME-06 refuses a process with
    either name.
- **Compiler** (`host/wf/rules_baremetal.py`, called from `rules_deploy.check_deployment`, marked hook):
  - **E-BM-01:** more than one context of a bare-metal process has `"blocking": true`. With one
    stack, a second waiting handler deadlocks the first.
  - **E-BM-02:** the CPU affinity of a bare-metal process spans more than one core. This covers
    one context or the union over all contexts.
  - **E-BM-03:** a connection of a bare-metal instance is bound to `unix_socket` (needs an OS
    socket layer) or `rpmsg` (needs OpenAMP/libmetal and an IPI driver). Allowed transports are
    direct, local_queue, shm_ring, axi_lite and axi_stream (memory-mapped PL access). The hint
    names shm_ring.
  - **E-BM-04:** more tasks than the static task table holds (contexts, plus the wf_io poller
    when the process receives from another process).
  - **I-BM-01 (info):** the contexts share one stack, so `stack_bytes` is not per context. The
    message gives the largest value.
  - `baremetal` was added to the software kinds of rules_deploy, rules_names, packsdk and the
    native view:
    - packsdk sets os `none` (P-027).
    - P-031 accepts a bare-metal domain on a cluster where the SoC family runs an RTOS.
  - resolve.py: E-TIME-02 accepts a `baremetal_host_sim` process as a foreign time user, like
    `freertos_posix_sim`.
- **Generators and build:**
  - The native view maps `baremetal_host_sim` to `wf_platform_baremetal_sim`, with no
    per-context static stacks.
  - `wf build` builds and runs host-simulated bare-metal processes like the others.
  - `wf build` compile-checks a target bare-metal domain with its tool chain (arm-none-eabi for
    the R5). The check includes the executive and its weak target port, without the FreeRTOS
    kernel.
  - Generated README and docs say what a context is on bare metal.
  - WP-F control plane: the `--control` agent, `sca_split_demo` and `wf run --sca` treat a
    `baremetal_host_sim` process like a `freertos_posix_sim` one (wf_main.c.j2,
    sca/framework/split.py, buildsys `_controlled_processes`).
- **Board packs** (new files; existing packs untouched; both validate with 0 findings):
  - `packs/boards/host_sim_baremetal.json` (experimental) has three domains: apu (Linux), rpu_bm
    (bare-metal host simulation) and pl (Verilated FPGA).
    - shm_ring between apu and rpu_bm.
    - axi_lite/axi_stream from both apu and rpu_bm to pl, through the verilated bridge.
  - `packs/boards/zcu102_baremetal.json` (illustrative) splits the two R5F cores: `rpu` runs
    FreeRTOS and `rpu_bm` runs bare metal (cortex-r5f, arm-none-eabi).
    - shm_ring between apu and rpu_bm (reserved DDR and IPI).
    - rpu_bm reaches pl over axi_lite (mmio) and axi_stream (axi_dma).
- **Example** `examples/ref_waveform/baremetal/` (model and user code) is the reference waveform
  with the `MacScheduler` implementation `baremetal_c`. Deployments:
  - `host_baremetal`: app and PHY in Linux, MAC on the bare-metal host simulation, shm_ring.
  - `host_baremetal_full`: the same with the PHY on the Verilated PL, over axi_stream.
  - `zcu102_baremetal`: PHY on PL; cross-build only.

  The example is a separate model file because `examples/ref_waveform/model.json` is frozen by
  other tests.
- **Studio:**
  - `baremetal` is a target kind in types, palette, instance node and component dialog. The node
    label is "Bare metal" and it has its own lane colour.
  - The component dialog has an "Add baremetal" button and a `blocking` checkbox per context.
  - `smallTarget()` sizes rtos and bare-metal implementations alike.
  - Converting an implementation to bare metal drops `affinity` and `blocking`.
  - The template thumbnail of the studio service keeps bare-metal domains.
  - `studio/dist` was rebuilt.
- **Agent:** the `catalogue_search` target_kind enum includes `baremetal`. The SCA AEP checks of
  the agent deliberately select no profile for `baremetal`, because there is no POSIX layer. Another
  package made this decision and `tests/agent/test_agent_aep.py` pins it.

## Test commands and results (final run)

- `python3 -m pytest tests/baremetal tests/studio/test_studio_baremetal.py -q`: **34 passed**.
  - Rules: E-BM-01..04 positive and negative, I-BM-01, schema refusal of an unknown kind, P-027,
    unix_socket and rpmsg refused, axi links allowed, no E-BM finding on the reference model or
    on any example deployment.
  - IR/view of the example.
  - Runtime ctest (below).
  - Cortex-R5 compile and link of the executive with nosys.specs, with no FreeRTOS and no pthread
    symbols.
  - `host_baremetal`: `wf generate`, `wf build --strict` and `wf test --strict` gave 3/3
    component tests, 2000/2000 PDUs on every connection and 0 heap violations.
  - `host_baremetal_full`: `wf build --strict` and `wf test --strict` with the Verilated PHY.
  - `zcu102_baremetal`: apu cross-built and rpu_bm "checked", with the bare-metal objects in the
    check.
  - SCA descriptors of `host_baremetal` are valid against the SCA 4.1 DTDs.
  - WP-F control for the bare-metal process: control agent generated; the split demo drives the
    bare-metal component and fails cleanly without the bare-metal node; `wf run --sca` controls
    the process.
  - Studio: model operations and the built dist.
- Runtime: `cmake -S runtime -B b -G Ninja && cmake --build b -j2 && (cd b && ctest -R baremetal)`:
  **14/14 passed**.
  - `test_baremetal`, 327 checks: tick source, scheduler order, run-to-completion order, full
    queue, timers, nested wait, no threads, stop/restart, event wait, overrun coalesce, stop from
    a handler (self-stop and on-stack join timeout), full task table and slot reuse.
  - `test_signal_baremetal`.
  - The portable suites built for the superloop: test_pool, test_context, test_conn, test_ingress,
    test_app, test_sca, test_time, test_events, test_ctl and test_loan_tag. Other packages added
    test_time_stamps and test_conn_retarget to the list.
  - `test_review02_local` is not built for bare metal: its handlers wait for a gate that wf_main
    opens later, which needs threads.
  - Load-independent: the timer checks test the deadline-grid invariant ("calls + missed periods
    <= deadlines due"). Waits are condition-based with a 2 s cap, not fixed sleeps. The suite
    passed 24 of 24 runs with 6 copies in parallel at a host load average of about 21. Before
    this change, the fixed-window checks failed under that load.
- `python3 -m pytest tests/runtime -q`: 11 passed.
- `python3 -m pytest tests/packs tests/core -q`: 574 passed, 1 skipped, 2 failed. Results of the
  2 failures:
  - `test_fixed_build_targets_cover_the_cmake_template` failed on the new CMake target names. It
    is fixed (FIXED_BUILD_TARGETS) and now passes.
  - `test_lowering[host_linux-...-all_backends]` fails in the generated SCA `Resource.cpp`
    (`invalidPort` declaration mismatch). That comes from the SCA C++ templates another package
    is editing, not from this package.

## What remains (hardware-dependent)

- R5 tick timer and interrupt controller (GIC) hookup: override `wf_bm_port_init` and route the
  timer ISR to `wf_bm_tick_isr()`.
- Linker script and start-up file of the R5 image.
- The reserved-DDR plus IPI shm_ring implementation, and the mmio/axi_dma drivers of the PL links.
  On target these are board-support externs (stubs).
- A WFI-based `wf_bm_port_idle`.

The weak port functions are documented in `runtime/platform/baremetal/wf_bm_port.h`. Nothing has
run on an R5; the target build is compile-and-link checked only.

## User-guide text (for docs/user-guide.md)

**Bare-metal components.** A domain of kind `baremetal` (os `none`) runs its components without an
operating system: one core, one stack, no threads. Each execution context becomes a cooperative
run-to-completion task of one superloop. The loop runs the highest-priority task that has a due timer
or a queued event, one bounded step at a time, and otherwise idles until the next timer. Give the
implementation `"target_kind": "baremetal"` and place it on such a domain:

    wf generate examples/ref_waveform/baremetal/model.json --deployment host_baremetal --out out/host_baremetal
    wf test out/host_baremetal --strict          # MAC on the bare-metal simulator, linked over shm_ring

On the host, the executive runs as a process (`host_sim_baremetal` board). `host_baremetal_full` also
puts the PHY on the Verilated PL. `zcu102_baremetal` compiles the R5 image with arm-none-eabi-gcc and
the weak port functions of `runtime/platform/baremetal` (tick timer, interrupts, idle, console), which
a board support package overrides.

Rules for bare-metal processes:

- Handlers must not wait. One context per process may be marked `"blocking": true` if it must
  (E-BM-01).
- The compiler refuses an affinity across cores (E-BM-02).
- It refuses the unix_socket and rpmsg transports (E-BM-03); use shm_ring, or axi_* towards the PL.
- It refuses more contexts than the 64-slot task table (E-BM-04).
- All contexts share one stack, so size it for the deepest handler (I-BM-01).
