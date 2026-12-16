# 00 — Changes from baseline v0.1 to v0.2

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document lists every change between the WaveForge Engineering Baseline v0.1 and this v0.2 package: what v0.1
said and where, what v0.2 says, why it changed and what the change affects. It also lists what was kept, the
decisions the owner took between the two versions, and the corrections made to statements of fact. Read it first
if you reviewed v0.1.

![What changed from v0.1 to v0.2](diagrams/08-v01-to-v02-changes.svg)

## 1. Summary

The v0.1 baseline was reviewed on 16 December 2026 and found sound. It is kept; v0.2 is v0.1 with amendments, not a
new architecture. The amendments come from three sources:

1. **The design review** found eight changes worth making, four of them before the schemas are frozen. The largest
   was a gap inside v0.1 itself: requirement `WF-MODEL-03` asked for components, execution contexts, deployment
   targets and transport bindings to be separate, and the v0.1 schema put the target, the execution mode and the
   memory profile on the component.
2. **Owner decisions** changed the order of work: SCA 4.1 first and IRSA second; boards addable as data; the focus
   on Linux, RTOS and FPGA with bare metal reserved; Zynq UltraScale+ as the first SoC family; and a demonstration
   minimum on Linux.
3. **Implementation** started. v0.1 was a specification with a consistency checker. v0.2 is a specification plus
   the first implemented contracts: two schemas, two board packs, a reference model, the compiler core and the
   runtime interface. A few details changed when they met code.

In numbers: all 78 requirements of v0.1 are kept (38 unchanged, 34 amended, 6 deferred, none withdrawn) and 43 are
new, giving 121. The 21 verification groups are kept and 5 are added. The milestones A to F are replaced by gates
0 to 6.

## 2. Decisions taken by the owner

| # | Decision | Date | Effect on the baseline |
|---|---|---|---|
| O1 | SCA 4.1 is the first standard; IRSA is the second | 16 Dec 2026 | The model takes SCA's concepts from the first schema. IRSA becomes a second catalogue at gate 6 (`WF-SCA-09`). v0.1 did not mention IRSA |
| O2 | SCA moves to the front of the roadmap | 16 Dec 2026 | `WF-SCA-01` to `-03` move from gate D to gate 1. An in-house lifecycle runtime replaces "external Core Framework first" (`ADR-02` amended) |
| O3 | Boards are addable and more than one is supported | 16 Dec 2026 | New `WF-PACK` requirement family, pack schema, pack SDK and acceptance suite. One model carries several deployments |
| O4 | Focus on Linux, RTOS and FPGA interfaces | 16 Dec 2026 | Target kinds are `linux`, `rtos`, `fpga`. Bare metal (`WF-RUN-04`) is deferred to gate 6. The RTOS adapter (`WF-RUN-05`) becomes mandatory at gate 2 |
| O5 | Zynq UltraScale+ is the first SoC family | 16 Dec 2026 | Closes the family part of open decision `D01`. ZCU102 is the first board pack (illustrative); the specific boards to buy are still open |
| O6 | Build a working model now, in parallel work packages | 16 Dec 2026 | Schemas and the runtime interface were frozen as implementation contracts; seven work packages run against them |
| O7 | Demonstration minimum on Linux: complete generated code structure, SCA interfaces, a how-to-use guide and tests | 16 Dec 2026 | New requirements `WF-GEN-11`, `WF-GEN-14`, `WF-SCA-07`, `WF-QUAL-07`, `WF-QUAL-08`. The RTOS split and the FPGA part no longer gate the first demonstration |

One reading is ours, not the owner's words: decision O4 is taken to drop bare metal from the first releases, not
from the product. It can return as a no-OS profile of the RTOS adapter.

## 3. The eight review changes and where they landed

