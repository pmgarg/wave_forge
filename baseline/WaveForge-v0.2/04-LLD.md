# 04 — Low-Level Design

Version 0.2 · 2026-12-16

**Purpose.** This document describes the modules of WaveForge v0.2 and the contracts between
them: the compiler modules and their rule table, the resolved IR key by key, the artifact writer
and manifest, the generated component API, the process contract, what each backend emits, and the
sequences for start-up, a message crossing a process boundary, shutdown and failure. It follows
the section structure of the v0.1 LLD. The binding source for the contracts is
`docs/contracts.md` in the repository; where the two differ, the repository wins.

> **Changes from v0.1**
> - The ten-pass pipeline P0–P9 is realised as four steps: **load, schema, semantic rules with
>   resolution, emit**. Capability, execution and resource checks are part of resolution against
>   the board pack.
> - **Rule ids are renamed and implemented.** v0.1's `R-TYPE-01`, `R-PORT-01` … were a proposal;
>   v0.2 has 36 implemented rules `E-…`, `W-…`, `I-…` (section 3).
> - The **IR is specified key by key** and carries processes, scopes, handler contexts and the
>   resolved transport of each connection, none of which v0.1's IR had.
> - The **generated API** is per component with typed hooks and a loan API per uses port,
>   instead of v0.1's per-port `sample_send` copy call.
> - The **lifecycle** is the SCA-shaped five-state machine NEW, INITIALIZED, RUNNING, STOPPED,
>   RELEASED (plus FAILED). v0.1's CONFIGURED and STOPPING states are not separate states.
> - **Exit codes** are 0, 2, 3, 4, 5. v0.1's 6 (policy), 7 (verification) and 8 (timeout) belong to
>   blocks that v0.2 does not build.
> - The **RunSpec, sandbox and evidence schema** of v0.1 sections 8 and 9 are not implemented.
>   `wf build`, `wf run` and `wf test` with a process result line take their place.
> - New: **generated component tests and a test harness**, and the **FPGA shell** layout.

**Status.** Sections 1 to 5 describe code that exists and is covered by 33 passing tests
(`tests/core`). Sections 6 to 11 describe the contracts the runtime and the backends are being
built to; the per-file lists were checked against the backends as they stood at the time of
writing and may still gain files. Delivery status is in `docs/status.md`.

## 1. Repository and implementation boundaries

```text
schemas/                    model.schema.json (v0.2), board-pack.schema.json (v0.1)
packs/boards/               board packs: host_sim, zcu102, ...
packs/soc/                  SoC family templates used by the pack SDK
host/wf/                    the tool (Python 3.11+): compiler core, CLI
host/wf/generators/         backends: native, fpga, sca, docs
host/wf/commands/           CLI extensions: build, run, test, studio, pack, agent, mcp
host/wf/agent/              optional agent layer
host/wf/service.py          local HTTP service for the studio
runtime/include/wf/wf.h     the runtime C11 API (ABI 1)
runtime/src/                OS-neutral core
runtime/platform/           posix, freertos
runtime/transports/         shm_ring, unix_socket
hdl/                        hand-written reusable RTL
studio/                     React canvas
library/components/         reusable component definitions
examples/ref_waveform/      the reference model and its user code
tests/<package>/            pytest suites
```

Host: Python 3.11+, standard library plus `jsonschema`, `jinja2` (and `mcp` for the MCP server).
Target: C11 for runtime, generated code and user code; SystemVerilog for FPGA shells. The schema
admits `cpp` as an implementation language; the native backend generates C in v0.2 and a C++
component API is a later step.

## 2. Host module API and contracts

