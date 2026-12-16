# 03 — High-Level Design

Version 0.2 · 2026-12-16

**Purpose.** This document describes the architecture of WaveForge v0.2 at the level of blocks,
boundaries and flows: what the parts are, what each one owns, how a drawn waveform becomes
executables and RTL, and which trade-offs were taken. It follows the section structure of the
v0.1 HLD so the two can be read side by side. Detailed module and API design is in 04; the model
is in 05; transports in 06; runtime and memory in 07.

> **Changes from v0.1**
> - The component model is split into reusable **definitions**, **implementations** per target
>   kind, **instances** in an assembly, and **deployments**. v0.1 had one `component` that mixed
>   all four and was bound to one target.
> - **Board packs** replace the `targets` list inside the model. A board is a data file with
>   domains, links, transports and qualification; adding a board changes no code.
> - **SCA 4.1 is in the model from the start** (`standard`, component kinds, properties,
>   SCA-shaped lifecycle) instead of a later gate D extension. IRSA follows as a second profile.
> - The target scope is narrowed to **Linux, RTOS and FPGA**. Bare metal is out of scope for v0.2
>   and has no value in the schema.
> - A **host simulation board** (`host_sim`) runs all three domains as host processes: Linux
>   natively, the RTOS part on the FreeRTOS POSIX simulator, the FPGA part in Verilator. v0.1
>   only described a host-only loopback.
> - The data path uses a **loan API** (loan, fill in place, commit). v0.1 was copy mode only.
> - The v0.1 blocks **evidence store, release gate, isolated build runner, signed catalogue and
>   project service with transactions** are not built in v0.2. They remain the direction for a
>   production release; v0.2 replaces them with a manifest, a deterministic generator, test
>   suites and a local single-user service.
> - The agent layer is realised as a **typed tool kernel served in-process and over MCP**, with
>   deterministic analysers that need no language model.

**Status.** The foundations exist and are tested (schemas, two board packs, the compiler core,
the runtime API header, the contracts). The runtime, the generator backends, the studio, the agent
layer and the pack SDK are being implemented against those contracts. Where this document
describes one of those, it describes the design they are built to. Delivery status is in
`docs/status.md` in the repository.

## 1. Context and architecture

![System overview](diagrams/01-system-overview.svg)

```mermaid
flowchart TB
  UI[Studio canvas] --> SVC[Local service]
  CLI[wf command line] --> COMP
  SVC --> COMP[Compiler: schema, rules, resolution]
  MODEL[(model.json)] --> COMP
  PACKS[(Board packs)] --> COMP
  COMP --> IR[(Resolved IR)]
  IR --> NAT[Native C backend]
  IR --> FPGA[FPGA backend]
  IR --> SCA[SCA backend]
  IR --> DOCS[Docs backend]
  NAT & FPGA & SCA & DOCS --> WR[Artifact writer + manifest]
  WR --> GEN[OUT/gen generated]
  WR -. templates, once .-> USER[user/ user-owned]
  GEN & USER & RT[Runtime library] --> BUILD[wf build]
  BUILD --> RUN[wf run / wf test]
  AG[Agent layer, optional] --> KERNEL[Typed tool kernel]
  KERNEL --> COMP
  KERNEL --> PROP[(Pending proposals)]
  PROP -->|human approval, re-validation| MODEL
```

Boundaries, in the order v0.1 listed them:

- **A, authoring.** The studio and the CLI accept a JSON model. Loading rejects duplicate keys and
  files above 8 MiB; the schema rejects unknown fields. The model contains no expressions and
  nothing executable.
- **B, compiler and generators.** Trusted code plus board packs. Backends are pure functions of the
  IR; only the artifact writer touches the file system, and it refuses absolute paths, `..` and
  symlink targets.
- **C, build and run.** `wf build` and `wf run` invoke the toolchains named by the board pack with
  argument vectors (no shell). v0.2 does **not** isolate the build in a sandbox; the v0.1
  isolated worker is not built.
- **D, agent.** The agent layer reaches the project only through typed tools scoped to one project
  directory. It has no shell, file or network tool. It proposes; it does not apply.
- **E, deployed application.** A generated executable links the runtime and user code only. It has
  no dependency on the compiler, the studio, Python, a language model or MCP.
- **F, management and data.** In v0.2 management (lifecycle, properties) and data share a process
  but not a path: management goes through the application manager, data through connections.

## 2. Architectural building blocks

![Architecture blocks](diagrams/02-architecture-blocks.svg)

