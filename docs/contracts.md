# WaveForge v0.2: implementation contracts

This file is the agreement between the work packages. If you need a contract changed, do not change
it silently: write the request to `docs/contract-requests/<your-package>.md` (what, why, the exact
change) and, where you can, work with the contract as written.

## 1. Frozen inputs (owned by the integrator; read-only for work packages)

| Path | What |
|---|---|
| `schemas/model.schema.json` | Model schema v0.2 |
| `schemas/board-pack.schema.json` | Board pack schema v0.1 |
| `packs/boards/host_sim.json`, `packs/boards/zcu102.json` | Board packs |
| `examples/ref_waveform/model.json` | Reference waveform (three components, four deployments) |
| `host/wf/{model,resolve,diagnostics,artifacts,compiler,cli,paths}.py`, `host/wf/generators/__init__.py`, `host/wf/commands/__init__.py` | Compiler core |
| `runtime/include/wf/wf.h` | Runtime C API. The runtime package may change the `*_OPAQUE_BYTES` sizes and add declarations; it may not change or remove existing signatures |

Useful commands: `wf validate MODEL`, `wf plan MODEL --deployment D` (prints the IR), `wf packs`,
`wf deployments MODEL`. The tool is installed in editable mode (`pip install -e .` was run), so new
modules under `host/wf/` are picked up immediately.

## 2. Directory ownership

| Package | Owns (may create and edit) |
|---|---|
| R runtime | `runtime/**` except the frozen header rule above; `third_party/**` |
| K native generator | `host/wf/generators/native/**`, `host/wf/commands/{build,run,test}.py`, `host/wf/buildsys.py`, `examples/ref_waveform/user/**`, `tests/native/**` |
| F FPGA backend | `host/wf/generators/fpga/**`, `hdl/**`, `tests/fpga/**` |
| C SCA and docs backends | `host/wf/generators/sca/**`, `host/wf/generators/docs/**`, `tests/sca/**`, `tests/docs/**` |
| S studio | `studio/**`, `host/wf/service.py`, `host/wf/commands/studio.py`, `library/**`, `tests/studio/**` |
| M agent tools | `host/wf/agent/**`, `host/wf/commands/{mcp,agent}.py`, `tests/agent/**` |
| P pack SDK | `host/wf/packsdk.py`, `host/wf/commands/pack.py`, `tests/packs/**`, `docs/board-packs.md` |

Rules for every package:

- Do not edit files outside your directories. Do not run `git add`, `git commit` or `git push`; the
  integrator commits. Do not delete other packages' files.
- Put scratch builds under `/tmp/claude-0/s/343991668916/scratchpad/<package>/`, never in the repository.
- Python: 3.11+ compatible, standard library plus `jsonschema`, `jinja2`, `pytest` (and `mcp` for M,
  `cocotb` optional for F). No new third-party Python dependency without a contract request.
- Tests are `pytest` files under your `tests/<pkg>/` directory and must pass with
  `python3 -m pytest tests/<pkg> -q` from the repository root. A test that needs a tool that is
  missing must skip with a clear reason, not fail and not silently pass.
- Report honestly: what you built, what you ran and its result, what does not work yet.

## 3. The resolved IR

`wf plan MODEL --deployment D` prints it; `host/wf/resolve.py` is the definition. Top-level keys:

- `ir_version`, `tool_version`, `model_id`, `model_description`, `model_digest`, `pack_digest`, `ir_digest`
- `deployment`, `deployment_description`, `standard` (`{name, version, profile}`)
- `board`: `{id, name, soc_family, qualification, fpga, memory_regions}`
- `messages[]`: `{id, version, c_name, fields[], max_wire_bytes, fixed_size, struct_bytes_estimate, type_hash, type_hash32}`;
  each field is `{id, type, c_type, wire_max_bytes}` plus `max_bytes` (bytes) or `elem`, `count` (array)
