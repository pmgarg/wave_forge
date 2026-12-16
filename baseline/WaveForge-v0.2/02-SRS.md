# 02 — Software Requirements Specification (SRS)

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document states what WaveForge shall do, as numbered requirements with a priority, a release gate and an
acceptance criterion. It keeps the `WF-*` identifiers of v0.1 so the two versions can be read side by side: every
v0.1 requirement is still here and is marked unchanged, amended or deferred with the reason, and the requirements
that v0.2 introduces are marked new. All requirements are proposed normative requirements for the gate shown; none is
a statement that the work is complete.

> **Changes from v0.1**
> - All 78 v0.1 requirements are kept: 38 unchanged, 34 amended, 6 deferred, none withdrawn. 43 requirements are new, giving 121.
> - Gates are renumbered. v0.1 milestones A to E map to gates 1 to 5; gate 6 holds extension and hardening. The SCA requirements moved from gate D to gate 1.
> - A new family, `WF-PACK`, covers addable boards.
> - Bare metal (`WF-RUN-04`) is deferred to gate 6; the RTOS adapter (`WF-RUN-05`) is raised to mandatory at gate 2.
> - The sandboxed runner, tamper-evident audit and role separation (`WF-SEC-02`, `-05`, `-06`) moved from gate A to gate 6.
> - New requirements cover the component definition / implementation / instance split, several deployments per model, properties, link classes, the loan-based port API, the heap guard, generated tests, SCA interfaces as code, the pack SDK, typed agent tools and the MCP server.

## 1. Purpose, scope and actors

WaveForge shall turn an explicitly modelled waveform architecture into bounded infrastructure code for Linux, an RTOS
and an FPGA on one heterogeneous SoC, with SCA-targeting descriptors and interface code, build files, tests and
evidence. The user's algorithms (scheduler, routing, application, signal processing), the FPGA datapath, board
bring-up and any conformance assessment remain separate work. The generated run time contains no AI.

Target contexts in v0.2: Linux, an RTOS (FreeRTOS first, Zephyr next) and FPGA programmable logic. Bare metal is
reserved. The first SoC family is Zynq UltraScale+. A host board pack runs all three domains as processes on the
development machine.

Actors: architect, component developer, platform integrator (owns board packs), independent verifier,
administrator / security approver and the continuous-integration service.

Priority: P0 mandatory for the gate shown, P1 mandatory at a later gate, P2 optional capability whose controls are
mandatory when it is enabled.

| Gate | Scope | v0.1 milestone |
|---|---|---|
| 0 | Foundations: schemas, contracts, SCA mapping, board choice | Stage 0 |
| 1 | SCA on Linux: model, compiler, generator, runtime, memory checks, SCA descriptors and interface code, tests, guide | A (and part of D) |
| 2 | Linux to RTOS, board packs and pack SDK, emulation tier, editor | B |
| 3 | FPGA interfaces | C |
| 4 | Assessment readiness: external Core Framework, official trace | D |
| 5 | Optional agent layer | E |
| 6 | Extension: IRSA, bare metal, product hardening | F |

Change status: **unchanged** means the requirement's meaning and mapped gate are as in v0.1 (the text is restated,
not copied); **amended** means its text, priority or gate changed; **deferred** means it is kept but postponed
and lies outside the v0.2 working model; **new** means v0.2 introduced it. Verification references are in
`verification/rtm.csv`.

Requirements by gate: gate 1: 64, gate 2: 29, gate 3: 5, gate 4: 2, gate 5: 15, gate 6: 6.

## 2. Functional and quality requirements

