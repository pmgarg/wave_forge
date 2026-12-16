# WaveForge v0.2 design

WaveForge turns a drawn architecture of a radio waveform into buildable code for a heterogeneous
SoC. You place components on a canvas, connect their ports, say which part runs on Linux, which on
the RTOS and which in the FPGA, and the tool generates the interfaces, the threads and timers, the
transports between the parts, the SCA descriptors and the documentation. You write the logic that
makes the waveform yours: the scheduler, the routing, the application.

This document describes the design of the v0.2 working model. Section 15 states what has been run
and what has not.

Decisions already taken and built into this design:

- SCA 4.1 comes first; IRSA follows as a second profile on the same model.
- Boards are added as data (board packs), without changing the compiler or the runtime.
- The focus is Linux, RTOS and FPGA. Bare metal is deferred: the v0.2 schema has no bare-metal
  target kind.
- The first SoC family is Zynq UltraScale+ (Cortex-A53 for Linux, Cortex-R5 for the RTOS,
  programmable logic for FPGA parts).

## 1. What the user does

1. Open the studio: `wf studio my_waveform/model.json`.
2. Drag components from the palette (your own or the library), connect uses ports to provides
   ports, set properties.
3. In the deployment tab choose a board, place each instance on a domain (Linux, RTOS, FPGA) and
   choose a transport for each connection. Only transports the board offers for that pair of
   domains can be chosen.
4. Press Generate. Then write the hook bodies in `user/<Component>/`.
5. Build and run on the host: all three domains run as host processes (Linux natively, the RTOS
   part on the FreeRTOS simulator, the FPGA part in Verilator).
6. Re-target by adding a deployment for a real board. User code does not change.

Everything the studio does is also a command, so the same flow runs in CI:

```
wf validate MODEL                      wf build OUT [--strict]
wf plan MODEL --deployment D           wf run OUT [--json]
wf generate MODEL --deployment D       wf test OUT
wf pack list | show | validate | new | import | test
wf agent check MODEL                   wf mcp MODEL
```

## 2. Architecture

```mermaid
flowchart LR
  subgraph Authoring
    studio[Studio canvas]
    cli[wf command line]
    agent[Agent layer, optional]
  end
  model[(model.json\nsingle source of truth)]
  packs[(Board packs)]
  subgraph Compiler
    schema[Schema check] --> resolve[Semantic rules\nand resolution] --> ir[(Resolved IR)]
  end
  subgraph Backends
    native[Native C]
    fpga[FPGA shell]
    sca[SCA descriptors]
    docs[Documents]
  end
  subgraph Output
    gen[gen/ generated\ndisposable]
    user[user/ yours\nnever overwritten]
  end
  runtime[Runtime library\nstatic memory]
  studio --> model
  cli --> model
  agent -. proposals .-> model
  model --> schema
  packs --> resolve
  ir --> native & fpga & sca & docs
  native & fpga & sca & docs --> gen
  native & fpga -. templates, once .-> user
  gen --> exe[Executables and RTL]
  user --> exe
  runtime --> exe
```

Four rules shape the whole design.

**One model.** The JSON model is the only source of truth. The canvas is a view of it; node
positions live in a sidecar file. The model has no generated content in it, so it diffs and reviews
like source code.

**Architecture and deployment are separate.** Components, ports and connections say what the
waveform is. A deployment says where each instance runs and how each connection travels. One model
carries several deployments, so the same waveform runs in one Linux process for a quick test, split
across Linux and RTOS, or on a board.

**Deterministic generation.** A backend is a pure function from the resolved IR to a list of files.
The same model and pack always produce the same bytes under `gen/`. No timestamps or host paths are
written there; the manifest beside it records where the user directory is.

**Generated and user code never share a file.** Generated code lives in `OUT/gen` and is replaced
on every run. Your code lives in the user directory, is created once from a template and is never
overwritten. A manifest records the hash of every generated file, so a hand edit to generated code
is detected and refused rather than silently lost.

## 3. The model

| Element | Meaning |
|---|---|
| `messages` | Data types with a fixed maximum size: scalars, bounded byte strings, fixed arrays |
| `interfaces` | A named push interface carrying one message type |
| `components` | Reusable definitions: kind (application, device, service), ports, properties, and one or more implementations |
| implementation | How a component is built for one target kind: `linux`, `rtos` or `fpga`; language; memory profile; execution contexts (threads or tasks); timers; which context handles each port |
| `assembly` | Instances of components and the connections between their ports. Each connection has a class (control, data, event), a queue depth, an overflow policy and an optional deadline |
| `deployments` | A board, a placement for every instance (domain and implementation) and a transport binding for connections that need one |
| `standard` | `sca` with version and profile, or `native` |