- `interfaces[]`: `{id, version, style: "push", message}`
- `components[]` (definitions in use): `{id, kind, description, ports[], properties[] (with index)}`
- `domains[]`: the pack's domains plus `processes[]`
- `processes[]`: `{id, domain, kind, os, execution, instances[]}`. `execution` is `native_process`,
  `freertos_posix_sim`, `verilated_process` or `target`
- `instances[]`: `{id, component, kind, implementation, target_kind, language, memory_profile, domain, process,
  properties[] ({id, index, type, c_type, access, value}), ports[] ({id, direction, interface, message, optional, connections[]}),
  contexts[] ({id, priority, stack_bytes, affinity}), timers[] ({id, period_us, overrun, context}, optional mode and timebase: WINNF-TIME), handlers {port: context}}`
- `connections[]`: `{id, class, queue_depth, overflow, deadline_us, interface, message, scope,
  from {instance, port, domain, process}, to {instance, port, domain, process, context},
  transport {id, config, qualification, implementation, max_payload_bytes}}`. `scope` is
  `intra_process`, `inter_process` or `inter_domain`
- `start_order[]` (devices, then services, then applications), `memory_ledger[]`

Backends are pure functions of the IR: `def plan(ir: dict) -> list[wf.artifacts.Artifact]` in
`host/wf/generators/<name>/__init__.py`. Same IR, same bytes out. No timestamps, no host paths,
sorted iteration. Backends never write files.

## 4. Wire format

Fields are encoded in order, little endian, with no padding.

- Scalars: their natural width; `bool` is one byte 0 or 1 (anything else is malformed); `f32`/`f64` IEEE 754.
- `bytes`: `u16` length then that many bytes; a length above `max_bytes` is malformed.
- `array`: `count` elements of `elem`, no length prefix.
- `time` (WINNF-TIME2): 16 bytes, `i64 ns | u32 uncertainty_ns | u16 timebase | u16 flags`, the
  runtime's `wf_time`; a timebase id the runtime does not know is malformed.
- Decoders reject truncated input and trailing bytes.

Between processes and domains each message travels in a frame: a 24-byte header
(`u32 type_hash32 | u32 seq | u32 payload_len | u32 flags | u64 send_time_us`) followed by the encoded message.
With bit 31 of `flags` set, bits 0..9 carry the sub-microsecond rest (0..999 ns) of the send time
(WINNF-TIME2); receivers that predate it ignore `flags` (runtime/README.md, "Frame").

C mapping of a message `Pdu {seq u32, dst u16, payload bytes(256)}`:

```c
typedef struct { uint32_t seq; uint16_t dst; uint16_t payload_len; uint8_t payload[256]; } Pdu;
#define PDU_MAX_WIRE_BYTES 264u
#define PDU_TYPE_HASH32 0x........u
wf_status Pdu_encode(const void *msg, uint8_t *buf, size_t cap, size_t *len);   /* wf_encode_fn */
wf_status Pdu_decode(const uint8_t *buf, size_t len, void *msg);                /* wf_decode_fn */
```

A `bytes` field `f` becomes `uint16_t f_len; uint8_t f[max_bytes];`. An `array` field becomes `c_type f[count];`.

## 5. Output tree of `wf generate MODEL --deployment D --out OUT [--user-dir U]`

```
OUT/                              generated, disposable; never edited by hand
  wf-manifest.json                written by the core (hashes, ownership)
  gen/
    CMakeLists.txt                top-level build: one executable per software process
    common/                       message structs, codecs, model ids
    components/<Component>/       <Component>.h (hook and API declarations), <Component>_gen.c
    processes/<process>/          assembly.c (static objects and wiring), wf_main.c
    fpga/                         FPGA backend output (RTL wrappers, register maps, C register headers, sim)
    sca/                          SCA backend output (descriptors, traceability matrix)
    docs/                         docs backend output
U/                                user-owned; default <model dir>/user; created once, never overwritten
  <Component>/<Component>_state.h         user state struct
  <Component>/<Component>_<impl>.c        hook implementations for one implementation
```