### 2.1 Model and editor

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-MODEL-01` | 1 | P0 | amended: Layout moved to a sidecar file; command-line round trip at gate 1, editor round trip at gate 2. | The system shall create, open and save a versioned project whose JSON model is the single source of truth, validated against the schema, with stable identifiers; the command line and the editor shall round-trip the same model. | Canonical model equal after round trip; malformed input, duplicate keys and unknown fields rejected. |
| `WF-MODEL-02` | 2 | P0 | amended: Moved from gate A to gate 2: the editor is required at the gate 2 exit, built in parallel from gate 1. | The editor shall support dragging component instances onto a canvas, connecting typed ports, undo and redo, and property inspection; every edit shall be a transaction on the model. | Build the three-instance reference graph, undo, redo and save; no dangling endpoint. |
| `WF-MODEL-03` | 1 | P0 | amended: v0.1 required the separation but its schema put target, execution and memory profile on the component; schema v0.2 implements it. | The model shall keep component definitions, implementations, instances, execution contexts, deployments, board resources and transport bindings as separate entities. | Move an instance to another domain by editing only a deployment; component definition and interface hash unchanged. |
| `WF-MODEL-04` | 1 | P0 | amended: Adds floating-point scalars, fixed arrays and properties; enumerations and nested structures are planned before gate 3. | The model shall support typed messages built from fixed-width scalars, bounded byte strings and fixed arrays, push interfaces carrying one message, and declared execution semantics. | Unbounded types and incompatible endpoints rejected by schema or rule. |
| `WF-MODEL-05` | 1 | P0 | unchanged | Every identifier and reference shall resolve uniquely and shall not change when the layout is edited. | Duplicate identifier and missing reference rejected (E-REF rules). |
| `WF-MODEL-06` | 1 | P0 | unchanged | The compiler shall report diagnostics with a stable rule identifier, severity, model path and hint, in a deterministic order. | The same invalid input gives the same sorted diagnostics. |
| `WF-MODEL-07` | 2 | P0 | amended: Split: refusal of an unsupported schema version at gate 1; migration tooling with source backup at gate 2, when the first post-freeze schema change occurs. | The compiler shall refuse a model whose schema version it does not support; schema evolution shall use explicit versioned migrations that keep a backup of the source. | Unknown version refused; migration fixture passes. |
| `WF-MODEL-08` | 1 | P0 | new: Review change 1. | A component definition shall be able to carry one implementation per target kind (linux, rtos, fpga), each with its own language, memory profile, execution contexts, timers and port handlers; a deployment shall select one implementation per instance. | Reference component MacScheduler deployed once with its Linux and once with its RTOS implementation; mismatch of implementation and domain kind rejected (E-DEP-04). |
| `WF-MODEL-09` | 1 | P0 | new: Owner decision: boards are addable and more than one is supported. | One model shall carry several deployments, each naming a board pack, a placement for every instance and transport bindings; re-targeting shall not change components or user code. | The reference model plans for four deployments; user tree hash equal across them. |
| `WF-MODEL-10` | 1 | P0 | new: Review change 3: properties are needed for the SCA mapping. | A component shall declare properties with type, default value and access (read-write or read-only); instance overrides shall be checked for type and range, and read-only properties shall not be overridden. | Out-of-range override and read-only override rejected (E-PROP-01, E-PROP-02). |
| `WF-MODEL-11` | 1 | P0 | new: Review change 4. | Every connection shall declare a link class (control, data or event), a queue depth, an overflow policy and, optionally, a deadline. | Schema rejects a connection without class or with an unknown policy. |
| `WF-MODEL-12` | 1 | P0 | new: Owner decision: focus on Linux, RTOS and FPGA; bare metal reserved. | The target kinds linux, rtos and fpga shall be accepted; any other target kind, including bare metal, shall be rejected until a later schema version enables it. | A model with an unknown target kind fails schema validation. |
| `WF-MODEL-13` | 2 | P0 | new: Follows from board packs as the authority on capability. | The editor shall offer for each instance only implementations whose target kind matches the chosen domain, and for each connection only transports the board pack offers for that pair of domains, showing each transport's qualification; legality shall be computed by the compiler, not re-implemented in the browser. | Illegal transport options are disabled with the reason; illustrative board shows a banner. |

### 2.2 Generation

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-GEN-01` | 1 | P0 | unchanged | The compiler shall lower a validated model and board pack into a canonical resolved plan (IR) with no implicit binding. | IR digest reproducible; an unresolved plan blocks generation. |
| `WF-GEN-02` | 1 | P0 | amended: C++ adapters are now the generated SCA adapters (WF-SCA-07); the native API is C11. | The generator shall emit, for supported bindings, message types and codecs, a typed C component API, lifecycle plumbing, user hook templates, per-process static wiring, build files and tests. | The reference project builds and runs on the host. |
| `WF-GEN-03` | 1 | P0 | unchanged | Regeneration shall not write to an existing user-owned file and shall not silently overwrite a generated file that was edited by hand. | User tree hash unchanged after regeneration; edited generated file raises a conflict. |
| `WF-GEN-04` | 2 | P0 | deferred: Deferred from gate A to gate 2. Until then a wire-layout change alters the message type hash and is detected at run time. | The generator shall classify interface changes and require approval for breaking ones. | Changing a field or capacity is reported as a wire or API break. |
| `WF-GEN-05` | 1 | P0 | amended: The manifest records per-file hash, ownership, backend and origin with model, pack and IR digests; template and toolchain hashes follow at gate 6. | Every generation shall write a manifest listing each file with its hash, ownership, originating backend and model element, together with the model, board-pack and IR digests. | Manifest verification and two-run reproducibility test. |
| `WF-GEN-06` | 1 | P0 | amended: Path escape, symlink and collision rejection and per-file atomic replacement are in v0.2; whole-tree staging is deferred to gate 6. | The writer shall reject absolute paths, parent-directory traversal, writes through symbolic links and output collisions, and shall replace each file atomically. | Malicious path fixtures leave the project unchanged. |
| `WF-GEN-07` | 2 | P0 | amended: Capability now comes from the board pack (WF-PACK-02) instead of a per-plugin manifest. | Platform backends shall generate only artefacts that the deployment's board pack supports for the chosen domain, operating system and toolchain. | Unsupported domain, transport or payload rejected (E-DEP, E-LINK rules). |
| `WF-GEN-08` | 1 | P0 | amended: Commands are validate, plan, generate, build, run, test, deployments and packs; inspect and diff are deferred to gate 2. | The command line shall validate, plan, generate, build, run and test without the editor, the agent layer or network access. | Full flow with the agent layer absent and the network denied. |
| `WF-GEN-09` | 3 | P0 | amended: Scope stated precisely: register block, stream ports, wrapper, user core template, metadata, simulation harness, vendor script. Synthesis remains a gate 3 hardware-flow activity. | The FPGA backend shall emit an AXI4-Lite register block from the component properties, an AXI4-Stream port per component port, a wrapper around a user-written core, register-map metadata, a C register header, a simulation harness and a vendor project script. | Lint clean; register and stream testbenches pass in simulation; synthesis with the approved vendor flow at gate 3. |
| `WF-GEN-10` | 1 | P0 | unchanged | Architecture and interface documents shall be generated from the same resolved plan as the code. | Identifiers, wire sizes and hashes in the documents equal the IR. |
| `WF-GEN-11` | 1 | P0 | new: Owner decision: the demonstration minimum on Linux includes tests. | For every software component the generator shall emit a test that checks lifecycle order, property configure and query, read-only and wrong-size rejection, every provides port with the smallest and largest message, and codec round trips, together with a harness and a user-owned test template for logic tests. | Generated tests build and run under CTest for the reference waveform. |
| `WF-GEN-12` | 1 | P0 | new: Makes zero dynamic memory checkable: every object is visible in one generated file. | For each software process the generator shall define every runtime object statically in one assembly file and emit an entry point that runs the lifecycle, accepts the documented arguments and prints one machine-readable result line. | One executable per process; result line parsed by wf run. |
| `WF-GEN-13` | 1 | P0 | new: Found during implementation: user files under the disposable output tree invite loss. | User-owned files shall live in a user directory separate from the generated output tree, created once from templates. | Deleting the output tree and regenerating leaves user files untouched. |
| `WF-GEN-14` | 1 | P1 | new: Demonstration and review aid. | The generated tree shall contain a description of its directories, of which files the user owns, and of the build, run and test commands for the deployment. | Description present and consistent with the manifest. |