A component can have several implementations. `MacScheduler` in the reference waveform has a Linux
implementation and an RTOS implementation; `PhyLoopback` has a Linux C model and an FPGA
implementation. The deployment picks one per instance.

Every bound is in the model: message sizes, queue depths, stack sizes, timer periods. That is what
makes static allocation possible. The compiler computes a memory ledger from these bounds.

## 4. Board packs: how boards are added

A board pack is a JSON file that describes what a board offers, not how to generate code for it.

| Part of a pack | Content |
|---|---|
| Domains | Each processor cluster or FPGA: kind (linux, rtos, fpga), OS, architecture, cores, how it executes (native process, FreeRTOS simulator, Verilated process, or real target) and its toolchain |
| Links | For each pair of domains, the transports available, the message classes each may carry, the maximum payload and a qualification |
| Memory regions | Shared regions with size and base address. A base is null until it is imported from a real hardware export. Addresses are never invented |
| FPGA facts | Part, clock, AXI widths |
| Qualification | `illustrative` (structure only), `experimental` (passes the acceptance suite in simulation), `qualified` (evidence from hardware) |

The compiler uses a pack only to check and resolve a deployment: is this instance's implementation
valid for that domain, does a link exist between the two domains, does the chosen transport carry
this class of message, does the message fit the payload limit. A new board is a new file.

| Connection between | Transports in v0.2 | Typical use |
|---|---|---|
| Same process | `direct` (call), `local_queue` (bounded queue to the receiving context) | Everything inside one process |
| Linux and Linux | `shm_ring`, `unix_socket` | Processes on the application cores |
| Linux and RTOS | `shm_ring` for data, `rpmsg` for control and events | A53 to R5 |
| CPU and FPGA | `axi_stream` for data, `axi_lite` for registers | Processor to programmable logic |

RPMsg is offered for control and events only. Its payload limit and latency make it a poor data
path. The delivered packs do not offer it for data at all, so binding a data link to it is the error
`E-LINK-01`; a pack that does offer it gets the warning `W-LINK-01`. No RPMsg transport is implemented
in the runtime yet: target builds get a transport stub.

Packs delivered: `host_sim` (all three domains simulated on the development machine,
experimental), `zcu102`, `zcu111` and `linux_fpga_generic` (all three illustrative: no address in
them comes from a vendor export). The pack SDK (`wf pack new | validate | import | test`)
scaffolds further boards from a SoC family template and runs the acceptance suite against them.

## 5. Compiler

```
model.json --> load (duplicate keys and oversize rejected) --> schema check
           --> semantic rules --> resolution against the board pack --> IR --> backends --> writer
```

Every finding is a diagnostic with a stable rule id, a severity, a path into the model and a hint.
Examples: `E-PORT-04` a required uses port is not connected, `E-DEP-04` the implementation's target
kind does not match the domain, `E-LINK-01` the board offers no such transport between these
domains, `E-LINK-03` the message does not fit the transport's payload limit, `W-LINK-01` RPMsg is
bound to a data link, `W-TIME-01` a connection with a deadline crosses domains that share no
timebase in the pack's `timebases[]`, `I-QUAL-02` the board pack is illustrative.

The resolved IR is the contract between the compiler and every backend. It lists processes,
instances with their contexts, timers and handlers, connections with their scope (within a process,
between processes, between domains) and resolved transport, the wire layout and type hash of each
message, the start order and the memory ledger. The IR carries digests of the model and the pack,
and every generated file carries the model digest.

## 6. Generated code and what you write

For each software component the native backend generates a header that is the contract with your
code, and the plumbing behind it. For a component `MacScheduler` with an input port `from_app`, an
output port `to_phy`, a timer `slot` and a property `slot_budget`:

```c
/* You implement these hooks. */
wf_status MacScheduler_on_initialize(MacScheduler *self);
wf_status MacScheduler_on_start(MacScheduler *self);
void      MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg);
void      MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us);

/* The tool gives you these. */
wf_status MacScheduler_to_phy_loan(MacScheduler *self, Burst **msg);
wf_status MacScheduler_to_phy_commit(MacScheduler *self, Burst *msg);
uint32_t  MacScheduler_get_slot_budget(const MacScheduler *self);
```