Artifact paths are relative to OUT. User-owned artifacts have `ownership="user"` and a path
starting with `user/` (for example `user/MacScheduler/MacScheduler_linux_c.c`); the core maps
that prefix onto U. Everything else is `generated`.

## 6. Generated component API (C), the contract with user code

For component `MacScheduler` with provides port `from_app` (message `Pdu`), uses port `to_phy`
(message `Burst`), timer `slot`, read-write property `slot_budget` (u32) and read-only property `slots`:

```c
#include "wf/wf.h"
#include "Pdu.h"
#include "Burst.h"
#include "MacScheduler_state.h"       /* user file: typedef struct { ... } MacScheduler_state; */

typedef struct MacScheduler MacScheduler;              /* generated instance; embeds MacScheduler_state by value */
MacScheduler_state *MacScheduler_state_of(MacScheduler *self);
const char *MacScheduler_instance_id(const MacScheduler *self);

/* Hooks the user implements (U/MacScheduler/MacScheduler_<impl>.c). */
wf_status MacScheduler_on_initialize(MacScheduler *self);
wf_status MacScheduler_on_start(MacScheduler *self);
wf_status MacScheduler_on_stop(MacScheduler *self);
wf_status MacScheduler_on_release(MacScheduler *self);
wf_status MacScheduler_on_configure(MacScheduler *self, uint32_t prop_index);  /* after a property was set */
void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg);             /* one per provides port; msg valid during the call only */
void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us);          /* one per timer */

/* API generated for the user. */
wf_status MacScheduler_to_phy_loan(MacScheduler *self, Burst **msg);           /* one set per uses port */
wf_status MacScheduler_to_phy_commit(MacScheduler *self, Burst *msg);
wf_status MacScheduler_to_phy_cancel(MacScheduler *self, Burst *msg);
wf_status MacScheduler_to_phy_send(MacScheduler *self, const Burst *msg);
uint32_t MacScheduler_get_slot_budget(const MacScheduler *self);               /* one getter per property */
void MacScheduler_set_slots(MacScheduler *self, uint32_t value);               /* setter for read-only (status) properties */
void MacScheduler_request_stop(MacScheduler *self);                            /* ask the application manager to stop the assembly */

#define MACSCHEDULER_PROP_SLOT_BUDGET 0u                                       /* property indices */
#define MACSCHEDULER_PROP_SLOTS 1u
```

Handlers and timers run in the execution context the model assigns; the runtime serialises
everything that runs in one context. Hooks must not block, allocate or retain `msg`.

The transport `local_queue` keeps that rule for every model: the message is queued to the context
of the receiving port. The transport `direct` calls the receiving handler from the sender's thread,
inside the sender's send, so the resolver accepts a `direct` binding only when the rule still
holds (`E-LINK-04`): the implementation of the receiving instance has no timers, every connection
into the receiving instance is bound to `direct`, and all of them come from one sending instance
whose implementation has exactly one execution context. Direct connections must not form a cycle
(`E-LINK-05`): a handler would run nested inside a send of its own instance, with the buffers of
that send still on loan. Everything else is bound to `local_queue`.

Ids become C, CMake and IDL names. The resolver refuses ids that differ only in case where
generated names collide (`E-NAME-01`; `W-NAME-01` where the code still builds), reserved words of
C and C++ (`E-NAME-02`), the prefixes `wf_` and `wfgen_` (`E-NAME-03`), and ids whose derived names
collide: inside one component or message (`E-NAME-04`), between components, messages and
interfaces (`E-NAME-05`), a process id equal to a fixed build target (`E-NAME-06`) and generated
variables of one process (`E-NAME-07`). Each diagnostic has the path of the element to rename.
Property values that are not finite or do not fit `f32`/`f64` are `E-VALUE-01`/`E-VALUE-02`. The
rules are in `host/wf/rules_names.py` and `host/wf/rules_deploy.py`, which also holds the limits of
the FPGA backend (`E-FPGA-01` to `E-FPGA-04`).
The generated code implements `wf_component_ops` for each instance (initialize, configure, query,
start, stop, release_object, run_test) by calling the hooks, and registers the instance with the
application manager (`wf_app`) in `start_order`.