### 2.3 Runtime

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-RUN-01` | 1 | P0 | amended: The lifecycle is SCA-shaped: initialize, configure, query, start, stop, release, run test. | The runtime shall drive every component through an explicit lifecycle (initialize, configure, start, stop, release) with defined failure and reverse-order rollback, and shall reject invalid transitions. | State-machine tests including rollback on initialize and start failure. |
| `WF-RUN-02` | 1 | P0 | unchanged | The runtime shall provide statically allocated queues, timers, event dispatch, bounded diagnostics and platform-specific synchronisation. | Overflow, timer and shutdown tests. |
| `WF-RUN-03` | 1 | P0 | amended: A component implementation may now declare several contexts (threads or tasks) and assign each port handler and timer to one. | Each implementation shall declare its execution contexts with priority, stack size and affinity, and the context of every timer and port handler; timers shall have a declared overrun policy (skip or coalesce) and a missed-period counter. | Unknown context rejected (E-EXEC rules); skip and coalesce behaviour tested under a slow handler. |
| `WF-RUN-04` | 6 | P1 | deferred: Owner decision: bare metal is reserved; it may return as a no-OS profile of the RTOS adapter. | A bare-metal target shall support an event-loop and interrupt/deferred-work model without POSIX threads. | Cross-build and run on a selected target. |
| `WF-RUN-05` | 2 | P0 | amended: Raised from P1 to P0 and made mandatory at gate 2. FreeRTOS is the first port because its POSIX simulator runs as a host process; Zephyr follows. | The RTOS adapter shall provide tasks with declared stack and priority, static queues, timers and synchronisation, with dynamic allocation disabled in the RTOS configuration. | Runtime contract tests pass on the FreeRTOS simulator; repeated per claimed target. |
| `WF-RUN-06` | 1 | P0 | unchanged | The runtime shall expose bounded counters for connections, contexts and pools and shall not block on diagnostic output on a strict path. | Counters appear in the process result; log overload does not block. |
| `WF-RUN-07` | 1 | P0 | unchanged | The runtime shall check message bounds, lifecycle state and the port contract before calling a user handler. | Malformed and out-of-state inputs never reach a handler. |
| `WF-RUN-08` | 2 | P0 | amended: Mechanism named: an epoch in the shared-memory ring header and defined unavailable and version statuses. | A cross-process endpoint shall detect a missing, restarted or stale peer, report a defined unavailable state and reconnect only through the declared lifecycle. | Peer-not-ready, stale-epoch and version-mismatch tests. |
| `WF-RUN-09` | 1 | P0 | amended: The hook API is now loan-based (WF-RUN-10), so the signatures need not change when zero-copy transports arrive. | User hooks shall use only generated typed port calls with explicit status results, and shall compile unchanged for every deployment. | Same user files built for host_linux and host_split; user hash unchanged. |
| `WF-RUN-10` | 1 | P0 | new: Review change 2. | Every uses port shall offer loan, commit, cancel and send; inside one process a committed message shall reach the handler without a copy. | Loan bound equals queue depth; direct and queued kinds tested. |
| `WF-RUN-11` | 1 | P0 | new: Review change 4. | A connection shall apply its declared overflow policy (return full, drop new, drop oldest, keep latest) identically on every transport, and shall count sent, delivered, full, dropped and late messages against an optional deadline. | Each policy tested; deadline misses counted. |
| `WF-RUN-12` | 2 | P0 | new: Owner decision: Linux and RTOS focus; keeps one runtime to test. | The runtime core shall be identical on Linux and the RTOS behind a small operating-system abstraction (task, mutex, semaphore, clock, sleep). | Core compiles for the host, for AArch64 Linux and for the Cortex-R5 toolchain; the same tests pass on the POSIX and FreeRTOS-simulator platforms. |
| `WF-RUN-13` | 1 | P0 | new: SCA-first: the assembled system is an application with a controlled start order. | An application manager shall initialise and start components in the order devices, services, applications, stop and release them in reverse, and support configure and query by instance and property identifier. | Order and rollback tests; read-only configure rejected. |

### 2.4 Memory

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-MEM-01` | 1 | P0 | amended: The profile is declared per implementation instead of per component. | Each implementation shall declare one memory profile, and every resource it uses shall have a bound in the model. | Missing bound or unknown profile rejected. |
| `WF-MEM-02` | 1 | P0 | unchanged | The NO_HEAP profile shall prohibit any fall-back to the system heap in scoped code and allow only static-backed pools. | Heap guard counts zero calls; pool exhaustion returns the declared status. |
| `WF-MEM-03` | 1 | P0 | unchanged | The INIT_ONLY profile shall allow bounded allocation during initialisation and prohibit allocator calls after the freeze point in strict contexts. | Zero post-freeze calls under an adversarial workload; an injected call is counted. |
| `WF-MEM-04` | 1 | P0 | unchanged | The STATIC_ONLY profile shall use only pre-instantiated fixed-size storage and prohibit allocator calls at any time. | Forbidden-call fixture and run-time instrumentation. |
| `WF-MEM-05` | 1 | P0 | unchanged | Pools shall have explicit alignment, capacity and failure behaviour, bounded synchronisation and no heap fall-back, and shall detect double release and foreign pointers. | Exhaustion, double-release, foreign-pointer and multi-thread tests. |
| `WF-MEM-06` | 2 | P0 | deferred: Deferred from gate A to gate 2: the v0.2 component API is C11. The C++ component API with PMR and a null upstream is the next runtime increment. | C++ user code shall use polymorphic memory resources only with an explicit resource, bounded backing storage and a null upstream; the process default resource shall be the null resource. | Null-upstream exhaustion and nested-allocator tests. |
| `WF-MEM-07` | 2 | P0 | amended: A memory ledger from model bounds is produced at gate 1 (WF-MEM-11); linker, shared-region and DMA checks need imported board facts and stay at gate 2. | The memory planner shall check linker sections, shared regions, stack budgets and DMA alignment against board facts imported from the vendor hardware export. | Overlap and overflow fixtures; map-file audit on a board. |
| `WF-MEM-08` | 2 | P0 | unchanged | Allocation evidence shall cover linked libraries, start-up versus running phase and the limits of the tools; an unresolved call shall block a strict release or narrow the scope. | Allocation injected into a library and into a user handler is detected. |
| `WF-MEM-09` | 1 | P0 | unchanged | The runtime shall report bounded high-water and exhaustion metrics and reject unsafe reuse. | Stress and release tests. |
| `WF-MEM-10` | 1 | P0 | new: Makes the memory claim executable evidence. | A strict build shall wrap the allocator entry points at link time, count every call made from a strict context after the freeze point, and fail the run when the count is not zero. | Strict run of the reference waveform reports zero violations; an injected allocation fails the run. |
| `WF-MEM-11` | 1 | P0 | new: Review: every bound is in the model, so the total can be computed before building. | The compiler shall compute from the model a memory ledger per instance and per process (queues, pools, stacks, frame buffers). | Ledger totals in the generated document equal the IR. |

