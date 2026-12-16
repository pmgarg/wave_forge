# 11 — Implementation roadmap and governance

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document gives the order of work: the gates, what each one must demonstrate, the work packages now being
implemented, the acceptance ladder, and the decisions still open. No calendar duration is asserted beyond the
first working model.

> **Changes from v0.1**
> - Milestones 0, A to F are replaced by gates 0 to 6. SCA moves from the fourth milestone to gate 1.
> - Bare metal leaves the first releases; the RTOS becomes mandatory at gate 2.
> - Board packs with an SDK and an acceptance suite enter at gate 2; a second board must be added with no core change.
> - The first demonstration is fixed: on Linux, with complete generated code, SCA interfaces, guide and tests.
> - The backlog A1 to E3 is replaced by seven work packages running in parallel against frozen contracts.
> - Open decisions `D01`, `D02`, `D10` and `D12` are closed or partly closed; `D13` to `D17` are new.

## 1. Gates

![Implementation plan](diagrams/09-implementation-plan.svg)

Each gate is an independently demonstrable increment. The editor is built in parallel from gate 1 as a view of the
model and is required at the gate 2 exit. The agent layer is never on the critical path.

| Gate | Scope | Exit demonstration |
|---|---|---|
| 0. Foundations | Model schema v0.2 and board-pack schema; runtime interface; implementation contracts; reference waveform; SCA mapping; reading of SCA 4.1 appendices B, D, E, F and the JTEL list; one reading of IRSA-001; choice of the first two boards | Approved schemas and mapping document; a written answer on whether an RTOS component can be an SCA component directly |
| 1. SCA on Linux | Command line, compiler, generator, C11 runtime, memory profiles and heap guard; SCA descriptors, IDL, C++ interfaces and adapters; in-house lifecycle runtime; generated tests; user guide | The three-component reference application generates, builds with the heap guard, passes its component tests and runs on Linux with every PDU returned and no heap violation; SCA output generated and internally consistent |
| 2. Linux to RTOS, board packs | RTOS adapter (FreeRTOS, then Zephyr); shared-memory data links and RPMsg control links; pack SDK and acceptance suite; a second board of the first family; emulation tier; editor | The same application split across Linux and the RTOS, on the host simulator and then in emulation and on the first board; the second board passes the pack acceptance suite with no core change |
| 3. FPGA interfaces | Register blocks and AXI4-Stream shells; Verilated FPGA process on the host; device proxy for FPGA parts; MAC-to-PHY link template; DMA and UIO on the board | A digital loop-back through the FPGA part, in simulation and then on hardware with measured latency against declared deadlines |
| 4. Assessment readiness | Descriptors validated against the official DTDs; trace matrix reconciled with the official list; adapter to an external qualified Core Framework; second-vendor SoC family | A declared SCA scope ready for independent assessment |
| 5. Optional agent layer | Deterministic analysers, typed tool kernel, MCP server, bounded assistant | Agent off: nothing changes. Agent on: proposals pass the same gates and are never self-applied |
| 6. Extension | IRSA catalogue; bare-metal profile if a customer needs it; sandboxed runner, signed packs and evidence, role separation | Driven by an anchor customer |

Gate 1 with SCA carries weight before the cross-domain value is proven. It is limited to application components in
one profile on Linux to contain that, and the host simulation of the other two domains is developed alongside so
that gates 2 and 3 start from running code.

## 2. Acceptance ladder

One reference waveform (application, MAC scheduler, PHY loop-back) is re-deployed step by step. User code does not
change between steps.

| Step | Deployment | Linux | RTOS | FPGA | Evidence tier | Gate |
|---|---|---|---|---|---|---|
| 1 | `host_linux` | Application, MAC, PHY model in one process | | | Host simulation | 1 |
| 2 | `host_split` | Application, PHY model | MAC on the FreeRTOS simulator | | Host simulation | 2 |
| 3 | `host_full` | Application | MAC on the FreeRTOS simulator | PHY as RTL in Verilator | Host simulation | 3 |
| 4 | `zcu102` build | Cross-compiled for AArch64 | Compile check for the Cortex-R5 | RTL and vendor script generated | None: a build is not a run | 2, 3 |
| 5 | `zcu102` emulated | Emulated Cortex-A53 | Emulated Cortex-R5 | | Emulation | 2 |
| 6 | `zcu102` on the board | Yes | Yes | Yes | Hardware | 2, 3 |

Step 1 is the guaranteed minimum of the first working model. Steps 2 to 4 are attempted in the same effort. Steps
5 and 6 need tools and hardware that are not available in the build environment.

## 3. Work packages of the working model

The work is split so that packages can be built in parallel. Each package owns its directories, codes against the
frozen inputs and may not edit another package's files; a needed contract change is requested in writing. The
contracts are `docs/contracts.md` in the repository.

Frozen inputs (integrator): `schemas/model.schema.json`, `schemas/board-pack.schema.json`, the board packs
`host_sim` and `zcu102`, the reference model, the compiler core, and the runtime interface
`runtime/include/wf/wf.h` (signatures frozen).

