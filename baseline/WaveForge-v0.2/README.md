# WaveForge — engineering baseline

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

WaveForge is a model-driven platform for building communication waveforms on heterogeneous SoCs. You draw the
architecture as components and connections, place each part on Linux, an RTOS or the FPGA, and the tool generates
the interfaces, threads, timers, transports, SCA-targeting descriptors and interface code, tests and documents.
You write the logic.

This package is the design baseline for review. It supersedes the Engineering Baseline v0.1 and keeps its
structure so the two can be read side by side. It is a proposed baseline: not a product, not a statement that any
SCA requirement is met, and not evidence that anything ran on a target.

![System overview](diagrams/01-system-overview.svg)

## If you reviewed v0.1, start here

`00-Changes-from-v0.1.md` lists every change with what v0.1 said, what v0.2 says, why, and the impact. Each
numbered document also opens with a short "Changes from v0.1" box.

![What changed from v0.1 to v0.2](diagrams/08-v01-to-v02-changes.svg)

What is new in v0.2, in brief:

- **SCA first, IRSA second.** The model carries SCA's concepts (component kinds, typed ports, properties,
  lifecycle) from the first schema, and SCA output is generated at the first gate.
- **Architecture separate from deployment.** Component definition, implementation, instance, execution domain and
  deployment are separate entities. One model carries several deployments.
- **Boards are data.** A board pack describes domains, links, transports and their qualification. Adding a board
  changes no tool code. Zynq UltraScale+ is the first family.
- **Linux, RTOS and FPGA.** These are the active target kinds; bare metal is reserved.
- **Link classes.** Control, data and event links have different default transports; RPMsg is not offered for data.
- **Loan-based ports and a heap guard.** The user-facing port API loans buffers from the first version; a
  link-time allocator wrapper turns the memory claim into a test result.
- **All three domains on the host.** The RTOS part runs on the FreeRTOS simulator and the FPGA part as RTL in
  Verilator, each as a process, so cross-domain work does not wait for a board.
- **A typed tool kernel.** The optional agent layer is deterministic analysers first, then typed tools served
  in-process and over MCP, then a bounded assistant that can only propose.
- **Implementation has started.** v0.1 was a specification. v0.2 comes with the first implemented contracts.

## Reading order and authority

| # | Document | Content |
|---|---|---|
| 0 | `00-Changes-from-v0.1.md` | The delta from v0.1, owner decisions, what was kept, corrections |
| 1 | `01-Research-and-decisions.md` | Evidence and how to read it, prior work, decisions (`ADR-*`), open research |
| 2 | `02-SRS.md` | Normative requirements (`WF-*`), each with gate, priority, change status and acceptance |
| 3 | `03-HLD.md` | Architecture, building blocks, deployment across domains, trust boundaries |
| 4 | `04-LLD.md` | Compiler pipeline, resolved plan, backends, output tree, generated API, process contract |
| 5 | `05-Metamodel.md` with `contracts/model.schema.json` and `examples/` | The model and its semantic rules |
| 6 | `06-Transport-contracts.md` with `contracts/board-pack.schema.json` and the two board packs | Links, transports, wire format, board packs |
| 7 | `07-Runtime-memory.md` with `contracts/wf.h` | Runtime objects, memory profiles, heap guard, scheduling |
| 8 | `08-Agentic-engineering.md` | The optional agent layer, its tools, security and budgets |
| 9 | `09-SCA-conformance.md` with `verification/sca-matrix.csv` | SCA mapping, product boundary, evidence plan; no conformance claim |
| 10 | `10-Verification.md` with `verification/rtm.csv` | Evidence tiers, verification groups, acceptance ladder, what is blocked |
| 11 | `11-Implementation-roadmap.md` | Gates 0 to 6, work packages, open decisions |
| | `diagrams/` | Nine block diagrams, also collected in `diagrams/design-diagrams.html` |
| | `reference/sources.md` | External sources with their evidence label |
| | `verification/check_package.py` | Consistency check of this package only |