### 2.5 Links and transports

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-IPC-01` | 1 | P0 | amended: The contract is the runtime's transport interface (ABI 1); capability and qualification data moved to the board pack. | Each transport shall implement a versioned interface with configuration validation and non-blocking endpoint operations. | Transport contract tests for shm_ring and unix_socket. |
| `WF-IPC-02` | 1 | P0 | amended: Vocabulary extended with link class, drop oldest, keep latest and deadline. | Transport selection shall preserve the connection's ordering, payload bound, overflow behaviour and deadline semantics; an incompatible binding shall be rejected. | Incompatible re-binding rejected (E-LINK rules). |
| `WF-IPC-03` | 1 | P0 | unchanged | Codecs shall use explicit widths, bounded lengths and little-endian byte order with a type hash; no raw object or pointer shall cross a link. | Golden vectors computed independently; malformed inputs rejected. |
| `WF-IPC-04` | 1 | P0 | unchanged | The host shall support direct and queued in-process transports and at least one transport between processes. | Real producer and consumer in two processes. |
| `WF-IPC-05` | 2 | P0 | unchanged | Inter-processor transports shall enforce buffer ownership, a validated shared-memory reservation, cache coherency and a notification contract through approved platform hooks. | Board test under cache, notification and reset load. |
| `WF-IPC-06` | 2 | P0 | unchanged | Cross-process and cross-processor endpoints shall reject invalid peers, incompatible versions and stale handles. | Negative handshake and malformed-metadata tests. |
| `WF-IPC-07` | 3 | P0 | unchanged | FPGA interfaces shall model register semantics, stream flow control, reset and clock domains, data width and DMA ownership. | Simulation, clock-domain review and hardware-in-the-loop evidence. |
| `WF-IPC-08` | 1 | P0 | unchanged | Every bounded send shall define its behaviour when the queue is full or the peer unavailable, with no hidden retry, block or allocation. | Flood test returns the declared status. |
| `WF-IPC-09` | 2 | P0 | amended: Sharpened: a memory base stays null in a pack until imported from a vendor export (WF-PACK-04). | Hardware resources shall be reached only through authorised drivers; generated code and board packs shall not invent addresses or expose arbitrary physical memory. | Pack with an unimported base cannot claim more than illustrative; negative permission tests on a board. |
| `WF-IPC-10` | 1 | P0 | new: Makes version mismatch, loss and lateness observable instead of silent. | A message that crosses a process or domain boundary shall travel in a frame whose header carries the message type hash, a sequence number, the payload length and the send time; mismatches, gaps and late frames shall be counted and never delivered as valid data. | Wrong type hash, truncated payload and sequence-gap tests. |
| `WF-IPC-11` | 1 | P0 | new: Review change 4. | The validator shall reject a transport that does not carry the connection's link class or whose payload limit is below the message's maximum wire size, and shall warn when a data link is bound to RPMsg. | E-LINK-01, E-LINK-03 and W-LINK-01 fixtures. |
| `WF-IPC-12` | 2 | P0 | new: Review change 4: the default data path between Linux and the RTOS. | The data path between Linux and the RTOS shall be a single-producer single-consumer ring of fixed slots in shared memory, whose header carries a magic number, an ABI version and an epoch; send and receive shall not block. | Two-process exchange with content check; full ring, stale epoch and ABI mismatch tests. |
| `WF-IPC-13` | 3 | P0 | new: Review: generate both sides from one schema so they agree by construction. | A message on an AXI4-Stream link shall be one packet whose bytes are the same wire encoding the software codec produces. | Stream testbench and the three-process host run exchange intact messages. |

### 2.6 SCA

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-SCA-01` | 1 | P0 | amended: Moved from gate D to gate 1. Standard, version and profile are in the model now; units of functionality, AEP, PSM and the operating-environment contract are selected at gate 4. | The model shall name the standard, its version and profile; the SCA backend shall emit nothing for a model that does not select SCA, and no claim shall be exported without the selections required at gate 4. | Model with standard native produces no SCA output. |
| `WF-SCA-02` | 1 | P0 | amended: Moved from gate D to gate 1. Validation against the official DTDs is BLOCKED until the DTDs are obtained. | The SCA backend shall emit software package, software component, properties, software assembly and device configuration descriptors and IDL for the base interfaces and the model's port interfaces. | Files well-formed and cross-consistent with the IR at gate 1; validated offline against the official DTDs when available. |
| `WF-SCA-03` | 1 | P0 | amended: Split: semantics realised by the in-house runtime at gate 1; registration and exception semantics with an external Core Framework at gate 4. | Generated adapters shall realise the applicable lifecycle, property and port-connection operations; native behaviour shall not override normative behaviour where the two differ. | Adapter test drives a component through the base interfaces; official applicability tests at gate 4. |
| `WF-SCA-04` | 3 | P0 | amended: Moved from gate D to gates 2 and 3, where RTOS and FPGA parts appear. | RTOS and FPGA parts reached through a device proxy shall be identified in the product boundary; a WaveForge transport shall not be presented as a standardised SCA transfer mechanism. | Mapping document and device configuration descriptor name every proxy; wording check. |
| `WF-SCA-05` | 4 | P0 | unchanged | Every applicable official SCA requirement shall have a trace, owner, test and evidence or an explicit unresolved status; no claim shall be made with unresolved applicable requirements. | Completeness comparison with the authoritative list. |
| `WF-SCA-06` | 4 | P0 | unchanged | Claims for the operating environment and Core Framework, for components and for the tool shall be separate, and external evidence shall be bound to a version and target. | Independent claim review; external Core Framework integration test. |
| `WF-SCA-07` | 1 | P0 | new: Owner decision: the demonstration minimum includes the SCA interfaces as code. | The SCA backend shall emit the base application interfaces (component identifier, life cycle, controllable, property set, testable, port accessor) as heap-free, exception-free C++ abstract classes and, for every software component, an adapter class that implements them over the generated component. | Generated C++ compiles without exceptions and RTTI; adapter test passes. |
| `WF-SCA-08` | 1 | P0 | new: Amends ADR-02: procurement of an external Core Framework no longer blocks gate 1. | Generated code shall depend on a narrow adapter interface; an in-house runtime shall implement it for development and test and shall carry no conformance claim. | Reference application installs, configures, starts, stops and releases on Linux. |
| `WF-SCA-09` | 6 | P1 | new: Owner decision: SCA 4.1 first, IRSA second. | Profiles, requirement tags and descriptor rules shall be loaded from a versioned catalogue, so that IRSA can be added as a second catalogue over the same model. | IRSA catalogue added without a change to the core model. |
| `WF-SCA-10` | 1 | P0 | new: The claim discipline of v0.1 made checkable. | Generated output and project documents shall describe the product as SCA-targeting and shall not state compliance, conformance or certification. | Wording checks in the SCA tests and in the package check. |