| # | v0.1 said | v0.2 says | Why | Impact |
|---|---|---|---|---|
| 1 | `contracts/system.schema.json`: a `component` carries `target`, `execution`, `memory_profile` and `stack_bytes`. The definition / instance / implementation split is a "planned extension" (`05-Metamodel.md` §5, open decision `D12`) | Five separate entities: component definition (ports, properties), implementation (one per target kind, with contexts, timers and handlers), instance, execution domain (from the board pack) and deployment. Several contexts per implementation | A component could not move between Linux and the real-time cores without being edited, could not be reused, and had one execution context. `WF-MODEL-03` already required the split | Schema rewritten as `model.schema.json` v0.2. `D12` closed. New `WF-MODEL-08`, `-09`. The v0.1 `loopback.json` example is replaced by the reference waveform |
| 2 | `06-Transport-contracts.md` §2 and `contracts/transport_api.h`: copy-only `try_send`; a loan API is future work | The generated port API is loan / commit / cancel / send from the first version. Inside a process a committed block reaches the handler without a copy. Between processes the frame is still encoded | User hooks are written against the port API. Adding loans later would change every user's code | New `WF-RUN-10`. `WF-RUN-09` amended. The transport interface itself still copies between processes |
| 3 | `system.schema.json`: `profile` fixed to `native`; a port carries one message; no properties. SCA at gate D (`11-Implementation-roadmap.md` §1). No mention of IRSA or MHAL | The model has `standard {name, version, profile}`, component kinds (application, device, service), uses and provides ports typed by an interface, and properties. SCA output is generated at gate 1. IRSA is a planned second catalogue. FPGA parts sit behind a device proxy in the manner of MHAL | A native model frozen without properties and interface kinds might not map onto SCA later. IRSA is the nearest open market for an Indian customer | `WF-MODEL-10`, `WF-SCA-07` to `-10` new; `WF-SCA-01` to `-04` amended |
| 4 | `06-Transport-contracts.md` §3: RPMsg and the shared-memory adapter side by side with no rule for choosing. Overflow is `return_full` or `drop_new` | Every connection has a link class (control, data, event). RPMsg is offered for control and events; the data path is a shared-memory ring. The validator rejects a class or payload mismatch and warns on RPMsg data. Overflow adds `drop_oldest` and `keep_latest`; a connection may declare a deadline | Reported RPMsg latency between the Linux and real-time cores is roughly 2 to 160 µs and variable. Periodic telecom data needs "keep the newest" and "count the late ones" | `WF-MODEL-11`, `WF-RUN-11`, `WF-IPC-11`, `WF-IPC-12` new; `WF-IPC-02` amended. The FAPI-style MAC-to-PHY template is not in v0.2; it stays planned for gate 3 |
| 5 | Gate A carries 47 of 78 requirements, including the sandboxed runner, signed packs, tamper-evident audit and role separation; the cross-domain link first appears at gate B | Gate 1 is SCA on Linux with the cheap invariants (no overwrite of user code, deterministic generation, heap checks). The sandbox, audit and role separation move to gate 6. The owner's SCA-first decision then replaced the "thin three-domain slice first" advice of the review | The governance machinery delayed the part of the product that is new | `WF-SEC-02`, `-05`, `-06` deferred to gate 6; `WF-SEC-03`, `WF-BUILD-01`, `WF-GEN-05`, `-06` split |
| 6 | `10-Verification.md` §1 and §4: host simulation and hardware; missing hardware means `BLOCKED` | Three evidence tiers: host simulation, full-system emulation, hardware. The host board pack runs all three domains as processes (the RTOS on the FreeRTOS simulator, the FPGA in Verilator). `BLOCKED` is still never a pass | remoteproc, RPMsg and device-tree glue were untestable without a board | `WF-BUILD-06`, `WF-BUILD-07` new; `WF-BUILD-04` amended |
| 7 | Board packs are signed capability manifests (`ADR-06`, `WF-BUILD-02`); nothing says how board facts get into one; tools are "candidates" | A pack schema and two packs exist. Facts are imported from the vendor hardware export or device tree, with provenance recorded. Named tools: Verilator, FreeRTOS POSIX simulator, CMake and Ninja, the GNU cross-compilers | "We can add a board" has to be a routine task, and twelve open decisions left room to rebuild things that exist | `WF-PACK-01` to `-09` new. The System Device Tree and Lopper route and an external register-map generator are not in v0.2 (see section 8) |
| 8 | `contracts/tools.json`: nine tools, one free-form patch in `proposal_create`, untyped `summary` results, a 256 KiB result cap against a 12,000-token run budget | A typed tool kernel: catalogue search and get, model slice, validate, plan summary, typed edit operations that build proposals, gated apply, generate, build and run; results typed and capped to fit the budget; one implementation served in-process and over MCP; deterministic analysers; a draft-from-prose flow | The owner's requirement was known components as tools; typed operations are easier for a model to get right and to validate | `WF-AI-11` to `-15` new; `WF-AI-03`, `-05`, `-06` amended. The v0.1 `tools.json` is superseded by the tool manifest generated from the implementation |