Read-write properties are set through `configure` (from the model's instance values at start-up
and later through `wf_app_configure`); read-only properties are status values the component sets.

### 6.1 Property kinds and the string, struct and sequence types

Model (schema `$defs/property`): `type` is a scalar, `string` (`max_length` 1..255), `struct`
(`fields[]`, each a scalar or a string) or `sequence` (`elem` scalar, `max_count` 1..256).
Optional `kinds` (any of `configure`, `query`, `allocation`, `execparam`, `factoryparam`, `test`,
`event`; default `configure` + `query` for read-write, `query` for read-only), `units` and `range`
(`{min?, max?}`, numeric scalars and sequence elements). String values are printable ASCII without
`"`, `$`, `<`, `\`, `/*`, `*/`. Rules: `E-PROP-01` value does not fit the type, `E-PROP-03`
declaration keys do not fit the type, `E-PROP-04` value outside `range`, `E-PROP-05` `allocation`
on a non-integer or `configure` on a read-only property, `E-PROP-06` non-scalar property on a
component with an FPGA implementation.

IR, additions only (a scalar property keeps the keys it had): every property has `kinds` (sorted)
and `storage_bytes`, plus `units` / `range` when given. string: `c_type` `"char"`, `max_length`.
sequence: `c_type` `<Component>_<prop>_t`, `elem`, `elem_c_type`, `max_count`, `items_offset`.
struct: `c_type` `<Component>_<prop>_t`, `fields[]` of `{id, type, c_type, default, offset,
storage_bytes}` (+ `max_length` for strings). `default` and the instance `value` have the shape
of the type: a string, a list, or an object with every field.

Generated C (the value of a property is one fixed block of `storage_bytes`; no heap):

```c
#define MODEM_WAVEFORM_NAME_MAX_LENGTH 31u                      /* string: char[32], NUL terminated */
typedef struct { uint16_t preamble_len; uint32_t sync_word; bool crc; } Modem_framing_t;   /* struct */
#define MODEM_HOP_SET_MAX_COUNT 8u
typedef struct { uint32_t count; uint32_t items[8]; } Modem_hop_set_t;                      /* sequence */