| Module / function | Input | Output and failure |
|---|---|---|
| `wf.model.load_json(path)` | file | dict; raises on duplicate keys or a file above 8 MiB |
| `wf.model.load_model(path, diags)` | file | model dict or `None`; `E-PARSE-01`, `E-SCHEMA-01` |
| `wf.model.load_pack(board_id, diags, extra_dirs)` | pack id | pack dict or `None`; `E-PACK-01..03`, `E-SCHEMA-02` |
| `wf.model.canonical_json(obj)`, `digest(obj)` | any JSON value | sorted-key compact JSON; SHA-256 hex of it |
| `wf.resolve.validate(model, diags)` | model | diagnostics for rules that need no board |
| `wf.resolve.resolve(model, deployment, pack, diags)` | model, deployment id, pack | IR dict or `None` when any error was raised |
| `wf.resolve.message_layout(msg)` | message | wire layout, `max_wire_bytes`, `type_hash`, `type_hash32` |
| `wf.compiler.validate_model_file(path, deployment=None)` | file | `(model, diags)`; without a deployment every deployment is resolved |
| `wf.compiler.compile_file(path, deployment)` | file, deployment id | `(ir, diags)` |
| `wf.compiler.generate(ir, out_dir, backends, force, user_dir)` | IR | summary `{written, kept_user_files, removed, orphan_user_files, backends}`; raises `GenerationConflict` |
| `wf.generators.available_backends()` / `plan(ir, names)` | IR | backend names found; concatenated artifact list |
| `wf.artifacts.write_artifacts(out_dir, artifacts, ir, force, user_dir)` | artifacts | writes files and `wf-manifest.json` |

**Digests.** `digest` is SHA-256 over canonical JSON (UTF-8, sorted keys, compact separators). The
IR carries `model_digest`, `pack_digest` and `ir_digest`; every generated file carries the model
digest in its banner. No timestamp or host path enters an artifact.

**Diagnostics.** `{rule_id, severity, path, message, hint}`; severity is `error`, `warning` or
`info`; `path` is a JSON-pointer-like path into the model or a pack file path. Output is
de-duplicated and sorted by severity, rule id, path, message, so it is deterministic.

**CLI.** `wf validate | plan | generate | deployments | packs` are built in. Any module
`host/wf/commands/<name>.py` that exposes `register(subparsers)` is discovered at start-up and
adds its commands (`build`, `run`, `test`, `studio`, `pack`, `agent`, `mcp`). A missing or broken
extension does not stop the core commands.

Exit codes: 0 success; 2 the model or pack has errors; 3 a backend, tool or toolchain is not
available; 4 generation conflict; 5 internal error.

## 3. Compiler pipeline and rule table

| Step | Module | What it does | Rejects |
|---|---|---|---|
| Load | `model.py` | Read, size limit, duplicate-key check, root must be an object | `E-PARSE-01` |
| Schema | `model.py` | JSON Schema Draft 2020-12, `additionalProperties: false` everywhere | `E-SCHEMA-01` (model), `E-SCHEMA-02` (pack) |
| Semantic rules | `resolve.validate` | References, properties, execution, ports | `E-REF`, `E-PROP`, `E-EXEC`, `E-PORT` |
| Resolution | `resolve.resolve` | Placements, bindings and links against the pack; processes; ledger; IR | `E-DEP`, `E-LINK`, notes `I-QUAL` |
| Emit | `generators`, `artifacts` | Pure backends, then the writer | `GenerationConflict` |

Resolution returns no IR if any error exists. Warnings and notes do not block.