## 4. Other changes, by topic

### Model and schema

| v0.1 (`05-Metamodel.md`, `contracts/system.schema.json`) | v0.2 (`05-Metamodel.md`, `contracts/model.schema.json`) | Why |
|---|---|---|
| Top level: messages, targets, components, connections | Top level: `standard`, `messages`, `interfaces`, `components`, `assembly {instances, connections}`, `deployments` | Review change 1 |
| A port names a message | A port names an interface; an interface (style `push`) names a message | SCA ports are typed by interfaces; leaves room for request-reply |
| Field types: integers, bool, bytes | Adds `f32`, `f64` and fixed arrays | MAC and PHY messages need them. Enumerations and nested structures are still to come |
| `target` objects inside the model | Domains come from the board pack; the model only places instances on them | A target had no link to a board or processor cluster |
| A connection names a transport plug-in | A connection is architecture; the transport binding is in the deployment | Re-binding must not touch the architecture |
| Timers on the component, one execution mode | Timers and port handlers each assigned to a named context of the implementation | Owner requirement: a configurable number of threads and a timer service |
| Layout mentioned as separate | Layout in a sidecar file next to the model (`WF-MODEL-01`) | Keeps the model reviewable |

### Runtime and memory

| v0.1 (`07-Runtime-memory.md`, `04-LLD.md` §6 and §7) | v0.2 (`07-Runtime-memory.md`, `contracts/wf.h`) | Why |
|---|---|---|
| Lifecycle: init, configure, start, stop, release | SCA-shaped operations per component: initialize, configure, query, start, stop, release, run test; an application manager applies them in start order (devices, services, applications) with rollback | SCA first |
| Four memory profiles, per component | The same four profiles, per implementation | A component's Linux and RTOS implementations may differ |
| Enforcement by AST rules, link checks, run-time instrumentation and configuration | v0.2 implements the run-time part first: a link-time wrapper around the allocator that counts calls from strict contexts after the freeze and fails the run | Executable evidence early; the static checks remain planned |
| C++ wrappers and PMR in the first gate | C11 component API in v0.2. The C++ component API with PMR is deferred to gate 2 (`WF-MEM-06`). The generated SCA adapters are C++ and heap-free | Time; one API to stabilise first |
| Transport endpoint operations only | Adds connection objects with overflow policy, loan bound, statistics and deadline check, and an ingress object for the receiving side | The same behaviour on every transport |

### Links

| v0.1 (`06-Transport-contracts.md`) | v0.2 (`06-Transport-contracts.md`, `contracts/board-pack.schema.json`) | Why |
|---|---|---|
| Capability manifest per plug-in (`contracts/transport.schema.json`) | Capability, link class, payload limit and qualification per link in the board pack | What a link can do depends on the board |
| Endpoint version check | A 24-byte frame header on every cross-process message: type hash, sequence, length, flags, send time | Mismatch, loss and lateness are counted |
| FPGA streams modelled | One message is one AXI4-Stream packet carrying the same wire bytes as the software codec (`WF-IPC-13`) | Both sides agree by construction |

### SCA

| v0.1 (`09-SCA-conformance.md`, `03-HLD.md` §6) | v0.2 (`09-SCA-conformance.md`) | Why |
|---|---|---|
| External qualified Core Framework first (`ADR-02`) | In-house lifecycle runtime behind an adapter first, with no conformance claim; external Core Framework at gate 4 | Procurement would block gate 1, and the one marketed SCA 4.1 Core Framework found belongs to the main competitor |
| Descriptors and IDL at gate D | Descriptors (SPD, SCD, PRF, SAD, DCD), IDL, C++ base interfaces and per-component adapters generated at gate 1 | Owner decisions O2 and O7 |
| Claim discipline: "SCA-targeting generator", no conformance claim | Kept, and made a checked rule (`WF-SCA-10`) | Unchanged in substance |
| 91-row starter matrix keyed by official tags | Kept as the working trace (`verification/sca-matrix.csv`); the generated traceability file is keyed by capability with the official tag column left empty | The official list was not reachable; tags are not invented |

