# WaveForge: revised architecture and roadmap (v0.2 direction)

16 December 2026. This applies three owner decisions to the Engineering Baseline v0.1 and to the eight changes in `WaveForge baseline design review.md`. It replaces the baseline's milestone order; everything in the baseline not mentioned here stands.

## Decisions applied

| # | Decision | Effect |
|---|---|---|
| 1 | SCA 4.1 is the first standard, IRSA the second | Already recorded in the review |
| 2 | SCA moves to the front of the roadmap | The model is SCA-shaped from the first schema, and the first gate produces SCA artefacts |
| 3 | Boards are addable; more than one is supported | Board support becomes a pack with an SDK and an acceptance suite; the core holds no board-specific code |
| 4 | Focus on Linux, RTOS and FPGA interfaces | These three are the execution domains of the first releases. Bare-metal moves out of them |

On decision 4, I have read "focus on Linux, RTOS and FPGA" as dropping bare-metal from the first releases, not from the product. It stays a reserved target kind and can return later as a no-OS profile of the RTOS adapter.

## What SCA-first changes in the design

**The model takes SCA's semantics, and the native transports become the transfer mechanisms.** In the baseline the native model came first and SCA was mapped onto it at gate D. Now the order is reversed:

- A component has provides and uses ports typed by an interface, configurable and queryable properties, and the SCA lifecycle (initialize, configure, start, stop, release). The baseline's native state machine becomes the implementation behind it.
- A component is one of the SCA kinds: application component, device or service.
- The assembled system is an SCA application; the software assembly descriptor is generated from the connection graph.
- The schema's `profile` field stops being fixed to `native`. The profile is `sca41` with a selected SCA profile and units of functionality, loaded from a catalogue so IRSA can be added later as data.

**The Linux / RTOS / FPGA focus fits SCA better than the bare-metal plan did.** SCA 4.1 is reported to define Lightweight and Ultra-Lightweight POSIX profiles for RTOS-class processors. An RTOS with a POSIX subset may therefore host an SCA component directly, where a bare-metal core had no confirmed place in the standard. That removes what the research flagged as the largest standards risk, subject to reading SCA 4.1 Appendix B, which was blocked in this session.

**FPGA parts sit behind an SCA device on Linux or the RTOS.** The device proxy speaks generated addressed messages in the style of MHAL, rendered as register access and AXI4-Stream toward the logic. The FPGA part is inside the product boundary but is never claimed as independently conformant, as the baseline already rules.

**The Core Framework can no longer wait.** With SCA at the front, depending on a purchased Core Framework would block the first gate on procurement, and the one actively marketed SCA 4.1 Core Framework found in the research belongs to the main competitor. So:

- Generated code targets a narrow Core Framework adapter interface.
- A small in-house runtime for the Lightweight profile ships behind that adapter for development and testing. It carries no conformance claim.
- An adapter to an external qualified Core Framework follows when one is procured, and that is where conformance evidence comes from.

This amends the baseline's ADR-02, which integrated an external Core Framework first.

## Addable boards

Adding a board must not change the compiler, the generator or the runtime core. Board support is split into four pack types, each versioned, signed and locked per project as the baseline already requires.

| Pack | Holds | Changes when |
|---|---|---|
| SoC family | Processor clusters and architectures, inter-core signalling (mailbox or interrupt), cache and memory-protection facts, FPGA family, the platform layer implementation (clock, interrupt, cache, doorbell, DMA) | A new chip family is supported |
| Board | Memory map and reserved regions, clocks, peripherals, pins, the FPGA part, imported from the vendor hardware export | A new board is added |
| OS | Linux kernel and distribution versions, RTOS version and configuration fragments, supported POSIX subset | An OS or version is added |
| Toolchain | Compiler, vendor tools and their pinned versions | Tools are upgraded |

A board pack is mostly data. The code lives in the SoC family pack.

**Pack SDK.** Four commands make "we can add a board" a routine task:

- `wf pack import` builds a draft board pack from the vendor hardware export. For AMD parts this goes through the System Device Tree generator and Lopper; other vendors get their own importer.
- `wf pack validate` checks the pack against the pack schema and its SoC family.
- `wf pack test` runs the pack acceptance suite: build the reference application, then run every link the pack claims, first in emulation and then on hardware.
- `wf pack publish` signs the pack with its qualification level.

**Qualification levels** are the baseline's: `illustrative`, `experimental`, `qualified`. A pack reaches `experimental` on emulation evidence alone and `qualified` only with hardware-in-the-loop evidence. A link is offered in the editor only at the level its pack has earned.

**More than one board in a project.** The model keeps deployment separate from components, so one architecture can carry several deployment configurations, one per board, and be rebuilt for each without touching user code. A system spanning several boards connects them with the network transports (TCP or UDP), which the baseline schedules later.

**Which boards first.** The owner confirmed on 16 December 2026 that the Zynq UltraScale+ class is the family to explore first. It becomes the first SoC family pack: Cortex-A53 cores for Linux, Cortex-R5 cores for the RTOS, and programmable logic for the FPGA parts. Two boards of this family prove the board pack mechanism cheaply; a board from a second vendor proves vendor neutrality and follows at gate 4.

Suggested boards, still to be confirmed against what you have or can buy:

| Order | Board | Why |
|---|---|---|
| First | ZCU102 (Zynq UltraScale+ MPSoC evaluation board) | The vendor's reference board for this family. The OpenAMP project is reported to ship an emulated ZCU102 demo of RPMsg between the Linux and real-time cores, so gate 2 work can start before hardware arrives |
| Second | ZCU111 (Zynq UltraScale+ RFSoC evaluation board) | Same processor architecture with RF data converters on the chip, so it is the SDR-relevant target. The RPMsg latency measurements cited in the research were taken on this board |

A lower-cost board of the same family can stand in for either while the pack mechanism is being proven. The specific boards are not fixed by this document.

## Interface matrix for the three domains

| Link | Control | Data | Events |
|---|---|---|---|
| Linux to Linux | Unix-domain socket | In-process queue or shared-memory ring | Queue |
| Linux to RTOS | RPMsg | Shared-memory ring with doorbell interrupt | RPMsg |
| RTOS to RTOS (same core cluster) | Static queue | Static queue with loaned buffers | Queue |
| Linux to FPGA | AXI4-Lite register block | AXI4-Stream with DMA | Interrupt |
| RTOS to FPGA | AXI4-Lite register block | AXI4-Stream with DMA | Interrupt carrying a slot tick or timestamp |
| FPGA to FPGA | n/a | AXI4-Stream between generated wrappers | n/a |

Zephyr is the first RTOS and FreeRTOS the second. Each entry is a transport plugin under the baseline's contract, and each is available on a board only at the qualification level that board's pack has earned.

## Revised roadmap

Durations are not asserted, as in the baseline. The canvas editor is built in parallel from gate 1 as a view of the model and is required at the gate 2 exit.

| Gate | Scope | Exit demonstration |
|---|---|---|
| 0. Foundations | Read SCA 4.1 and Appendices B, D, E and F and the JTEL application requirements list. Choose the SCA profile, units of functionality and transfer-mechanism mapping. Write the SCA mapping document. Read IRSA-001 once and list its departures. Schema v0.2: SCA-shaped model with separate definition, implementation, instance, execution domain and deployment. Pack schema. Choose the first two boards | Approved schemas and mapping document; a written answer on whether an RTOS component can be an SCA component directly |
| 1. SCA on Linux | Command-line tool, model, generator, C11 runtime, memory profiles and checks. Generated SCA descriptors and interface and lifecycle skeletons for Linux components. In-house Lightweight runtime behind the Core Framework adapter. Traceability matrix populated for application components | A three-component SCA application installs, configures, starts, stops and releases on Linux; descriptors validate against the official definitions; no forbidden allocations |
| 2. Linux to RTOS, first board packs | Zephyr on the real-time cores. RPMsg control and shared-memory data links. The RTOS part as an SCA component or behind a device proxy, per the gate 0 answer. Emulation tier. Pack SDK. A second board of the same family added through the SDK alone. Canvas editor | The same SCA application runs split across Linux and the RTOS in emulation and on the first board; the second board builds and passes the pack acceptance suite with no core change |
| 3. FPGA interfaces | Register blocks and AXI4-Stream with DMA from Linux and from the RTOS. SCA device proxy for FPGA parts. MAC-to-PHY link template. HDL simulation and hardware-in-the-loop | A digital loopback through the FPGA, driven from both Linux and the RTOS, with measured latency against declared deadlines |
| 4. Assessment readiness | Adapter to an external qualified Core Framework. All applicable matrix rows with evidence. Second-vendor SoC family pack | A declared SCA scope ready for independent assessment; the reference application on a second vendor's board |
| 5. Optional agent layer | The baseline's broker and modes, plus catalogue and typed edit tools | Agent off: nothing changes. Agent on: controlled proposals pass the same gates |
| 6. Extension | IRSA catalogue. Bare-metal profile if a customer needs it. Product hardening: sandboxed runner, signed evidence store, role separation | Driven by an anchor customer |

## Changes to the baseline documents

| Baseline item | Change |
|---|---|
| ADR-02 (external Core Framework first) | In-house development runtime first behind an adapter; external Core Framework at gate 4 |
| Milestones A to F | Replaced by gates 0 to 6 above |
| `profile: native` in the system schema | `sca41`, with profile and units of functionality from a catalogue |
| `target.kind` | `linux`, `rtos`, `fpga` active; `baremetal` reserved |
| WF-RUN-04 (bare-metal, mandatory at B) | Deferred to gate 6 |
| WF-RUN-05 (RTOS adapter, later milestone) | Mandatory at gate 2 |
| WF-SCA-01 to 06 (all at gate D) | Descriptors, bindings and lifecycle at gate 1; proxies and boundary at gates 2 and 3; full trace and external evidence at gate 4 |
| WF-BUILD-02 (board packs) | Extended with new pack requirements: four pack types, the SDK, the acceptance suite, and "adding a board changes no core code" |
| WF-SEC-02, 05, 06 (sandbox, audit, role separation at A) | Moved to gate 6, as in review change 5 |

## Risks this ordering adds

- **Gate 0 depends on documents nobody on this project has read yet.** The SCA 4.1 appendices were blocked in this session. The profile, the transfer-mechanism mapping and the RTOS question all rest on them.
- **SCA weight arrives before the cross-domain value is proven.** Gate 1 is limited to application components in one profile on Linux to contain that.
- **Running on the in-house runtime is not conformance evidence.** The product stays an "SCA-targeting generator" until gate 4 and an independent assessment.
- **Multi-board support multiplies test work.** Each pack must be re-tested on tool and OS upgrades. The qualification levels keep unsupported combinations from being offered as supported.