void Modem_get_waveform_name(const Modem *self, char *out);     /* copies the whole value out */
void Modem_get_framing(const Modem *self, Modem_framing_t *out);
void Modem_get_hop_set(const Modem *self, Modem_hop_set_t *out);
void Modem_set_status_text(Modem *self, const char *text);      /* setters for read-only properties */
```

`configure` validates first and publishes last (this replaces "after a property was set" in the
hook comment of section 6): it copies the candidate, checks it (size, kind, terminator, `count`,
`range`, bool bytes), then asks `on_configure(self, prop_index)`. Inside that call, and only with
the `self` the hook was given (valid during the call only), the getter of that property returns
the candidate; every other context still reads the previous value. The value is published only
when the hook returns `WF_OK`; a refused value was never visible to anyone else. Publication:
scalar properties with one atomic store; string, struct and sequence properties by writing the
spare one of two copies and switching an atomic version, so a reader in another context gets the
old or the new value, never a mix (getters copy the whole value out). One `configure` runs per
instance at a time; a second caller gets `WF_STATE`.
`wf_property_desc` carries `.kinds` and, for sequences, `.max_count`. `--set` and the
`WF_RESULT` line use JSON forms: `"text"` (or plain text), `[1, 2]`, `{"field": value}` (fields
left out keep their value). An `allocation` property is an ordinary integer property whose value
is the total that `wf_app_allocate_capacity` hands out.

Each process also emits the `wf_connection` table (`wf_assembly_app.connections`), so
`wf_app_connect` / `wf_app_disconnect` work by model connection id; `wf run OUT
--cycle-connection <id>` disconnects and reconnects one connection of the running deployment and
checks that sends are refused, counted and resume. `wf run OUT --cycle-component <instance>` stops
and starts one instance of the running deployment three times through `wf_app_component_stop` /
`_start` and checks that none of its handlers or timer hooks runs while it is stopped (the
generated trampolines pass a per-instance stop gate; refused calls are reported per instance as
`refused_while_stopped` and `timer_calls_skipped`) and that a stop refused by `on_stop` leaves it
running. Details: `docs/contract-requests/sca-completion.md`.

## 7. Process contract

Each software process in the IR becomes one executable `wf_<process>` (for example `wf_apu_main`).

- Entry: generated `int wf_main(int argc, char **argv)`; the platform library supplies `main`.
- Arguments: `--duration-ms N` (stop after N ms; default 0 = until a component requests stop or SIGTERM),
  `--set <instance>.<property>=<value>` (override a read-write property before start), `--quiet`.
- Environment: `WF_RUN_ID` (string, default `"0"`) is appended to every cross-process endpoint name
  so parallel test runs do not collide.
- Sequence: `wf_runtime_init` -> static wiring -> `wf_app_initialize` -> configure properties ->
  `wf_heap_freeze` -> `wf_app_start` -> `wf_app_wait` -> `wf_app_stop` -> `wf_app_release` -> print result.
- Result: exactly one line on stdout starting with `WF_RESULT ` followed by a JSON object:
  `{"process": "...", "status": "ok"|"failed", "heap_guard": bool, "heap_violations": n, "heap_allocs": n,
  "result": "ok"|"failed"|"none", "result_reason"?: "...",
  "instances": {id: {"state": "...", "refused_while_stopped": n, "timer_calls_skipped": n, "properties": {id: value}}},
  "connections": {id: {sent, delivered, full, dropped, deadline_miss}},
  "contexts": {name: {dispatched, queue_high_water, timer_overruns, sched, sched_as_requested}}}`.
  `result` / `result_reason` are the verdict components declared with `<Component>_report_result`
  (`wf_app_result`); a failed verdict makes `status` "failed". `heap_allocs` and `heap_violations`
  count what the heap guard sees: allocator calls of code linked into the executable, not calls
  inside shared libraries, `mmap` or `brk` (runtime/README.md, "Heap guard").
  `refused_while_stopped` / `timer_calls_skipped`: calls the stop gate of a stopped instance kept
  from its user code. `--cycle-connection` and `--cycle-component` add `connection_test` /
  `component_test`.
- Exit code 0 when status is ok and there are no heap violations in strict contexts, else 1.

Multi-process deployments are started by `wf run OUT`, which launches every process with one
`WF_RUN_ID`, waits for the process that hosts application components to exit (or a timeout), sends
SIGTERM to the others, and aggregates the `WF_RESULT` lines into one JSON report.

CLI owned by package K: `wf build OUT [--strict]`, `wf run OUT [--duration-ms N] [--json]`,
`wf test OUT`. `--strict` links the heap-guard wrappers.

## 8. Reference waveform acceptance (deployment `host_linux`)

`AppSource` sends `total_pdus` PDUs (payload filled from the sequence number), `MacScheduler` queues
them and releases at most `slot_budget` per slot tick as bursts, `PhyLoopback` returns each burst,
`MacScheduler` turns it back into a PDU for the application, and `AppSource` checks sequence and
content, counts `pdus_ok`, and requests stop when all have returned (or reports failure on a
timeout). Pass: `pdus_ok == total_pdus`, no drops, no heap violations, exit code 0.

## 9. Service API (package S) and agent tools (package M)

Both call the compiler through `wf.compiler` (`validate_model_file`, `compile_file`, `plan_ir`,
`generate`) and through the CLI for build and run. Neither re-implements validation.

## 10. Honesty rules for generated output

- Generated SCA descriptors and skeletons are "SCA-targeting". Nothing is labelled compliant,
  conformant or certified. The official SCA 4.1 DTDs and requirement list could not be downloaded
  in this environment; say so where it matters.
- The `zcu102` pack is illustrative. Nothing generated for it has run on hardware.
- Host simulation proves function, not timing.
