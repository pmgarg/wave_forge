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
| KB-01 | <!-- filled at freeze from the final full-suite run --> | | |

The full-suite result on the frozen commit is in `docs/plan/freeze-verification.md`.

## 2. Review findings not fixed

From `docs/review/responses.md` (128 of 141 findings fixed at the freeze).

| Finding | Status | Why / what remains |
|---|---|---|
| B2 | OPEN until the tag | The freeze is the tag `showcase-final`, verified in `docs/plan/freeze-verification.md` |
| M8 | OPEN | Nothing runs on the Zynq: no board attached. Needs hardware |
| M9 | OWNER DECISION | The licence is the owner's choice; no licence file is added until it is named |
| R15 | see responses.md | REMOTE connections no longer hold the short lock across encode and send (new `wf_osal_mutex`); the console log formatting is the remaining part |
| S-06 | PARTLY FIXED | `domainmanager/@type="in_process"` kept (no registration mechanism in the static facade); `wf.instance` stays only for a device without an integer allocation property |
| S-10 | PARTLY FIXED | `AggregateDeviceAttributes` not generated; the Appendix C declarations that are not generated are not listed in the generated tree |
| n2 | see responses.md | GitHub Actions workflow added (`.github/workflows/tests.yml`); fixed once a run on the frozen commit is green |
| n3, n7, n8, n9, G6 | WONT FIX | Design notes: Linux host only; no performance numbers claimed; IRSA not started; plan tracking; reviewer-confirmed behaviour |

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
- **SCA on more than one node**: the R5 side has no DeviceManager of its own; remote device
  registration over the link is not done.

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
