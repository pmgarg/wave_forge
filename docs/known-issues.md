# WaveForge: known issues and future work

Status at the `showcase-final` freeze (17 December 2026). This file collects, in one place, what
is not done, what is only shown in host simulation, and the open bugs known at the freeze. Every
item points to where the detail is. WaveForge is SCA 4.1-aligned and TS-3004- / TS-0008-aligned
design work; nothing here has been assessed or certified, and nothing has run on a board.

Sources: `docs/review/responses.md` (review findings), `docs/review/06-sca41-gap-analysis.md`
section 6 and `docs/review/07-winnf-facilities-gap-analysis.md` section 8 (status after
implementation), `baseline/WaveForge-v0.2/verification/rtm.csv` (traceability), and the package
status files in `docs/review/wp/`.

## 1. Open bugs and test issues at the freeze

| Id | What | Effect | Where |
|---|---|---|---|
| KB-01 | Internal work-package tags (for example `FIX-SCA S-08`, `WP-B`, `STOP-BUG`) remain in comments of some generated files and templates | Cosmetic: the comments read as review bookkeeping. Removed at the freeze from the SCA adapter base classes (`Resource`, `Device`, `ApplicationManager`) and from `runtime/include/wf/wf.h`; about 450 remain in other generated files | `host/wf/generators/**/templates`, `host/wf/generators/sca/framework` |
| KB-02 | Three tests were timing-dependent and failed once under load: `test_ctl` liveness under ThreadSanitizer, the CORBA domain client's event count, and `test_log_lock` on the FreeRTOS simulator (after the tag) | Fixed: the liveness test times from a beat the agent can see; the client waits for the factory's REMOVED and ADDED events before it counts; the log-lock test compares median times, so a few lines preempted inside the write no longer fail it (380 runs, 200 of them with every CPU busy, 0 failures). Listed so a recurrence is recognised | `runtime/tests/test_ctl.c`, `host/wf/generators/sca_corba/templates/client_domain.inc.tmpl`, `runtime/tests/test_log_lock.c` |
| KB-03 | The CORBA server writes its IOR to a fixed file name (`sca_corba.ior` in the working directory by default; the generated README's commands use `/tmp/<model>.ior`); two servers started at once from one directory overwrite each other's file | Pass a distinct `--ior-file` per run (the tests and the demo run sheet do) | `host/wf/generators/sca_corba/templates/server.cpp.tmpl`, `host/wf/generators/sca_corba/readme.py` |

No test fails on the frozen commit. The full-suite results, local and in CI, are in
`docs/plan/freeze-verification.md`.


## 2. Review findings not fixed

From `docs/review/responses.md`: 133 of 141 findings are fixed at the freeze; none is partly fixed.

| Finding | Status | Why / what remains |
|---|---|---|
| M8 | OPEN | Nothing runs on the Zynq: no board attached. Needs hardware |
| M9 | OWNER DECISION | The licence is the owner's choice; no licence file is added until it is named |
| n3, n7, n8, n9, G6 | WONT FIX | Design notes: Linux hosts only; no performance numbers claimed; IRSA not started; plan tracking; reviewer-confirmed behaviour |

## 2a. Started after the reviews: state at the freeze

| Item | State | Detail |
|---|---|---|
| SCA stack size and priority as deployment options (SCA75, SCA224, SCA226, SCA287, SCA288) | Done (SCA-LAST) | Applied before the threads start; refused once they run (a static image cannot change a running thread). SCA224 does not apply: the framework components have no SPD values. `execute` still ends with EXECUTE_FAIL after the options check (no process to start). `docs/review/wp/SCA-LAST.md` |
| Struct and sequence factory parameters, u64/i64 qualifiers | Done (SCA-LAST) | `structref` and `simplesequenceref` passed and checked; `structsequenceref` not written (the model has no struct sequence). `docs/review/wp/SCA-LAST.md` |
| `wf.users` capacity returned by `query` | Done (SCA-LAST) | `query` returns `wf.users` and `wf.users.allocated`; `configure` refuses them |
| `sca_split_demo` registration through the DCD | Done (SCA-LAST) | Each DeviceManager resolves its DCD's `domainmanager` and registers, as `sca_demo` does |
| Fixture and example verdicts | Partly | The relay test fixtures and XcvrLoopbackApp still return their run verdict from `on_stop` instead of `report_result` (`docs/review/wp/STOP-BUG.md`); harmless for the tests, not the documented contract |
| Transceiver packet length in `sca_demo` | Not shown | `rx_packets.set_length` is covered by the unit tests, the system run of `transceiver_loopback` and the RTL testbench; no `sca_demo` step calls it (`docs/review/wp/XCVR-LAST.md`) |
| `enabled()` of a remote application component under `wf run --sca` | Not done | It needs a configurable scalar property on that component; the examples do not depend on it (`docs/review/wp/XCVR-LAST.md`) |
| `--cycle-component mac` on the reference waveform | By design of the example | The component cycles correctly; the run then fails through AppSource's verdict, because AppSource does not resend PDUs dropped while `mac` was stopped |

## 3. Shown in host simulation only (needs hardware)

Nothing below is simulated as if it were real hardware; each is stated as host simulation in the
guide and the status.

- **Zynq UltraScale+ board runs** (ZCU102 and others): the APU Linux, R5 RTOS and R5 bare-metal
  images are cross-built and compile- and link-checked only. Needs: board, boot flow, device tree.
- **APU–RPU transport**: RPMsg/OpenAMP and shared DDR with IPI. On the host the processes use POSIX
  shared memory and Unix sockets.
- **Bare metal on the R5**: tick timer and GIC hookup, linker script and start-up file, WFI idle
  (`runtime/platform/baremetal/wf_bm_port.h` documents the weak port functions).
- **FPGA**: Verilator and Yosys only. No Vivado synthesis, timing closure or resource numbers; no
  DMA engine for stream ports; the mailbox `irq` is not routed to an interrupt controller; PL clock
  domain crossing for the time counter; `/dev/mem` or UIO register access on target.
- **Transceiver (TS-0008)**: no RF front end is driven (AD9361 through Linux IIO, RFDC). Tuning,
  gain and the AGC loop are simulated; no electrical strobe input; the `rf_frontends` values of the
  zcu102 and zcu111 packs are illustrative.
- **Time Service (TS-3004)**: no PPS, GNSS, PTP or NTP source; no PS–PL or APU–RPU time
  synchronisation; the terminal time is not yet read from the PL counter over MMIO by A53 and R5;
  the shared time table is host shared memory.
- **SCA on more than one node**: `sca_split_demo` has one DeviceManager per CPU domain, and both
  register with the one DomainManager, but both run in the framework's Linux process: the RTOS
  domain's DeviceManager reaches its components over the control link (shared memory on the host).
  A DeviceManager running on the R5 itself, and registration over RPMsg, are not done.

## 4. Limits by design (documented, not planned to change)

- **Static images**: everything is linked statically and sized at generation. Consequently:
  `softpkgref` does not apply; `load`/`execute` return NOT_SUPPORTED; factory parameters must equal
  the values the image was built with; a stream's block size is fixed at build time (the length
  used per block can change at run time).