| Rule | Severity | Meaning |
|---|---|---|
| `E-PARSE-01` | error | The model cannot be read or its root is not an object |
| `E-SCHEMA-01` | error | The model violates the model schema |
| `E-SCHEMA-02` | error | A board pack violates the pack schema |
| `E-PACK-01` | error | Board pack not found |
| `E-PACK-02` | error | Board pack cannot be read |
| `E-PACK-03` | error | Pack id does not match its file name |
| `E-REF-01` | error | Duplicate id (message, field, interface, component, port, property, implementation, context, timer, instance, connection, deployment) |
| `E-REF-02` | error | An interface names an unknown message |
| `E-REF-03` | error | A port names an unknown interface |
| `E-REF-04` | error | An instance names an unknown component |
| `E-REF-05` | error | A connection endpoint names an unknown instance or port |
| `E-PROP-01` | error | A property default or override is the wrong kind or out of the type's range |
| `E-PROP-02` | error | An instance overrides a property the component does not have, or a read-only one |
| `E-EXEC-01` | error | A timer or handler names an unknown context |
| `E-EXEC-02` | error | A handler names an unknown port, a port that is not provides, or a port that already has a handler |
| `E-EXEC-03` | error | A provides port of a software implementation has no handler context |
| `E-EXEC-04` | error | An FPGA implementation declares contexts, timers or handlers |
| `E-EXEC-05` | error | Language `sv` and target kind `fpga` are not used together |
| `E-EXEC-06` | error | A software implementation has no execution context |
| `E-PORT-01` | error | A connection does not go from a uses port to a provides port |
| `E-PORT-02` | error | The two ports of a connection have different interfaces |
| `E-PORT-03` | error | A uses port has more than one connection (fan-out needs an explicit component) |
| `E-PORT-04` | error | A required uses port is not connected |
| `W-PORT-01` | warning | A provides port has no connection |
| `E-DEP-01` | error | Unknown deployment, or the deployment names a different board than the pack given |
| `E-DEP-02` | error | A placement names an unknown instance, an instance is placed twice, or an instance has no placement |
| `E-DEP-03` | error | The board has no such domain |
| `E-DEP-04` | error | The component has no such implementation, or the implementation's target kind differs from the domain's kind |
| `E-DEP-05` | error | A binding names an unknown connection, a connection is bound twice, or a connection that needs a binding has none |
| `E-DEP-06` | error | A process spans two domains |
| `E-LINK-01` | error | The board offers no such transport between the two domains, or the transport does not carry this class of link |
| `E-LINK-02` | error | Transport scope mismatch: an in-process transport across processes, a cross-process transport inside one process, or an AXI transport without an FPGA endpoint (or the reverse) |
| `E-LINK-03` | error | The message's maximum wire size exceeds the transport's payload limit |
| `W-LINK-01` | warning | RPMsg is bound to a data link |
| `I-QUAL-01` | info | The chosen transport is illustrative on this board |
| `I-QUAL-02` | info | The board pack is illustrative |

Default process names when a placement gives none: `<domain>_main` for software domains;
`<domain>_sim` for an FPGA domain executed as a Verilated process, otherwise `<domain>_top`.

## 4. The resolved IR

`wf plan MODEL --deployment D` prints it. It is plain JSON; backends read nothing else.

| Key | Content |
|---|---|
| `ir_version`, `tool_version` | `"0.2.0"` and the tool version |
| `model_id`, `model_description` | From the model |
| `model_digest`, `pack_digest`, `ir_digest` | SHA-256 of the canonical model, pack, and IR without its own digest |
| `deployment`, `deployment_description` | The resolved deployment |
| `standard` | `{name, version, profile}` |
| `board` | `{id, name, soc_family, qualification, fpga, memory_regions}` |
| `messages[]` | Messages in use: `{id, version, description, c_name, fields[], max_wire_bytes, fixed_size, struct_bytes_estimate, type_hash, type_hash32}`; field `{id, type, c_type, wire_max_bytes}` plus `max_bytes` or `elem`, `count` |
| `interfaces[]` | Interfaces in use: `{id, version, style, message}` |
| `components[]` | Definitions in use: `{id, kind, description, ports[], properties[]}`; each property has its `index` |
| `domains[]` | The pack's domains with `toolchain` and the ids of the `processes` placed there |
| `processes[]` | `{id, domain, kind, os, execution, instances[]}`; `execution` is `native_process`, `freertos_posix_sim`, `verilated_process` or `target` |
| `instances[]` | `{id, component, kind, description, implementation, target_kind, language, memory_profile, domain, process, properties[], ports[], contexts[], timers[], handlers}` |
| `instances[].properties[]` | `{id, index, type, c_type, access, value, description}`; `value` is the override or the default |
| `instances[].ports[]` | `{id, direction, interface, message, optional, connections[]}` |
| `instances[].contexts[]` | `{id, priority, stack_bytes, affinity}` |
| `instances[].timers[]` | `{id, period_us, overrun, context}` |
| `instances[].handlers` | Map of provides port to context id |
| `connections[]` | `{id, class, queue_depth, overflow, deadline_us, interface, message, scope, from, to, transport}` |
| `connections[].scope` | `intra_process`, `inter_process` or `inter_domain` |
| `connections[].from`, `.to` | `{instance, port, domain, process}`; `to` also has `context`, the context that handles the port (null for an FPGA instance) |
| `connections[].transport` | `{id, config, qualification, implementation, max_payload_bytes}` |
| `start_order[]` | Instance ids: devices, then services, then applications; by id within a kind |
| `memory_ledger[]` | Per instance `{instance, stack_bytes, message_pool_bytes, total_bytes_estimate, note}` |