Your scheduler is the body of `on_timer_slot`; your routing is the body of `on_from_app`. You do
not create threads, queues, sockets or timers. The same user file compiles for every deployment,
because where the message goes after `commit` is decided by the generated wiring, not by your code.

Per process the backend generates one assembly file that statically defines every object (contexts,
queues, pools, connections, transports) and one `wf_main` that runs the lifecycle and prints a
machine-readable result line. A top-level CMake project builds one executable per process.

## 7. Runtime

The runtime is a small C11 library with one public header, `runtime/include/wf/wf.h`.

| Object | Role |
|---|---|
| `wf_pool` | Fixed-block pool. All message storage comes from pools sized by the model |
| `wf_context` | One thread (Linux) or task (RTOS) with a bounded event queue. Everything that runs in a context is serialised, so component state needs no locks |
| `wf_timer` | Periodic timer delivered in a context, with a declared overrun policy (skip or coalesce) and a missed-period counter |
| `wf_conn` | The sending side of a connection. `loan` returns a block, the component fills it in place, `commit` hands it over. No copy inside a process |
| `wf_ingress` | The receiving side of a connection that crosses a process boundary: receive a frame, check it, decode into a pool block, post to the context |
| `wf_transport_v1` | The transport plug-in interface: `shm_ring`, `unix_socket`, and board-specific ones supplied by a board support package |
| `wf_app` | The application manager: drives every component through the SCA-shaped lifecycle in start order, with rollback on failure |

A connection behaves the same whichever transport carries it: bounded, with a declared overflow
policy (`return_full`, `drop_new`, `drop_oldest`, `keep_latest`), counted statistics and an optional
deadline check. Frames that cross a process boundary carry a 24-byte header with the message type
hash, a sequence number and a send time, so version mismatches, gaps and late messages are detected
and counted rather than silently corrupting data.

### Memory

No runtime function and no generated function calls the allocator. Objects are defined statically
by the generated assembly file; the runtime works only on storage it is given.

Four profiles say what a component is allowed to do, and the build enforces them:

| Profile | Meaning | Enforcement |
|---|---|---|
| `STATIC_ONLY` | No allocator call by the component | Heap guard counts any call from the component's contexts after the freeze point |
| `NO_HEAP` | The same claim; in v0.2 it is enforced identically to `STATIC_ONLY`. On an RTOS the kernel is also built with dynamic allocation off | As above |
| `INIT_ONLY` | Allocation allowed during initialise, none after start | As above; the freeze point is after initialise and configure |
| `MANAGED` | Ordinary code, for non-real-time parts such as a management application | Not checked |

The heap guard is a link-time wrapper around `malloc`, `calloc`, `realloc`, `free` and the aligned
variants (`--wrap`). After the freeze point, which is when initialise and configure have finished,
it counts every call made from a strict context; a run with a non-zero count fails. The guard sees
calls made from code linked into the executable. It does not see `operator new` inside a shared
C++ standard library, so C++ user code is a later step: the planned rule is polymorphic memory
resources with a null upstream, drawing from a static buffer and failing loudly instead of
reaching the heap.

The memory ledger the compiler prints covers context stacks and message pools. It does not yet
count runtime objects, event queues, frame buffers, rings or user state.

Thread priorities from the model take effect on the RTOS. On Linux they are applied only when
real-time scheduling is requested (`WF_RT_SCHED=1`) and permitted; otherwise threads run at the
default priority.

One limit is stated plainly: on Linux the C library and the kernel allocate on their own behalf
(thread creation, for example). The claim is about generated code, the runtime and checked user
contexts, not about the whole process.

## 8. Linux, RTOS and FPGA on the host and on the board

| Domain | On the host board (`host_sim`): built, run and tested | On a Zynq UltraScale+ board: design intent, nothing has run on a board |
|---|---|---|
| Linux | A normal process | The same code cross-compiled for AArch64 (done: it builds) |
| RTOS | A process running the FreeRTOS kernel on its POSIX simulator port; tasks, queues and timers are real FreeRTOS objects, statically allocated | Planned: the same code for the Cortex-R5 with the board's FreeRTOS port (today: compile check of the sources only, no R5 port linked) |
| FPGA | The generated RTL compiled with Verilator into a process that bridges shared-memory rings to AXI4-Stream | Planned: the same RTL in Vivado, with AXI DMA and UIO or memory-mapped access on the CPU side (today: an untested project script, no CPU-side driver code) |