### 2.7 Build, simulation and deployment

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-BUILD-01` | 1 | P0 | amended: Argument lists without a shell and isolated output directories at gate 1; pinned toolchains and dependency hashes at gate 6. | The build manager shall run tools with explicit argument lists and isolated output directories, and shall pin toolchains and dependency hashes for a release build. | Clean build; wrong-toolchain and injection fixtures. |
| `WF-BUILD-02` | 2 | P0 | amended: Extended by the WF-PACK requirements. | A board pack shall declare the vendor export it came from, its operating systems and toolchains and its device and memory ownership; a missing fact shall block a hardware build. | Unknown resource and version mismatch rejected. |
| `WF-BUILD-03` | 1 | P0 | unchanged | Build outputs shall include logs, artefacts and the manifest; reproducibility shall be measured, not assumed. | Two clean builds compared; differences explained. |
| `WF-BUILD-04` | 1 | P0 | amended: The host board pack runs Linux natively, the RTOS on the FreeRTOS simulator and the FPGA in Verilator; gate 1 needs only the Linux domain. | A host board pack shall execute the actual generated components of every domain as host processes; simulation shall not be used as evidence of hardware timing. | Reference waveform passes for host_linux at gate 1, host_split at gate 2 and host_full at gate 3. |
| `WF-BUILD-05` | 3 | P0 | unchanged | Deployment to hardware shall be explicit, approved and bound to a target; the default shall write nothing to hardware. | Wrong-target and unapproved deployment denied. |
| `WF-BUILD-06` | 2 | P0 | new: Review change 6. | Verification shall distinguish host simulation, full-system emulation and hardware; evidence from a lower tier shall never be recorded as evidence for a higher one. | A hardware row without hardware evidence stays BLOCKED. |
| `WF-BUILD-07` | 2 | P0 | new: Gives early evidence for a board before hardware or emulation is available. | For a board whose domains execute on a target, the build shall cross-compile Linux processes and compile-check RTOS sources with the pack's toolchains and report that nothing was run. | zcu102 deployment cross-compiles; the report says compile check only. |

### 2.8 Board packs (new family)

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-PACK-01` | 2 | P0 | new: Owner decision: boards are addable. | Adding a board shall require only a new board pack and shall change no compiler, generator or runtime-core code. | A second board of the first family is added with the SDK commands alone and the reference deployment re-targets by changing the board identifier. |
| `WF-PACK-02` | 1 | P0 | new: Review change 7. | A board pack shall declare its domains (kind, operating system, architecture, execution, toolchain), the transports of every link with the classes each carries, payload limit and qualification, its memory regions, its FPGA facts and its provenance, and shall validate against the pack schema. | All delivered packs validate; semantic pack rules have positive and negative fixtures. |
| `WF-PACK-03` | 1 | P0 | new: v0.1 levels kept and enforced. | A pack and each of its transports shall carry a qualification (illustrative, experimental or qualified) no higher than its evidence; the compiler shall flag every use of an illustrative pack or transport. | I-QUAL diagnostics for the zcu102 deployment; over-claim detected by the pack test. |
| `WF-PACK-04` | 1 | P0 | new: v0.1 principle made a pack rule. | A memory region's base address shall be null until imported from a vendor hardware export, and a pack with a null base on a cross-domain shared region shall not exceed illustrative, host simulation excepted. | zcu102 has no base addresses; rule fixtures. |
| `WF-PACK-05` | 2 | P0 | new: Revised architecture: make adding a board routine. | The tool shall provide commands to list, show, validate, scaffold, import hardware facts into and test a board pack. | Each command exercised on fixtures. |
| `WF-PACK-06` | 2 | P0 | new: Revised architecture. | The pack acceptance suite shall validate, plan, generate, build and, where the board can run on the host, run the reference application for every deployment of the board, and shall compare the qualification the evidence supports with the one the pack declares. | host_sim reaches experimental on simulation evidence; a pack that over-claims fails. |
| `WF-PACK-07` | 2 | P1 | new: Revised architecture. v0.2 holds board, OS and toolchain facts in one board file plus SoC family templates; the full split follows. | Board support shall be split into SoC family, board, operating system and toolchain packs, each versioned. | Pack of each type loads and locks per project. |
| `WF-PACK-08` | 2 | P0 | new: Owner decision: Zynq UltraScale+ first. | The first SoC family shall be Zynq UltraScale+ with Linux on the Cortex-A53 cores, the RTOS on the Cortex-R5 cores and FPGA parts in the programmable logic; two boards of the family shall be supported before a second vendor. | zcu102 and a second board plan and cross-compile; qualification stays illustrative until emulation or hardware evidence exists. |
| `WF-PACK-09` | 2 | P0 | new: Review change 7. | Board facts shall be imported from the vendor hardware export or device tree, with the source file and its digest recorded in the pack's provenance; an import shall never raise the qualification. | Importers pass on synthetic fixtures; a run against a real vendor export is required before experimental. |