The IR is never an input a user edits. The native backend saves a copy as `gen/wf-ir.json` so
`wf build` and `wf run` know the processes and toolchains without re-reading the model.

## 5. Code ownership and regeneration

An `Artifact` is `{path, content, ownership, backend, origin, executable}`. `ownership` is
`generated` or `user`. A user-owned artifact has a path starting with `user/`; the writer maps
that prefix onto the user directory (`--user-dir`, default `<model dir>/user`).

Writer rules, in order:

1. Reject an absolute path, a path with `..`, two artifacts with one path, an unknown ownership,
   and any mismatch between ownership and the `user/` prefix.
2. Refuse to write through a symlink.
3. For a generated file that exists and is in the previous manifest: if its SHA-256 differs from
   the recorded one it was edited by hand; stop with `GenerationConflict` unless `--force`.
4. A user file that exists is kept untouched and listed as kept. A missing one is written from
   its template once.
5. Files are written to a temporary name and renamed into place.
6. A generated file in the previous manifest that is no longer produced is deleted (if unedited,
   or with `--force`). A user file that is no longer produced is never deleted; it is reported in
   `orphan_user_files`.

`wf-manifest.json`:

```json
{
  "manifest_version": "0.1.0",
  "model_id": "RefWaveform", "deployment": "host_linux",
  "model_digest": "…", "ir_digest": "…", "tool_version": "0.2.0",
  "user_dir": "…/examples/ref_waveform/user",
  "files": [
    {"path": "gen/common/Pdu.h", "ownership": "generated", "backend": "native",
     "origin": "message:Pdu", "sha256": "…", "template_sha256": "…"}
  ],
  "orphan_user_files": []
}
```

v0.1's staged atomic switch of a whole generation and its crash recovery are not implemented;
writes are atomic per file.

## 6. Generated component API (C)

For component `MacScheduler` with provides port `from_app` (message `Pdu`), uses port `to_phy`
(message `Burst`), timer `slot`, read-write property `slot_budget` and read-only property `slots`:

```c
#include "wf/wf.h"
#include "Pdu.h"
#include "Burst.h"
#include "MacScheduler_state.h"       /* user file: typedef struct { ... } MacScheduler_state; */

typedef struct MacScheduler MacScheduler;              /* generated; embeds the user state by value */
MacScheduler_state *MacScheduler_state_of(MacScheduler *self);
const char *MacScheduler_instance_id(const MacScheduler *self);

/* Hooks the user implements. */
wf_status MacScheduler_on_initialize(MacScheduler *self);
wf_status MacScheduler_on_start(MacScheduler *self);
wf_status MacScheduler_on_stop(MacScheduler *self);
wf_status MacScheduler_on_release(MacScheduler *self);
wf_status MacScheduler_on_configure(MacScheduler *self, uint32_t prop_index);
void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg);   /* msg valid during the call only */
void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us);

/* API generated for the user. */
wf_status MacScheduler_to_phy_loan(MacScheduler *self, Burst **msg);
wf_status MacScheduler_to_phy_commit(MacScheduler *self, Burst *msg);
wf_status MacScheduler_to_phy_cancel(MacScheduler *self, Burst *msg);
wf_status MacScheduler_to_phy_send(MacScheduler *self, const Burst *msg);
uint32_t MacScheduler_get_slot_budget(const MacScheduler *self);
void MacScheduler_set_slots(MacScheduler *self, uint32_t value);     /* read-only = status, set by the component */
void MacScheduler_request_stop(MacScheduler *self);

#define MACSCHEDULER_PROP_SLOT_BUDGET 0u
#define MACSCHEDULER_PROP_SLOTS 1u
```

Rules: a hook does not block, does not allocate and does not keep `msg`. Hooks and timers of one
context are serialised by the runtime. The result of `loan`, `commit` and `send` is checked;
`WF_FULL` means the bound was reached and nothing was consumed.