| Block | Responsibilities | Interfaces / ownership | Where |
|---|---|---|---|
| Model | The single source of truth: types, components, assembly, deployments, standard | JSON file validated by `schemas/model.schema.json`; layout is a sidecar file | `examples/*/model.json` |
| Board packs | What a board offers: domains, links, transports with classes and limits, memory regions, FPGA facts, qualification | JSON validated by `schemas/board-pack.schema.json`; read-only input of the compiler | `packs/boards/` |
| Compiler | Load, schema check, semantic rules, resolution against the pack, IR | `wf.compiler`: `validate_model_file`, `compile_file`, `plan_ir`, `generate`; diagnostics with stable rule ids | `host/wf/` |
| Native backend | C message types and codecs, component API and plumbing, per-process assembly and entry, component tests, CMake | `plan(ir) -> list[Artifact]` | `host/wf/generators/native` |
| FPGA backend | AXI4-Lite register block, AXI4-Stream ports, wrapper, top level, C register header, Verilator testbench and bridge process, Vivado script | `plan(ir)` | `host/wf/generators/fpga`, `hdl/` |
| SCA backend | SPD, SCD, PRF, SAD, DCD descriptors, IDL, C++ interface classes and adapters, mapping and traceability | `plan(ir)`; emits nothing when the standard is `native` | `host/wf/generators/sca` |
| Docs backend | Architecture document, interface control document, memory ledger | `plan(ir)` | `host/wf/generators/docs` |
| Artifact writer | Publishes artifacts, enforces generated/user ownership, detects hand edits, writes the manifest | `write_artifacts`; `wf-manifest.json` | `host/wf/artifacts.py` |
| Runtime library | Pools, contexts, timers, connections, ingress, transports, application manager, heap guard | One C11 header `wf/wf.h` (ABI 1); static linking; no dependency on the tool | `runtime/` |
| Build and run | Configure and build per domain toolchain, launch all processes of a host deployment, aggregate results | `wf build`, `wf run`, `wf test`; the process contract | `host/wf/commands` |
| Studio | Canvas, inspectors, deployment view, diagnostics, generate/build/run | Local HTTP JSON API on loopback; every check goes to the compiler | `studio/`, `host/wf/service.py` |
| Pack SDK | Scaffold, validate, import and test board packs | `wf pack new/validate/import/test` | `host/wf/packsdk.py` |
| Agent layer | Deterministic analysers, typed tool kernel, MCP server, bounded assistant | Tools with JSON schemas; proposal store; audit log | `host/wf/agent/` |

Blocks of v0.1 with no counterpart in v0.2: signed catalogue, project service with transactions
and locks, isolated build workers, evidence store, release gate. See section 9.

## 3. View separation and modelling flow

v0.2 keeps the v0.1 principle that views are separate, and realises it in the model structure.

| View | v0.2 realisation |
|---|---|
| Logical | `messages`, `interfaces`, `components` (definitions with ports and properties), `assembly.instances`, `assembly.connections` |
| Implementation | `components[].implementations[]`: target kind, language, memory profile |
| Execution | `implementations[].contexts[]`, `timers[]`, `handlers[]`: which thread or task runs which port handler and timer |
| Deployment | `deployments[].placements[]`: instance to domain, implementation and process |
| Connection | `deployments[].bindings[]`: connection to transport; the connection's class, depth, overflow policy and deadline stay in the assembly and do not change with the transport |
| Resource | The board pack: domains, links, memory regions, FPGA facts |
| SCA | `standard`, component `kind`, properties, the lifecycle; realised by the SCA backend |
| Layout | Sidecar `<model>.layout.json`; never in the model and never in a digest |

**Architecture and deployment are separate.** The assembly says what the waveform is; a deployment
says where each instance runs and how each connection travels. One model carries several
deployments. The reference waveform has four: one Linux process, Linux plus RTOS, Linux plus RTOS
plus FPGA, and the same three domains on a ZCU102. User code is identical in all four.

**Flow.** Edit the model, validate (diagnostics), choose a deployment, generate, write hook
bodies, build, test, run. Each step is a CLI command and a studio button; the studio calls the
same compiler through the service and holds no second copy of the rules.

## 4. Reference vertical slice

![Deployment and domains](diagrams/03-deployment-domains.svg)

The v0.1 slice was a non-RF echo across three targets. v0.2 keeps that intent and makes it a
three-component waveform, `RefWaveform`:

```mermaid
flowchart LR
  subgraph APU[Linux domain]
    APP[AppSource\napplication]
  end
  subgraph RPU[RTOS domain]
    MAC[MacScheduler\napplication]
  end
  subgraph PL[FPGA domain]
    PHY[PhyLoopback\ndevice]
  end
  APP -- "Pdu, c_app_mac" --> MAC
  MAC -- "Burst, c_mac_phy, deadline 2 ms" --> PHY
  PHY -- "Burst, c_phy_mac" --> MAC
  MAC -- "Pdu, c_mac_app" --> APP
```