### 2.9 Security

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-SEC-01` | 1 | P0 | unchanged | The compiler shall treat models, templates, descriptors, packs and source files as untrusted and enforce schema, path and size limits. | Traversal, XML external entity, duplicate-key and oversize inputs rejected. |
| `WF-SEC-02` | 6 | P0 | deferred: Moved to gate 6 (review change 5). Explicit argument lists without a shell apply from gate 1 under WF-BUILD-01. | The tool runner shall enforce an allow-list of executables and arguments, least privilege, resource limits, restricted mounts and network denial, and fail closed when isolation is unavailable. | Escape and egress negative tests. |
| `WF-SEC-03` | 6 | P0 | amended: Digests of the model and pack are bound into every generation at gate 1; signatures and release-build admission move to gate 6. | Dependencies and packs shall be pinned by digest and verified; an unsigned or unapproved pack shall not enter a release build. | Digest tamper test; signature tests at gate 6. |
| `WF-SEC-04` | 1 | P0 | unchanged | Secrets shall not enter logs or model context; offline mode shall permit no network egress. | Canary secret and network capture tests. |
| `WF-SEC-05` | 6 | P0 | deferred: Moved to gate 6 (review change 5). The agent layer keeps its own append-only audit log from gate 5 (WF-AI-10). | Audit events shall bind actor, input digest, policy verdict, result and evidence, and be tamper-evident and access-controlled. | Tamper and replay detection. |
| `WF-SEC-06` | 6 | P0 | deferred: Moved to gate 6 (review change 5). The rule that an agent cannot apply its own proposal holds from gate 5 (WF-AI-05). | No component, plug-in or agent shall approve its own release; an independent reviewer shall control acceptance evidence. | Role-separation test. |
| `WF-SEC-07` | 2 | P0 | unchanged | Host and target management and data interfaces shall follow declared trust boundaries, authenticate where required and deny unauthorised control. | Unauthorised endpoint and configuration tests. |
| `WF-SEC-08` | 2 | P0 | new: The editor introduces a local HTTP service. | The editor's service shall bind to the loopback interface by default, reject requests with a foreign Host header, cap request sizes, run tools without a shell and serve only files inside the project's output and user directories. | Host-header, traversal and oversize negative tests. |

### 2.10 Optional agent layer

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-AI-01` | 5 | P2 | unchanged | The agent layer shall be off by default and fully optional; when off there shall be no provider call, no model loading and no tool discovery. | Network capture; outputs identical with the layer absent. |
| `WF-AI-02` | 5 | P2 | unchanged | Deterministic compiler and analyser results shall be primary; a model may explain, rank and propose scoped edits but shall not produce trusted infrastructure outside the compiler. | Generation golden files independent of any provider. |
| `WF-AI-03` | 5 | P2 | amended: The catalogue is extended (WF-AI-11, WF-AI-12) and an MCP server is specified (WF-AI-13); every tool result is typed. | The agent shall act only through typed tools whose names, schemas and descriptions are pinned by digest; a changed definition shall stop the tool kernel. | Manifest tamper detection; malformed input rejected by every tool. |
| `WF-AI-04` | 5 | P2 | unchanged | Tool access shall be read-only by default, scoped to one project and subject to approval for any mutation or export; there shall be no shell, general file or network tool. | Unauthorised write blocked; traversal and symlink escape rejected. |
| `WF-AI-05` | 5 | P2 | amended: Proposals are assembled from typed edit operations instead of one free-form patch. | A proposed change shall be a structured proposal against an exact model digest; applying it shall need human approval and deterministic re-validation, and a stale proposal shall be refused. | Stale proposal, protected path and failing candidate rejected. |
| `WF-AI-06` | 5 | P2 | amended: The per-tool result limit is now sized to fit the token budget, with paging. | The agent shall run under budgets for steps, tokens, wall time and result size, with deterministic cancellation and no automatic escalation. | Each budget forced to exhaustion; safe termination. |
| `WF-AI-07` | 5 | P2 | unchanged | Retrieved content and tool output shall be treated as data, not instructions; the tool kernel shall prevent policy override, secret exfiltration and arbitrary command execution. | Injection scenario with a mock provider is refused. |
| `WF-AI-08` | 5 | P2 | unchanged | Verification shall use compiled and executed artefacts and fixed requirements; an AI review is advisory only. | Fabricated pass and weakened test rejected. |
| `WF-AI-09` | 5 | P2 | unchanged | A local model and approved cloud providers shall be interchangeable behind one adapter; nothing shall be sent outside without explicit configuration. | Mock provider contract; no network attempt when no provider is configured. |
| `WF-AI-10` | 5 | P2 | unchanged | Every tool call shall be recorded with time, tool, argument and result digests, effect and caller, with sensitive content minimised. | Audit entries written for every call. |
| `WF-AI-11` | 5 | P2 | new: Review change 8: known components exposed as tools. | The tool kernel shall offer search and retrieval over the catalogue of component definitions, board packs and transports; components shall be selected by identifier and never invented. | Catalogue search returns the reference components. |
| `WF-AI-12` | 5 | P2 | new: Review change 8. | Model edits shall be typed operations (add or remove instance, connect, disconnect, set property, set delivery policy, place instance, bind transport, add deployment) that return a proposal with the diagnostics before and after and never write the model. | Each operation yields the expected model change and diagnostics delta. |
| `WF-AI-13` | 5 | P2 | new: Owner requirement: known components as MCP tools. | The tool kernel shall be served to MCP clients over standard input and output with no network listener; apply and job tools shall be exposed only when the server is started with an explicit option. | Round trip with an MCP client; apply tool absent by default. |
| `WF-AI-14` | 5 | P2 | new: Owner requirement: analyse and correct doubtful things; done first without a model. | Architecture rules on the model and plan and code rules on user-owned files shall run without any language model and report findings with stable rule identifiers. | Every rule has a positive and a negative fixture. |
| `WF-AI-15` | 5 | P2 | new: Review change 8. | The assistant shall be able to draft a model from prose using catalogue components, validate it with the compiler, repair it for a bounded number of rounds and write the result only to a new file with its remaining diagnostics. | Draft with a mock provider validates. |