- **Run-time SCA connections** work inside one process. A new connection between two processes is
  refused: the inter-process data path is the model's transports, named and sized at generation.
- **Remote components** (RTOS process under the Linux framework) get their scalar configure values
  at create; execute/factory parameters and non-scalar properties stay those of their image.
- **Event service over CORBA**: push model only, no typed channels, channels cannot be created or
  destroyed at run time; the log over CORBA is a WaveForge interface, not CosLwLog.
- **Agent tool runner** isolation uses user and network namespaces; there is no mount namespace,
  no seccomp filter and no cgroup limit (RTM WF-SEC-02 PARTIAL). The agent cannot approve its own
  proposals; there is no separate release-approval role (WF-SEC-06 PARTIAL).
- **Platforms**: Linux hosts only (POSIX threads and shared memory, GNU `--wrap` for the heap
  guard). No Windows or macOS build.
- **Run-time SCA connections between processes, remote ports**: see `docs/review/wp/WP-F.md` for the support table.
- **Transceiver receive packets** (TS-0008 RxPacketsLengthControl, done in `docs/review/wp/XCVR-LAST.md`):
  a new length applies from the next released block, where TS-0008 §3.1.10 applies it to Rx bursts
  created afterwards; one length serves every receive channel; the maximum is the block size (256
  samples), fixed by the message range rather than by a capability property.
- **Transceiver events through an SCA event channel** (the example's `c_events`): the facade makes
  and breaks the channel connection read from the SAD and DCD, and a push through the channel
  reaches the application's consumer. The transceiver's `XcvrEvent` messages still travel on the
  generated `c_events` transport (local queue, shared memory or AXI-Stream), not through the
  channel.
- **Schema version**: the bare-metal target kind was added under schema 0.2.0. Whether this needs
  a schema version bump is for the owner to decide (RTM WF-MODEL-12 PARTIAL).

## 5. Future implementation

In rough order of value for a product:

1. **Board bring-up on ZCU102**: boot images, RPMsg transport, R5 FreeRTOS and bare-metal ports,
   PL register access through UIO, then the hardware tier of every PARTIAL RTM row.
2. **RF front end**: AD9361 / RFDC drivers behind the Transceiver; measured tuning and lead times;
   real `rf_frontends` data in the board packs.
3. **Time**: PL counter as terminal time on all cores, PPS capture, GNSS/PTP sources, the
   synchronisation estimator on real reads.
4. **FPGA implementation flow**: Vivado project generation, synthesis and timing reports, DMA for
   stream ports, interrupt routing.
5. **SCA**: a DeviceManager on the R5, remote device registration, CORBA ComponentRegistry and
   LoadableInterface/ExecutableInterface devices over CORBA, a CosLwLog-compatible log, `AggregateDeviceAttributes`.
6. **IRSA** support (WF-SCA-09), after the SCA tier is on hardware.
7. **Deployment to hardware** command (`wf deploy`, WF-BUILD-05).
8. **Agent layer**: mount namespace, seccomp and cgroup limits for the tool runner; a release-approval
   role; cache figures in the Studio assistant panel.
9. **Independent assessment**: an SCA assessment by an accredited body is outside this project; the
   official-DTD validation and the SCA requirement matrix are preparation for it.