### Verification and roadmap

| v0.1 | v0.2 | Why |
|---|---|---|
| `10-Verification.md`: groups V01 to V21 | V01 to V21 amended, V22 to V26 added | New scope |
| End-to-end matrix A to E | Acceptance ladder: `host_linux`, `host_split`, `host_full`, `zcu102` cross-compile, emulation, hardware | One reference waveform, re-deployed |
| `11-Implementation-roadmap.md`: stages 0, A to F | Gates 0 to 6; work packages R, K, F, C, S, M, P | Owner decisions O2 to O6 |
| Open decisions D01 to D12 | D01 partly closed (family chosen), D10 and D12 closed, D02 partly closed (standard and profile; units of functionality, AEP and PSM open); the rest open | See `11-Implementation-roadmap.md` §5 |

## 5. Per-document change table

| v0.1 document | v0.2 document | Change |
|---|---|---|
| (none) | `00-Changes-from-v0.1.md` | New: this document |
| `README.md` | `README.md` | Rewritten for the v0.2 file set and status; core invariants kept |
| `01-Research-and-decisions.md` | same name | Landscape updated from the research report with verified / reported labels; `ADR-02`, `-03`, `-06`, `-08`, `-09`, `-12` amended; `ADR-16` to `ADR-28` added |
| `02-SRS.md` | same name | 78 requirements kept with a change status; 43 added; gates renumbered; `WF-PACK` family added |
| `03-HLD.md` | same name | Architecture redrawn around model, board packs, compiler, backends and runtime; deployment across three domains |
| `04-LLD.md` | same name | Compiler pipeline, IR, backends, output tree, generated API and process contract as implemented |
| `05-Metamodel.md` | same name | Schema v0.2 entities and rules |
| `06-Transport-contracts.md` | same name | Link classes, interface matrix, frame header, shared-memory ring, FPGA stream framing |
| `07-Runtime-memory.md` | same name | Runtime objects, loan API, heap guard, profiles per implementation |
| `08-Agentic-engineering.md` | same name | Three layers: analysers, tool kernel and MCP, bounded assistant |
| `09-SCA-conformance.md` | same name | SCA-first mapping, in-house runtime, generated interface code, IRSA plan |
| `10-Verification.md` | same name | Evidence tiers, acceptance ladder, new groups, blocked items |
| `11-Implementation-roadmap.md` | same name | Gates 0 to 6, work packages, decisions |
| `contracts/system.schema.json` | `contracts/model.schema.json` | Replaced (review change 1) |
| `contracts/transport.schema.json` | `contracts/board-pack.schema.json` | Replaced: capability data moved into board packs |
| `contracts/transport_api.h` | `contracts/wf.h` | Replaced by the full runtime interface, which contains the transport interface |
| `contracts/tools.json` | described in `08-Agentic-engineering.md` | Superseded by the tool manifest generated from the implementation |
| `examples/loopback.json`, `local_queue.plugin.json` | `examples/` reference waveform model and plans | Replaced by the three-component reference waveform with four deployments |
| `reference/sources.md` | same name | Updated |
| `verification/rtm.csv` | same name | 121 rows; columns added for title, change status, method and verifying artefact |
| `verification/sca-matrix.csv` | same name | Kept as the starter matrix; all rows still undetermined and not run |
| `verification/check_package.py` | same name | Rewritten for the v0.2 file set; standard library only |
| (none) | `diagrams/*.svg` | New: nine block diagrams |

## 6. Kept unchanged

These parts of v0.1 are adopted as written. On each, v0.1 was at least as careful as the review's own
recommendation.

- One versioned JSON model as the source of truth; the canvas is a view; SCA XML is an output.
- Model, then resolved plan, then target artefacts (`ADR-01`); deterministic generation; diagnostics with stable
  rule identifiers.
- Generated and user code in separate trees with an ownership manifest; a hand edit to generated code is a
  conflict, never a silent overwrite (`ADR-10`, `WF-GEN-03`).