### 2.11 Quality

| ID | Gate | Priority | Change | Requirement | Acceptance criterion |
|---|---|---|---|---|---|
| `WF-QUAL-01` | 1 | P0 | unchanged | Every mandatory requirement shall map to acceptance evidence; a skipped test is not a pass. | The trace matrix gate fails on a missing or skipped mandatory case. |
| `WF-QUAL-02` | 2 | P0 | amended: Moved from gate A to gate 2: host simulation proves function, and timing figures are meaningful only from emulation or hardware. | The reference runtime shall have declared latency, throughput, memory and error budgets and report p50, p95, p99 and maximum with the workload configuration. | Benchmark report against the approved target plan. |
| `WF-QUAL-03` | 1 | P0 | unchanged | The compiler shall keep deterministic ordering and give useful diagnostics within resource limits on the supported graph sizes. | 100- and 1,000-component fixtures. |
| `WF-QUAL-04` | 1 | P0 | unchanged | Generated code shall compile under the warnings policy and pass unit, integration and static checks before release. | Warnings as errors on generated C; continuous-integration evidence. |
| `WF-QUAL-05` | 2 | P0 | unchanged | Strict target profiles shall document timing and allocation evidence with its limits and measurement conditions. | Hardware report; unproven timing never labelled guaranteed. |
| `WF-QUAL-06` | 2 | P0 | amended: Moved from gate A to gate 2, when the component library and pack SDK exist. | Component libraries and packs shall carry versions; a breaking release shall need a new major version and a mismatch shall be rejected. | Compatibility matrix and rejected mismatch. |
| `WF-QUAL-07` | 1 | P0 | new: One executable definition of working, reused for every deployment. | The reference waveform (application, MAC scheduler, PHY loop-back) shall pass for a deployment when every PDU returns intact and in order, no connection drops a message and no heap violation is counted. | host_linux at gate 1; host_split at gate 2; host_full at gate 3. |
| `WF-QUAL-08` | 1 | P0 | new: Owner decision: the demonstration minimum includes a how-to-use guide. | The product shall include a user guide whose commands have been run against the reference waveform and a script that runs the showcase from validation to test. | Every command in the guide executes; the script exits zero. |