The wire form is not `sizeof` the struct. A `bytes` field `f` becomes
`uint16_t f_len; uint8_t f[max_bytes];` in C and `u16 length + length bytes` on the wire. `Pdu`
(`seq u32, dst u16, payload bytes(256)`) has a maximum wire size of 264 bytes; `Burst` 266.
Decoders reject truncated input, trailing bytes, a length above the maximum and a `bool` other
than 0 or 1.

Behind the header, `<Component>_gen.c` holds the instance struct, the trampolines from
`wf_handler_fn` to the typed hooks, the property table (`wf_property_desc`) and the
`wf_component_ops` implementation: `configure` checks index, access and size, stores the value
and calls `on_configure`; `query` copies the value out; the lifecycle operations call the hooks.

## 7. Component lifecycle and dispatch

States (`wf_lifecycle_state`): `NEW → INITIALIZED → RUNNING → STOPPED → RELEASED`, with `FAILED`
reachable from a failing operation. The application manager owns the state and returns `WF_STATE`
for an operation that is not allowed in the current state.

| Operation | SCA interface it follows | Allowed from | Effect |
|---|---|---|---|
| `initialize` | LifeCycle | NEW | `on_initialize`; to INITIALIZED |
| `configure` | PropertySet | INITIALIZED, RUNNING, STOPPED | set one property; read-only properties and wrong sizes are rejected |
| `query` | PropertySet | any but NEW | read one property |
| `start` | ControllableInterface | INITIALIZED, STOPPED | `on_start`; to RUNNING |
| `stop` | ControllableInterface | RUNNING | `on_stop`; to STOPPED |
| `release_object` | LifeCycle | INITIALIZED, STOPPED, FAILED | `on_release`; to RELEASED |
| `run_test` | TestableInterface | not gated by the application manager | self test by id, called through the component's operations |

This state machine is WaveForge's realisation of the operations; it is not a statement of what
the SCA specification mandates.

Dispatch in a context: take the next event from the bounded queue, call the handler, release the
message block if the event carries a pool, update counters; check timers against their absolute
next deadline on the monotonic clock. An overdue timer is handled by its declared policy: `skip`
drops the missed periods, `coalesce` delivers one call for several; both count the missed
periods and neither catches up without bound. Priorities 0 to 99 are mapped per OS. Linux
scheduling is not a hard deadline guarantee.

## 8. Process contract, build and run

Each software process in the IR becomes one executable `wf_<process>`.

- **Entry.** The generator emits `int wf_main(int argc, char **argv)`; the platform library
  supplies `main` (POSIX) or a start-up task that calls `wf_main` (FreeRTOS).
- **Arguments.** `--duration-ms N` (0 = until a component requests stop or a termination signal),
  `--set <instance>.<property>=<value>`, `--quiet`.
- **Environment.** `WF_RUN_ID` is appended to every cross-process endpoint name so parallel runs
  do not collide.
- **Sequence.** `wf_runtime_init` → static wiring → `wf_app_initialize` → configure properties →
  `wf_heap_freeze` → `wf_app_start` → `wf_app_wait` → `wf_app_stop` → `wf_app_release` → result.
- **Result.** Exactly one stdout line `WF_RESULT {json}` with `process`, `status`, `heap_guard`,
  `heap_violations`, per-instance state and property values, per-connection `sent`, `delivered`,
  `full`, `dropped`, `deadline_miss`, and per-context `dispatched`, `queue_high_water`,
  `timer_overruns`. The line is built in a static buffer sized from the model.
- **Exit code.** 0 when the status is ok and no strict context violated the heap rule, else 1.

`wf build OUT [--strict]` configures `OUT/gen` with CMake and Ninja per domain toolchain;
`--strict` links the heap guard. For a board whose domains execute on `target`, Linux processes are
cross-compiled and RTOS sources get a compile-only check; nothing is run. `wf run OUT` starts every
process of a host deployment with one fresh `WF_RUN_ID`, waits for the process that hosts
application components, terminates the others, and merges the result lines into one report.
`wf test OUT` builds, runs the component tests, then the system run.

Compared with v0.1: commands are argument vectors without a shell, toolchains come from the board
pack, and CMake builds are per deployment; there is no RunSpec, quota, mount plan or sandbox.

## 9. What each backend emits

### Native (`gen/`)