`AppSource` sends numbered PDUs. `MacScheduler` queues them and releases at most `slot_budget` per
slot tick as bursts. `PhyLoopback` returns each burst. `MacScheduler` turns bursts back into PDUs,
and `AppSource` checks sequence and content and requests stop when all have returned. The run
passes when `pdus_ok == total_pdus`, no connection dropped a message and no heap violation was
counted.

| Deployment | Linux (`apu`) | RTOS (`rpu`) | FPGA (`pl`) | Cross-domain transports |
|---|---|---|---|---|
| `host_linux` | app, mac, phy in one process | | | none (`local_queue`) |
| `host_split` | app, phy | mac | | `shm_ring` |
| `host_full` | app | mac | phy as RTL | `shm_ring`, `axi_stream` |
| `zcu102` | app | mac | phy as RTL | as the pack offers; illustrative |

### Domains and execution modes

| Domain | On `host_sim` | On Zynq UltraScale+ (`zcu102`) |
|---|---|---|
| Linux | `native_process`: an ordinary host process | `target`: the same sources cross-compiled with `aarch64-linux-gnu-gcc` for the Cortex-A53 cluster |
| RTOS | `freertos_posix_sim`: a host process running the FreeRTOS kernel on its POSIX port, with statically allocated tasks and no FreeRTOS heap | `target`: the same sources for the Cortex-R5F with `arm-none-eabi-gcc`; in v0.2 a compile check only |
| FPGA | `verilated_process`: the generated RTL compiled by Verilator into a process that bridges shared-memory rings to AXI4-Stream | `target`: the same RTL with a Vivado project script; not synthesised in v0.2 |

Host simulation proves function, not timing. Nothing generated for `zcu102` has run on hardware;
the pack is marked illustrative and its memory bases are null because no hardware export has been
imported.

## 5. Runtime decomposition

![Runtime blocks](diagrams/04-runtime-blocks.svg)

- **OSAL.** Thread or task, mutex, semaphore, monotonic clock, sleep, affinity, priority mapping.
  Two platforms: POSIX (Linux) and FreeRTOS (POSIX simulator port on the host). Zephyr is a later
  port of the same abstraction.
- **Memory.** Fixed-block pools on caller-provided storage. No runtime function calls the
  allocator. A link-time heap guard counts allocator calls from strict contexts after the freeze
  point.
- **Ports and codecs.** Generated C structs and little-endian codecs per message, with a type hash.
  The connection object gives each uses port `loan`, `commit`, `cancel` and `send`.
- **Component execution.** A context is one thread or task with a bounded event queue. Handlers and
  timers of a component run in the context the model assigns; everything in one context is
  serialised. FPGA components are clocked and have no context.
- **Transports.** In-process (`direct`, `local_queue`) are connection kinds. Cross-process ones
  implement the `wf_transport_v1` interface: `shm_ring`, `unix_socket`, and board-specific ones
  from a board support package.
- **Management.** The application manager drives a static table of components through initialize,
  configure, start, stop and release in start order, with rollback.

There is no PAL block in v0.2: board-specific operations (reserved memory, IPI, DMA, UIO) live
behind the transport interface and are supplied per board.

## 6. SCA product boundary

![SCA mapping](diagrams/06-sca-mapping.svg)

SCA 4.1 is the first standard and is carried by the model, not bolted on. The boundary is drawn as
follows.

- **Inside the SCA-targeting product.** Software components on CPU domains: their descriptors
  (SPD, SCD, PRF), the assembly (SAD), device configuration (DCD), the base application interfaces
  as IDL and as C++ classes, and one adapter per component that implements LifeCycle,
  ControllableInterface, PropertySet, TestableInterface, PortAccessor and ComponentIdentifier on
  top of the generated component.
- **Inside the product, not claimed as independent SCA components.** Components placed in the FPGA
  domain. They are reached through a device component or proxy on a CPU domain.
- **Outside.** The operating environment: a core framework, the chosen transfer mechanism and the
  AEP of the target OS. v0.2 ships an in-house application manager that follows the same lifecycle
  operations so the generated code runs; it is not a core framework.
- **Transports.** WaveForge transports are not SCA transfer mechanisms. A connection in the SAD
  states who is connected to whom; how the bytes travel is a WaveForge binding.

Wording: the output is SCA-targeting. Compliance is decided by an accredited laboratory against
the official requirements on a real operating environment. The official descriptor DTDs and the
application requirements list could not be downloaded in the build environment, so the descriptors
are not validated against them and the traceability matrix leaves the official tag column empty.
See 09.