| Package | Deliverable | Owns | Gate | Status at the time of writing |
|---|---|---|---|---|
| Integrator | Schemas, board packs, reference model, compiler core, artefact writer, command-line core, runtime interface, contracts, design document | `schemas/`, `packs/boards/`, `host/wf/` core, `docs/` | 0, 1 | Exists; 33 compiler-core tests pass |
| R runtime | C11 runtime for POSIX and for the FreeRTOS simulator: pools, contexts, timers, connections, ingress, application manager, heap guard, shared-memory ring and socket transports, tests with sanitizers | `runtime/`, `third_party/` | 1, 2 | In implementation |
| K native generator | Message types and codecs, component API and plumbing, per-process assembly and entry point, build files, generated tests and harness, user templates, reference user logic, `wf build`, `wf run`, `wf test` | `host/wf/generators/native/`, `examples/ref_waveform/user/`, `tests/native/` | 1, 2 | In implementation |
| F FPGA backend | AXI4-Lite register block, AXI4-Stream shell, wrapper, user core template, register maps, C register header, testbenches, vendor script, Verilated FPGA process | `host/wf/generators/fpga/`, `hdl/`, `tests/fpga/` | 3 | In implementation |
| C SCA and documents | SPD, SCD, PRF, SAD, DCD; IDL; C++ base interfaces and adapters; mapping document; traceability file; architecture, interface and memory documents | `host/wf/generators/sca/`, `host/wf/generators/docs/`, `tests/sca/`, `tests/docs/` | 1 | In implementation |
| S studio | Canvas editor, local service, component library | `studio/`, `host/wf/service.py`, `library/`, `tests/studio/` | 2 | In implementation |
| M agent tools | Analysers, typed tool kernel, MCP server, bounded assistant | `host/wf/agent/`, `tests/agent/` | 5 | In implementation |
| P pack SDK | `wf pack` commands, SoC family templates, importers, acceptance suite, further packs, board-pack guide | `host/wf/packsdk.py`, `packs/soc/`, `tests/packs/`, `docs/board-packs.md` | 2 | In implementation |

"In implementation" means exactly that: no result of these packages is stated in this package. What was built and
run by delivery is in `docs/status.md` at the repository root, and `verification/rtm.csv` is updated from it.

Dependencies: K needs R to link and run (it develops against the interface header until R is ready). F's Verilated
process needs R. `host_split` needs R's FreeRTOS platform. S and P call K's build and run commands when present.
C and M depend only on the compiler core.

## 4. Team and responsibilities

As in v0.1, with one addition. The architect owns the model and the SRS; the compiler engineer the plan and
generation; the runtime engineer the runtime interface, the operating-system abstraction and memory; the **platform
integrator owns board packs and their qualification evidence**; the FPGA engineer the shells and, outside the
tool, timing closure; the SCA specialist the mapping, applicability and Core Framework integration; the security
engineer the tool kernel policy and, later, the sandbox; an independent verification engineer the oracles and
acceptance; the product engineer the editor. One owner per story; contracts are frozen before parallel work. No
builder approves its own release.

## 5. Decisions

Closed or changed since v0.1:

| ID | v0.1 open decision | State in v0.2 |
|---|---|---|
| `D01` | Select the reference board and vendor tools | Partly closed: the family is Zynq UltraScale+ (owner). ZCU102 then ZCU111 are suggested; the boards to buy and the tool licences are open |
| `D02` | Select the SCA profile, units of functionality, AEP, PSM and Core Framework | Partly closed: SCA 4.1, Lightweight profile for the reference model, in-house lifecycle runtime first. Units of functionality, AEP, PSM and the external Core Framework are open |
| `D10` | Approve product scope and supported transports | Closed for v0.2: direct, local queue, shared-memory ring, Unix socket, RPMsg (control and events), AXI4-Lite, AXI4-Stream |
| `D12` | Approve schema extensions for multiple contexts, hardware resources and the SCA claim | Closed by schema v0.2. Request-reply and stream interfaces remain a later extension |

Still open from v0.1: `D03` C++ toolchain and exception policy per target; `D04` permitted memory profiles per
component; `D05` latency, throughput and stack targets on a real workload; `D06` host packaging and isolation
class; `D07` dependencies, distribution licence and IP ownership; `D08` AI data classification and budget; `D09`
independent verifier and acceptance authority; `D11` deployment authorisation and lab access.

New:

| ID | Decision needed | Needed by |
|---|---|---|
| `D13` | Can an RTOS component be an SCA component directly (Appendix B), or only behind a device proxy? | Gate 2 |
| `D14` | Which emulator for tier T2 (QEMU or Renode), and who maintains the emulated board | Gate 2 |
| `D15` | Zephyr version and board support for the real-time cores of the chosen board | Gate 2 |
| `D16` | Route to an assessment: JTEL access for the company, or another authority; and the IRSA test process | Gate 4 |
| `D17` | External Core Framework supplier, or extend the in-house runtime to a declared profile | Gate 4 |

Each decision is recorded as an ADR in `01-Research-and-decisions.md` with owner, date, rationale and its effect on
the SRS and the trace matrix. Until a decision is closed, no production support and no conformance is claimed for
what depends on it.

## 6. Risks added by this ordering

- **Gate 0 rests on documents not yet read.** The profile, the platform-specific mapping and the RTOS question
  depend on the SCA 4.1 appendices.
- **Running on the in-house runtime is not conformance evidence.** The product stays SCA-targeting until gate 4
  and an independent assessment.
- **Host simulation can flatter the design.** It shares one clock and one memory model; cache, interrupts and
  timing appear only in emulation and on hardware.
- **Several boards multiply the test work.** Each pack is re-tested on tool and operating-system upgrades; the
  qualification levels keep untested combinations from being offered as supported.
- **Parallel packages can drift.** The frozen contracts, written contract requests and an integration run of the
  reference waveform after each package lands are the control.

## 7. Definition of done

A story is done when it is implemented against a frozen requirement, the source is reviewed, the oracle is
independent where that matters, a real artefact was built and run, negative paths are included, no user-owned file
was overwritten, memory and security rules were checked, documents and the trace matrix are updated and the
evidence is recorded with its tier. A measurement cannot waive a functional failure. Gate acceptance needs an
independent sign-off; a model's opinion or a lower-tier result cannot replace it.

This package is ready for design review. It is not frozen and it is not a statement that the implementation is
complete.