| Path | Content |
|---|---|
| `wf-ir.json` | The IR this tree was generated from |
| `README.md` | Description of this tree and the commands |
| `CMakeLists.txt` | One executable per software process, component tests, optional `fpga/sim` and `sca` subdirectories; requires `WF_RUNTIME_DIR` and `WF_USER_DIR`, so no host path is baked in |
| `common/<Msg>.h`, `<Msg>_codec.c` | Struct, `*_MAX_WIRE_BYTES`, `*_TYPE_HASH32`, encode, decode |
| `common/wf_model.h` | Model id, digests, instance and connection ids |
| `common/wf_support.h/.c` | Shared helpers of generated code (argument parsing, result line building) |
| `components/<C>/<C>.h`, `<C>_gen.c` | The component API and its plumbing |
| `processes/<p>/assembly.h/.c` | Static storage and wiring: contexts with queue storage, pools, connections, ingresses, transports, the component table |
| `processes/<p>/wf_main.c` | The process contract |
| `tests/…` | Test support and one generated test per component |
| `common/wf_target_transports.h`, `target_stubs/wf_target_transports.c` | Only for boards with target-only transport implementations: declarations and stubs returning `WF_UNAVAILABLE`, to be replaced by the board support package |
| `user/<C>/<C>_state.h`, `user/<C>/<C>_<impl>.c`, `user/<C>/test_<C>.c` | User-owned templates, written once |