The OS abstraction inside the runtime is small (thread or task, mutex, semaphore, clock, sleep), so
the core is identical on both operating systems. Zephyr is a further port of the same abstraction.

Between Linux and the RTOS the data path is a single-producer single-consumer ring in shared
memory. On the host the memory is a POSIX shared-memory object; on the board it is a reserved
memory region with an inter-processor interrupt as the doorbell. The ring carries a header with a
magic number, a version and an epoch so that a stale region or a restarted peer is detected.

## 9. FPGA shell

For an FPGA component the tool generates the interface shell and you write the core.

- An AXI4-Lite register block built from the component's properties, plus ID, VERSION, CONTROL and
  STATUS registers. Read-write properties are software-writable registers; read-only properties are
  status registers driven by the core.
- An AXI4-Stream slave for each input port and a master for each output port. One message is one
  packet; the bytes are the same wire encoding the software uses, so both sides agree by
  construction.
- A wrapper that instantiates your core, a top level for the FPGA domain, a C header with register
  offsets and accessors, the register map as JSON and Markdown, a Verilator testbench and a Vivado
  project script.

Timing closure, clock-domain crossing sign-off and resource use stay with the FPGA engineer. The
tool does not generate constraints and does not claim them.

## 10. SCA

The model was shaped so that the SCA concepts are in it rather than added afterwards.

| Model | SCA 4.1 |
|---|---|
| Component kind application, device, service | Component type in the software component descriptor |
| Ports, uses and provides | Uses and provides ports; connections in the software assembly descriptor |
| Properties | Simple properties in the properties descriptor; configure and query |
| Lifecycle hooks | LifeCycle (initialize, releaseObject), ControllableInterface (start, stop), PropertySet, TestableInterface |
| Assembly and start order | Software assembly descriptor with an assembly controller |
| Device instances and FPGA proxies per CPU domain | Device configuration descriptor |

The SCA backend writes the nine SCA 4.1 descriptor types (SPD, SCD, PRF, SAD, DCD, DMD, DPD, PDD,
ADD), IDL for the base interfaces and for every model interface, C++ adapters per component
(`<Component>_Resource` or `_Device`, and `wf_sca::ApplicationManager` over the assembly), a mapping
document and a traceability matrix organised by capability. The runtime's application manager
drives components through the same lifecycle operations. Two further outputs run that life cycle:

- `gen/sca/framework`: an in-process framework facade (`wf_sca::framework`: domain manager, device
  manager, application factory, application) and the program `sca_demo`, built by `wf build` for a
  deployment with one Linux process. It links the facade with the real components and user code
  and drives install, create, initialize, configure, start, run-time disconnect and connect,
  stop, release and uninstall; for these the facade calls `wf_app` directly. It also calls every
  component through its CF adapter (identifier, query, configure, runTest, and for one component
  start, stop and the port operations) before the application starts. The ordinary process
  executables do not link any SCA code.
- `gen/sca_corba` (optional, needs omniORB): a CORBA server per model that exposes the adapters
  as CORBA objects, and a client that runs the same life cycle over CORBA. The messages of the
  waveform still travel over the WaveForge transports.

The wording matters. The output is SCA 4.1-aligned (SCA-targeting) and is not a compliance claim:
compliance is decided by an accredited test laboratory against the official requirements, on a
real operating environment with a core framework. The facade is a static, in-process stand-in,
not a core framework product. The data-path transports in this design are WaveForge transports, not
a standardised SCA transfer mechanism. The tests validate the descriptors against the official SCA 4.1
DTDs when the official release files have been imported with `third_party/import_sca41_official.sh`
(the files stay out of the repository), and otherwise against a third-party copy (Geontech/sca-jtnc,
commit 9059fc29, fetched by `third_party/fetch_sca41_reference.sh`). The traceability matrix
carries the official SCAnnn requirement ids by WaveForge's own reading; applicability stays
undetermined until an assessor reviews it (`docs/review/sca41-official-check.md`).

IRSA, the second priority, is planned as a second profile over the same model with its own
descriptor and traceability output.

## 11. Studio

A local web application: a React canvas served by a small Python service bound to the loopback
interface. The service calls the real compiler for every check, so the browser never holds a
second copy of the rules.