## 3. Operating constraints and service-level targets

Proposed, to be approved at gate 1. The numbers are engineering targets, not measured results.

- **Model size.** The editor handles 100 instances and 300 connections interactively. Command-line validation of
  1,000 instances and 3,000 connections takes at most 5 s (p95 of 20 runs on a documented reference host, vendor
  builds excluded).
- **Reference waveform.** Three components, two message types of at most 264 and 266 wire bytes, queue depths from
  the model, 2,000 PDUs per run by default. A run passes only with every PDU returned intact and in order, no
  unexpected drop and zero heap violations in strict contexts.
- **Timing.** No latency figure is claimed for any target. Deadlines, rates and budgets come from the model and the
  board pack; host simulation proves function only. A real-time claim needs measured evidence on the named target.
- **Fault injection** exercises pool exhaustion, a full queue under each overflow policy, a restarted or stale peer,
  a message type mismatch, a malformed payload and a timeout.

## 4. Non-goals

- No synthesis of user algorithms, modem implementations or RF performance.
- No timing-closed FPGA datapath: the tool generates the interface shell, and timing closure and clock-domain
  sign-off stay with the FPGA engineer.
- No statement of SCA compliance or certification. The output is SCA-targeting until an accredited laboratory
  assesses a declared scope.
- No whole-process heap claim on Linux: the claim covers generated code, the runtime and checked user contexts.
- No universal hardware support: a board is supported at the qualification level its pack has earned.
- No agent access to hardware or to a shell.

## 5. Acceptance governance

The requirements baseline is fixed for a release candidate. A waiver records the requirement, scope, rationale,
risk, owner, expiry and an independent approver. User-code preservation, truthful claims and the security controls
of an enabled optional feature cannot be waived. A P2 feature may be left out with a documented scope; if it is
enabled, all its controls are mandatory. A release needs artefact digests, the platform and toolchain tuple, the
trace status and an independent review.

At the time of writing none of these requirements has acceptance evidence recorded in this package: every row of
`verification/rtm.csv` is `NOT_RUN`. The delivery status is in `docs/status.md` at the repository root.