Wiring by scope: `intra_process` with `direct` becomes a `WF_CONN_DIRECT` connection (a call in
the sender's context); with `local_queue` a `WF_CONN_LOCAL_QUEUE` connection to the context the IR
names; `inter_process` and `inter_domain` become a `WF_CONN_REMOTE` connection on the sending side
and a `wf_ingress` on the receiving side. A process with at least one ingress gets a generated I/O
context whose periodic timer polls every ingress. The endpoint name of a remote connection is
`<model_id>.<connection_id>` and the sender owns the underlying resource.

Contexts of instances whose memory profile is `STATIC_ONLY`, `NO_HEAP` or `INIT_ONLY` are created
with `strict_heap = true`.

### Generated tests and harness

For each software component the backend generates a test executable registered with CTest. It
instantiates one instance on the real runtime, wires its uses ports to capture stubs, and checks
what needs no knowledge of user logic: lifecycle order and rejected transitions, configure and
query round trip of every read-write property, rejection of read-only and wrong-size configure,
every provides-port handler accepting a zero and a maximum-size message, codec round trips with
truncated and oversize input rejected, and, in a strict build, zero heap violations. A user-owned
`test_<C>.c` uses the generated harness (inject a message on a provides port, fire a timer at a
chosen time, read what was sent on each uses port, get and set properties) for behavioural tests.

### FPGA (`gen/fpga/`)

| Path | Content |
|---|---|
| `rtl/<C>_regs_pkg.sv`, `rtl/<C>_regs.sv` | Register constants and the AXI4-Lite slave register block |
| `rtl/<C>_wrapper.sv` | Shell: register block, AXI4-Stream ports, instance of the user core |
| `rtl/<Model>_pl_top.sv` | Top level of the FPGA domain |
| `rtl/lib/*.sv`, `files.f` | Copies of the `hdl/` library used, and the source list |
| `include/wf_reg_io.h`, `include/<C>_regs.h` | Register I/O interface and offsets, masks, reset values, accessors for software |
| `<C>_regs.json`, `<C>_regs.md` | The register map, machine and human readable |
| `sim/…` | Verilator testbench per component; for host deployments the Verilated FPGA process |
| `vivado/create_project.tcl` | Vendor project script, untested |
| `user/<C>/<C>_core.sv` | User-owned core template |

Register block layout (32-bit registers, address width from the board pack):

| Offset | Register | Access | Content |
|---|---|---|---|
| `0x00` | ID | read-only | Constant derived from the component id |
| `0x04` | VERSION | read-only | Tool and model version constant |
| `0x08` | CONTROL | read-write | bit 0 enable, bit 1 soft reset |
| `0x0C` | STATUS | read-only | Driven by the core |
| `0x10` onwards | Properties | per property | One 32-bit register per property (two for 64-bit types), in model order; read-write properties are software-writable, read-only properties are driven by the core |

Writes honour byte strobes; an unmapped address answers SLVERR. Stream framing: one message is
one AXI4-Stream packet; the packet bytes are exactly the wire encoding of the message, without the
24-byte frame header, packed little-endian into TDATA beats with TKEEP marking valid bytes and
TLAST on the final beat. The Verilated bridge process strips the frame header on the way in and
adds one on the way out. Timing closure, clock-domain crossing sign-off and resource use are the
FPGA engineer's; no constraints are generated.

### SCA (`gen/sca/`) and docs (`gen/docs/`)

SCA: `<C>.spd.xml`, `<C>.scd.xml`, `<C>.prf.xml`, `<Model>.sad.xml`, `<Board>_<domain>.dcd.xml`,
`idl/`, `include/CF/`, `components/<C>/<C>_sca.hpp/.cpp`, `sca_mapping.md`, `traceability.csv`,
`README.md`. Nothing is emitted when `standard.name` is `native`. Docs: `architecture.md`,
`interfaces.md`, `memory.md`, `README.md`. Details are in 09.

## 10. Sequences

### Start-up of one process

```mermaid
sequenceDiagram
  participant M as main (platform)
  participant W as wf_main (generated)
  participant A as wf_app
  participant C as components
  M->>W: wf_main(argc, argv)
  W->>W: wf_runtime_init, parse arguments
  W->>W: static wiring: pools, contexts, timers, connections, ingresses
  W->>W: transports: start with retry until the peer is ready (bounded)
  W->>A: wf_app_initialize
  A->>C: initialize, in start order
  W->>A: configure properties (model values, then --set)
  W->>W: wf_heap_freeze
  W->>A: wf_app_start
  A->>C: start, in start order
  W->>A: wf_app_wait(duration)
```

### One message across a process boundary

```mermaid
sequenceDiagram
  participant S as sender hook
  participant Cn as wf_conn (REMOTE)
  participant T as transport (shm_ring)
  participant I as wf_ingress
  participant X as receiver context
  S->>Cn: loan → block
  S->>Cn: fill in place, commit
  Cn->>Cn: frame = 24-byte header + encode(msg)
  Cn->>T: try_send(frame)
  Cn->>Cn: release block; count sent or keep pending when the ring is full
  Note over I: I/O context timer, every poll_us
  I->>T: try_recv(frame)
  I->>I: check type_hash32, length, sequence; decode into a pool block
  I->>X: post event (handler, instance, block)
  X->>X: hook runs, block released; latency against deadline counted
```

Inside a process the same `loan` and `commit` post the block itself to the receiving context
(`local_queue`) or call the handler in the sender's context (`direct`). No copy and no encoding.

### Shutdown

`wf_app_wait` returns on a stop request from a component, a termination signal or the duration.
`wf_app_stop` calls `stop` in reverse start order; contexts are stopped with a bounded drain and
joined; transports are stopped and released, the owner removing the shared resource;
`wf_app_release` calls `release_object` in reverse order; the result line is printed.

### Failure and rollback

| Failure | Behaviour |
|---|---|
| A component fails `initialize` | Those already initialised are released in reverse order; the process reports failed |
| A component fails `start` | Those already started are stopped in reverse order |
| A peer is not ready at start-up | The transport reports `WF_UNAVAILABLE`; start-up retries for a bounded time, then fails clearly |
| Queue or ring full | The connection's overflow policy applies and is counted; nothing grows |
| Type-hash mismatch or malformed frame | Counted (`version_mismatch`, `malformed`) and dropped |
| Sequence gap | Counted (`seq_gaps`) |
| Allocation in a strict context after freeze | Counted as a heap violation; the process exits non-zero |
| A process dies in a multi-process run | `wf run` times out, terminates the others, removes shared-memory objects and reports failure |

## 11. Evidence

v0.2 does not implement v0.1's evidence record, signing or release gate. What exists instead:
the manifest (what was generated from which model digest), the `WF_RESULT` report per run, the
pytest and CTest results, and the pack acceptance suite (`wf pack test`), which states the highest
qualification the evidence supports and flags a pack that claims more. A result is only a pass
when the test ran and passed; a skipped test is reported as skipped with its reason.