- Palette of components, drag to create instances, connect ports, delete, undo and redo.
- Inspectors for instances, connections, components, messages and deployments.
- Deployment view: nodes tinted by domain, only legal implementations and transports offered, the
  qualification of each transport shown, a banner for illustrative boards.
- Live diagnostics with rule ids, and Generate, Build and Run with the run report shown.

## 12. Agent layer

Off by default. The product is complete without it, and with it off there are no model calls and
no network use.

```mermaid
flowchart LR
  llm[Language model, optional] -->|typed tool calls| kernel[Tool kernel]
  mcp[MCP client] -->|stdio| kernel
  kernel --> read[Read and compute tools]
  kernel --> propose[Propose tools]
  propose --> store[(Pending proposals)]
  human[Engineer] -->|approve| apply[Apply]
  store --> apply --> compiler[Compiler re-validates] --> model[(model.json)]
```

Three layers, cheapest first:

1. **Deterministic analysers**, no model needed. Architecture rules (RPMsg on a data path, a queue
   too small for the producer's rate, a deadline tighter than the receiver can serve, a managed
   component feeding a strict one) and code rules on user files (allocation, blocking calls and
   retained message pointers in hooks, unchecked send results, missing hooks).
2. **A typed tool kernel.** Known components, board packs and compiler operations are exposed as
   tools with JSON schemas: search the catalogue, read a slice of the model, validate, plan, list
   legal transports, and typed edits such as add instance, connect ports, place instance, bind
   transport. The same tools are served to any MCP client with `wf mcp`.
3. **A bounded assistant**, only when a provider is configured. It may explain, rank and propose.

Security design:

- No shell tool, no general file tool, no network tool. Tools work inside one project directory.
- Edit tools produce proposals with a diff and the diagnostics before and after. Applying a
  proposal needs an explicit approval and a server started with `--allow-apply`, checks that the
  model has not changed since the proposal was made, and re-validates with the compiler.
- Tool definitions are pinned by hash in a manifest; a changed definition stops the server.
- Tool results and file contents are passed to the model as data, never as instructions.
- Hard budgets on steps, tokens, time and result size; every call is written to an audit log.
- Components are chosen by id from the catalogue, never invented.

Cost: the deterministic layers cost nothing to run. The assistant sends compact slices and
summaries rather than the whole model, keeps a stable prompt prefix for caching, and works with a
local OpenAI-compatible server as well as a hosted provider.

## 13. Verification

| Level | What is checked |
|---|---|
| Compiler | Schema, rule tests, deterministic output, user-file preservation, edited-file detection |
| Codec | Golden vectors computed independently; malformed input rejected |
| Runtime | Unit tests per object, two-process transport tests, AddressSanitizer, UndefinedBehaviorSanitizer and ThreadSanitizer runs, heap-guard tests |
| FPGA | Lint, register testbench, stream testbench with random backpressure |
| System | The reference waveform end to end per deployment: every PDU returns intact, no drops, no heap violations |
| Board | The pack acceptance suite; the result is compared with the qualification the pack declares |

The reference waveform is the acceptance test: an application sends numbered PDUs, the MAC queues
them and releases a budget per slot as bursts, the PHY loops each burst back, the MAC returns PDUs
to the application, and the application checks sequence and content.

## 14. Repository layout

```
schemas/        model and board-pack schemas
packs/          board packs and SoC family templates
host/wf/        the tool: compiler core, generators, commands, service, agent layer
runtime/        the C runtime, platforms (POSIX, FreeRTOS), transports, tests
hdl/            reusable RTL
studio/         the canvas application
library/        reusable component definitions
examples/       the reference waveform with its user code
tests/          tests per package
docs/           this document, the contracts, the user guide, the board-pack guide
reports/        research report, baseline review, revised architecture and roadmap
```

## 15. Status

This section is updated at delivery with what was built and run. See `docs/status.md`.

## 16. Next steps after the working model

1. Bring up `zcu102` on hardware or in QEMU: import the hardware export into the pack, write the
   board support transports (reserved memory with IPI, AXI DMA, UIO), run the acceptance suite.
2. Have an assessor review the mapping of the traceability matrix to the official requirements
   and decide applicability; choose the core framework for the operating environment.
3. Zephyr port of the OS abstraction; C++ component API with polymorphic memory resources.
4. IRSA profile.
5. Request and reply interfaces, and streams with sample-rate metadata, in addition to push.