## 7. Deployment and storage

The tool is a Python package installed locally (`pip install -e .`) with one command, `wf`. The
studio is a static web application served by a standard-library HTTP service bound to the loopback
interface, with a Host-header check and bounded request sizes. There is no remote service, no
account and no database.

Generated output and user code are stored apart:

![Generated structure](diagrams/05-generated-structure.svg)

```
OUT/                               generated, disposable, never edited by hand
  wf-manifest.json                 every file with ownership, origin and SHA-256
  gen/
    CMakeLists.txt                 one executable per software process, plus tests
    common/                        message structs, codecs, model ids
    components/<Component>/        <Component>.h (the API), <Component>_gen.c (plumbing)
    processes/<process>/           assembly.c (static objects and wiring), wf_main.c
    tests/<Component>/             generated component tests and harness
    fpga/                          RTL shell, register maps, C register headers, simulation
    sca/                           descriptors, IDL, C++ interfaces and adapters, traceability
    docs/                          architecture, interface control document, memory ledger
U/                                 user-owned; default <model dir>/user; written once
  <Component>/<Component>_state.h          the user's state struct
  <Component>/<Component>_<impl>.c         hook bodies for one implementation
  <Component>/<Component>_core.sv          the user's FPGA core
```

The user directory sits next to the model, not inside `OUT`, so one copy of the user code serves
every deployment and deleting `OUT` loses nothing.

## 8. Dependency direction and failure handling

Studio and CLI → compiler → IR → backends → writer → build → run. The runtime never imports the
tool; the compiler never calls the agent layer; nothing outside `host/wf/agent` imports it; the
agent layer never reaches a target.

- **Validation failure.** Any error diagnostic stops before the IR. No partial IR is produced.
- **Generation conflict.** A hand-edited generated file, two backends producing the same path, an
  unsafe path or a symlink target stops generation with exit code 4.
- **Start-up.** Components start in the order devices, services, applications. If one fails to
  initialise, those already initialised are released in reverse; if one fails to start, those
  already started are stopped in reverse.
- **Stop.** Reverse order. Contexts drain what is queued within a bounded timeout, then join.
- **Overload.** Every connection is bounded and has a declared overflow policy. Nothing grows.
- **Peer loss or mismatch.** A cross-process link reports unavailable until both ends are attached
  and agree on the format; a type-hash mismatch is counted and the frame dropped. There is no
  unbounded reconnect loop.
- **Result.** Each process prints one `WF_RESULT` JSON line and exits non-zero on failure or on a
  heap violation in a strict context; `wf run` aggregates them.

## 9. Quality trade-offs and rejected alternatives

| Decision | Chosen | Rejected and why |
|---|---|---|
| Source of truth | One JSON model, schema-validated | UML/SysML tooling (heavy, licence cost); model stored in the canvas (two truths); YAML (aliases and duplicate keys) |
| Target binding | At generation time, per deployment | Run-time discovery or dynamic loading on the target: unpredictable and needs a heap |
| Board support | Data packs; the compiler only checks and resolves | Board logic in generator code: each board would be a code change |
| Component model | Definition, implementation, instance, deployment | v0.1's single component bound to a target: no reuse and no remapping |
| Data path | Loan and commit on fixed pools | Copy-only (v0.1): a copy per hop; shared pointers: hidden allocation |
| Execution | Contexts that serialise a component's handlers and timers | One thread per port: locks in user code; a global event loop: no priorities |
| Linux to RTOS data | Shared-memory SPSC ring | RPMsg for data: payload limit of 496 bytes and variable latency; kept for control and events |
| RTOS on the host | FreeRTOS POSIX simulator port | A fake OSAL "RTOS": would not exercise real tasks, queues and static allocation |
| FPGA on the host | Verilator process bridged by shared-memory rings | A C model of the RTL: would not test the generated RTL |
| SCA | Descriptors and interface adapters over an in-house lightweight manager | Binding to a full core framework and ORB in v0.2: not available here, and against the zero-heap goal on the RTOS |
| Memory proof | Static design plus link-time heap guard plus tests | Claiming a heap-free Linux process: not credible, the C library and kernel allocate |
| Agent | Off by default; deterministic tools decide; proposals need approval | An agent that edits the model or code directly; a shell tool |
| Assurance machinery | Manifest, determinism, test suites | v0.1's evidence store, signing and release gate: right for a product release, too heavy for the first working model |

The costs are stated: static bounds reduce flexibility; a port hides the transport but not its
timing; compile-time binding gives predictability and loses hot-swapping; every board pack needs
upkeep and evidence before its qualification can rise.