- One C11 runtime interface on every software target (`ADR-03`).
- The four memory profiles `STATIC_ONLY`, `NO_HEAP`, `INIT_ONLY`, `MANAGED`, and the refusal to make a
  whole-process heap claim on Linux (`ADR-04`, `ADR-14`).
- An explicit little-endian wire codec with a type hash; no raw structure crosses a link (`ADR-05`).
- Static linking and build-time transport selection on targets (`ADR-07`).
- Qualification levels `illustrative`, `experimental`, `qualified`, and "no invented hardware addresses".
- The SCA claim discipline: "SCA-targeting", separate claims for tool, application and operating environment, a
  matrix whose rows start as `UNDETERMINED` and `NOT_RUN`.
- The agent layer off by default, deterministic tools first, proposal-only writes, budgets, and no automatic
  fall-back between providers (`ADR-09`, `ADR-15`).
- Evidence rules: real artefacts are built and run; `BLOCKED` is never a pass; the builder does not approve its
  own release; measured-only timing claims (`ADR-13`).
- FPGA scope: interface wrappers only; timing closure and clock-domain sign-off stay with the FPGA engineer.
- The non-goals of the SRS.

## 7. Corrections and checks of v0.1 facts

| Item | Finding |
|---|---|
| v0.1 package check | Run and reproduced: 78 requirements, 21 verification groups, 91 SCA starter rows, 9 draft tools |
| `contracts/transport_api.h` | Compiles cleanly as C11 and as C++17 |
| Worked numbers in v0.1 | Recomputed and correct: the 262-byte maximum wire size of the sample message, the 21,408-byte queue ledger, the golden vector `04 03 02 01 02 00 AA BB` |
| Requirement versus schema | `WF-MODEL-03` required a separation that the v0.1 schema did not implement. Fixed in schema v0.2 |
| Gate A size | 47 of the 78 requirements were mandatory at gate A. Rebalanced |
| Tool budget | A 256 KiB tool-result cap did not fit a 12,000-token run budget. v0.2 sizes the cap to the budget |
| RTOS order | The review suggested Zephyr before FreeRTOS, citing a vendor status for the Cortex-R52. That core is not the Cortex-R5 of Zynq UltraScale+, so the status must be confirmed for the chosen board. v0.2 implements FreeRTOS first because its POSIX simulator runs as a host process |
| IRSA | Not mentioned in v0.1. Reported (not read in full): IRSA 1.0 released by DRDO in October 2025, built on SCA 4.1 |
| MHAL | Not mentioned in v0.1. Now the stated model for reaching FPGA parts through a device proxy |
| Vendor tools | Reported: AMD removed XSCT in 2026.1 and lists a last PetaLinux release. Importers should target the current vendor flow |
| External references of v0.1 | Not checked: many hosts were not reachable |

Statements marked "reported" came from search-result summaries and should be re-read at the source before they
are quoted in a proposal or contract.

## 8. Review advice not yet in v0.2

These were recommended and are not implemented or specified in detail yet. They remain planned.

- Full-system emulation of the first board (tier T2).
- Board packs derived through AMD's System Device Tree generator and Lopper. v0.2 has simpler importers for the
  hardware hand-off file and device-tree source, tested on synthetic files only.
- An existing register-map generator behind an adapter. v0.2 generates the register block itself.
- Shared memory regions declared once and emitted to device tree, linker script and memory-protection setup.
- A FAPI-style MAC-to-PHY link template.
- Enumerations and nested structures in messages; request-reply interfaces.
- A rename operation that moves user files with the element. v0.2 reports orphaned user files.
- The process-default PMR resource set to the null resource; Clang's non-blocking attribute and
  RealtimeSanitizer; a MISRA C++:2023 deviation note for PMR.
- The EU Cyber Resilience Act in the supply-chain work.
- Splitting board support into four pack types. v0.2 has one board file plus SoC family templates.

## 9. Status

At the time of writing, the schemas, two board packs, the reference model, the compiler core (33 passing tests),
the runtime interface header and the implementation contracts exist. The work packages are being implemented.
Nothing else is stated here as built or run. The delivery status is in `docs/status.md` at the repository root.