The SRS takes precedence over architecture prose, and the contracts in `contracts/` take precedence over examples.
A conflict between documents is a defect to report, not something to resolve by guessing. The contracts are the
versioned interfaces the implementation is being built against; changing one needs an explicit revision and the
matching trace and test updates.

## Diagrams

| Diagram | Shows |
|---|---|
| [01 System overview](diagrams/01-system-overview.svg) | From canvas to running code |
| [02 Architecture blocks](diagrams/02-architecture-blocks.svg) | Model, board packs, compiler, backends, runtime, agent layer |
| [03 Deployment across domains](diagrams/03-deployment-domains.svg) | One waveform on Linux, RTOS and FPGA; host simulation and board |
| [04 Runtime blocks](diagrams/04-runtime-blocks.svg) | Contexts, timers, connections, pools, transports |
| [05 Generated structure](diagrams/05-generated-structure.svg) | The generated tree and the user tree |
| [06 SCA mapping](diagrams/06-sca-mapping.svg) | Model elements to SCA artefacts and interfaces |
| [07 Agent security](diagrams/07-agent-security.svg) | Tool kernel, proposals, approval |
| [08 v0.1 to v0.2](diagrams/08-v01-to-v02-changes.svg) | What changed |
| [09 Implementation plan](diagrams/09-implementation-plan.svg) | Gates, work packages, acceptance ladder |

## Core invariants

Kept from v0.1:

- The compiler and every mandatory test work without a language model and without the internet.
- The model is authoritative, generated output is disposable, user code is preserved.
- No allocator call in generated code, in the runtime or in checked user contexts. Scoped profiles distinguish
  static-only, heap-free, allocation-free after initialisation, and managed.
- Platform support is a capability backed by evidence, not an entry in a list.
- SCA claims are limited to an explicit, verified scope and the stated product boundary. Until then the product is
  SCA-targeting.
- Evidence comes from real tools and executed artefacts. An AI review cannot grant acceptance.

Added in v0.2:

- Architecture and deployment are separate; re-targeting does not change user code.
- A board is added as data; a pack never claims more than its evidence and never contains an invented address.
- Evidence from host simulation is never recorded as evidence for emulation or hardware.

## Status

At the time of writing the foundations exist: the model and board-pack schemas, the board packs `host_sim` and
`zcu102`, the reference waveform model with four deployments, the compiler core with 33 passing tests, the runtime
interface header and the implementation contracts. Seven work packages (runtime, native generator, FPGA backend,
SCA and document backends, editor, agent tools, pack SDK) are being implemented against them.

Nothing else is stated in this package as built or run. `verification/rtm.csv` carries the status and evidence of each
requirement from the runs recorded in `docs/status.md` (17 December 2026: 87 PASS, 27 PARTIAL, 5 BLOCKED, 2 FAIL);
every row of `verification/sca-matrix.csv` is undetermined and not run. The delivery status, with what was actually built and run,
is in `docs/status.md` at the repository root; the trace matrix is updated from it.

Nothing has run on hardware. The `zcu102` board pack is illustrative. The official SCA 4.1 descriptor definitions
and the JTEL requirements list were not reachable, so the generated descriptors are unvalidated against them. No
board, Core Framework, licence or model provider has been procured.

## Quick check

From this directory:

```
python3 -I verification/check_package.py
```

Python 3.11 or later, standard library only. It checks that the listed files exist, that every requirement in the
SRS appears exactly once in the trace matrix and the other way round, that verification groups and decision
identifiers resolve, that the SCA starter matrix is well formed and makes no claim, that the JSON under
`contracts/` and `examples/` parses (and validates against the schemas when the `jsonschema` package is
installed), that relative links and diagram references resolve, and that no sentence reads as a conformance
claim. The last recorded output is `verification/package-check.txt`.

It checks the package against itself. It is not the compiler and proves nothing about the runtime, a target or SCA.
