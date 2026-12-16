# 05 — Architecture metamodel

Version 0.2 · 2026-12-16

**Purpose.** This is the reference for the WaveForge v0.2 model: every element and field, its
type and constraints, its meaning, and the semantic rules that apply to it. It is derived from
`schemas/model.schema.json` (copied in `contracts/model.schema.json`) and from the rules in
`host/wf/resolve.py`. Excerpts come from the reference waveform, `contracts/ref_waveform.model.json`.
The section order follows the v0.1 metamodel document.

> **Changes from v0.1**
> - `component` is split into **component definition**, **implementation**, **instance** and
>   **placement**. v0.1 planned this as an extension (section 5 there); v0.2 implements it.
> - `targets` left the model. A deployment names a **board pack**, and the pack defines domains,
>   links, transports and memory regions.
> - **Interfaces** are a new element between ports and messages. A port is typed by an interface,
>   not directly by a message.
> - **Properties** and component **kind** (application, device, service) are new, for the SCA
>   mapping; `standard` replaces `profile`.
> - **Execution contexts** are explicit: several per implementation, with a handler binding from
>   port to context. v0.1 had one context per component.
> - Connections gain a **class** (control, data, event), two more overflow policies and an
>   optional **deadline**; the transport moved out of the connection into the deployment's
>   **bindings**.
> - Field types gain `f32`, `f64` and fixed `array`.
> - Several **deployments** live in one model.

**Status.** The schema and all rules in this document are implemented and tested.

## 1. Model design

JSON Schema Draft 2020-12 does structural validation; every object has
`additionalProperties: false`, so an unknown field is an error. The semantic validator handles
references, uniqueness, ranges and everything that depends on the board pack. The model holds no
generated content, no positions and no expressions.

```mermaid
erDiagram
  MODEL ||--o{ MESSAGE : defines
  MODEL ||--o{ INTERFACE : defines
  MODEL ||--o{ COMPONENT : defines
  MODEL ||--|| ASSEMBLY : has
  MODEL ||--o{ DEPLOYMENT : has
  INTERFACE }o--|| MESSAGE : carries
  COMPONENT ||--o{ PORT : exposes
  COMPONENT ||--o{ PROPERTY : has
  COMPONENT ||--|{ IMPLEMENTATION : "built as"
  PORT }o--|| INTERFACE : typed_by
  IMPLEMENTATION ||--o{ CONTEXT : runs_in
  IMPLEMENTATION ||--o{ TIMER : owns
  IMPLEMENTATION ||--o{ HANDLER : binds
  ASSEMBLY ||--|{ INSTANCE : contains
  ASSEMBLY ||--o{ CONNECTION : contains
  INSTANCE }o--|| COMPONENT : instance_of
  CONNECTION }o--|| PORT : from_uses
  CONNECTION }o--|| PORT : to_provides
  DEPLOYMENT }o--|| BOARD_PACK : targets
  DEPLOYMENT ||--|{ PLACEMENT : places
  DEPLOYMENT ||--o{ BINDING : binds
  PLACEMENT }o--|| INSTANCE : of
  PLACEMENT }o--|| IMPLEMENTATION : selects
  BINDING }o--|| CONNECTION : of
```

Identifiers match `^[A-Za-z][A-Za-z0-9_]{0,63}$`. They become C identifiers and file names, so
they are ASCII and case-sensitive. Versions are `major.minor.patch`.

### Top level

| Field | Type | Required | Meaning |
|---|---|---|---|
| `schema_version` | const `"0.2.0"` | yes | Model schema version |
| `id` | id | yes | Model id; prefix of endpoint names and generated file names |
| `description` | string ≤ 2000 | no | Free text |
| `standard` | object | yes | `name`: `sca` or `native` (required); `version`: string, e.g. `"4.1"`; `profile`: `lightweight`, `medium` or `full` |
| `messages` | array 1..4096 | yes | Section 2 |
| `interfaces` | array 1..4096 | yes | Section 2 |
| `components` | array 1..4096 | yes | Section 3 |
| `assembly` | object | yes | `instances` (1..4096) and `connections` (0..16384) |
| `deployments` | array 1..64 | yes | Section 4 |

`standard.name = "native"` switches the SCA backend off; nothing else changes. The `profile`
value is recorded and reported; v0.2 does not check a profile's rules.

## 2. Data types and version rules

### Message

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Also the C type name |
| `version` | semver | yes | Part of the type hash |
| `description` | string ≤ 500 | no | |
| `fields` | array 1..256 | yes | Ordered; the order is the wire order |

### Field

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Unique in the message |
| `type` | `u8 u16 u32 u64 i8 i16 i32 i64 bool f32 f64 bytes array` | yes | |
| `max_bytes` | 1..65535 | for `bytes`, forbidden otherwise | Upper bound of a byte string |
| `elem` | scalar type | for `array`, forbidden otherwise | Element type |
| `count` | 1..65535 | for `array`, forbidden otherwise | Fixed number of elements |

There are no pointers, strings, optional fields, nested structs or unbounded sequences. Every
message has a maximum size known at generation time; that is what makes static pools possible.

### Wire layout

Fields are encoded in order, little endian, with no padding.

| Type | Wire form | Maximum wire bytes | C mapping |
|---|---|---|---|
| `u8..u64`, `i8..i64` | natural width | 1, 2, 4, 8 | `uint8_t` … `int64_t` |
| `bool` | one byte, 0 or 1; anything else is malformed | 1 | `bool` |
| `f32`, `f64` | IEEE 754 | 4, 8 | `float`, `double` |
| `bytes` | `u16` length, then that many bytes; a length above `max_bytes` is malformed | 2 + `max_bytes` | `uint16_t f_len; uint8_t f[max_bytes];` |
| `array` | `count` elements, no length prefix | `count` × element width | `c_type f[count];` |

Decoders reject truncated input and trailing bytes. The wire size is not `sizeof` the C struct.

Worked example:

```json
{ "id": "Pdu", "version": "1.0.0",
  "fields": [ {"id": "seq", "type": "u32"},
              {"id": "dst", "type": "u16"},
              {"id": "payload", "type": "bytes", "max_bytes": 256} ] }
```

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 4 | `seq` | u32 LE |
| 4 | 2 | `dst` | u16 LE |
| 6 | 2 | `payload` length | u16 LE, 0..256 |
| 8 | 0..256 | `payload` bytes | |

Maximum wire size 264 bytes. `Burst {slot u32, seq u32, payload bytes(256)}` is 266. (The v0.1
example `sample_t` was 262: it had no `dst` field.)

### Type hash

`type_hash` is the SHA-256 of the canonical JSON of `{id, version, fields}` exactly as written in
the model; `type_hash32` is its first 32 bits. Descriptions are not hashed. The 32-bit value
travels in every cross-process frame header and both ends compare it, so a change to a field's
order, type, bound or to the message version is detected at run time as a version mismatch rather
than misread. For the reference model: `Pdu` 0xD09AA445, `Burst` 0xA11AADB1.

Any change to fields or version is a breaking change of the message. There is no compatibility
negotiation in v0.2: both ends are generated from one model.

### Interface

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | |
| `version` | semver | yes | Used in the SCA repository id |
| `style` | const `push` | yes | One-way delivery of one message type |
| `message` | id | yes | Must name a message (`E-REF-02`) |
| `description` | string ≤ 500 | no | |

Request/reply and sample streams with rate metadata are later styles; the enum has one value so a
new style is a schema change, not a silent reinterpretation.

## 3. Components, execution and memory

### Component definition

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Also the C prefix of the generated API |
| `kind` | `application`, `device`, `service` | yes | SCA component type; also start order: devices, then services, then applications |
| `description` | string ≤ 2000 | no | |
| `ports` | array 0..256 | yes | |
| `properties` | array 0..256 | yes | |
| `implementations` | array 1..16 | yes | At least one |

### Port

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Unique in the component |
| `direction` | `uses`, `provides` | yes | A uses port sends; a provides port receives |
| `interface` | id | yes | Must exist (`E-REF-03`) |
| `optional` | boolean | no | An optional uses port may stay unconnected |

Rules: a connection goes from a uses port to a provides port (`E-PORT-01`) of the same interface
(`E-PORT-02`); a uses port has at most one connection (`E-PORT-03`), so fan-out is an explicit
component; a required uses port must be connected (`E-PORT-04`); a provides port may have several
senders, and one with none is a warning (`W-PORT-01`).

### Property

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | |
| `type` | scalar type | yes | |
| `default` | number or boolean | yes | Must fit the type (`E-PROP-01`) |
| `access` | `readwrite`, `readonly` | yes | Read-write: configured from outside. Read-only: a status value the component sets |
| `description` | string ≤ 500 | no | |

In software a property has a getter; a read-only one also has a setter for the component's own
use. In an FPGA implementation a read-write property is a software-writable register and a
read-only property is a status register driven by the core.

### Implementation

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | e.g. `linux_c`, `rtos_c`, `fpga_sv` |
| `target_kind` | `linux`, `rtos`, `fpga` | yes | Must equal the kind of the domain it is placed on (`E-DEP-04`) |
| `language` | `c`, `cpp`, `sv` | yes | `sv` exactly with `fpga` (`E-EXEC-05`) |
| `memory_profile` | `STATIC_ONLY`, `NO_HEAP`, `INIT_ONLY`, `MANAGED` | yes | See 07 |
| `contexts` | array 0..64 | no | Threads (Linux) or tasks (RTOS) |
| `timers` | array 0..64 | no | |
| `handlers` | array 0..256 | no | Which context handles which provides port |

Context: `id`; `priority` 0..99, higher runs first, mapped per OS; `stack_bytes` 1024..16 MiB;
`affinity`, optional list of CPU ids.

Timer: `id`; `period_us` 1..10⁹; `overrun` `skip` or `coalesce`; `context`, which must exist
(`E-EXEC-01`).

Handler: `port`, which must be a provides port with exactly one handler (`E-EXEC-02`); `context`,
which must exist (`E-EXEC-01`).

Rules: a software implementation has at least one context (`E-EXEC-06`) and a handler for every
provides port (`E-EXEC-03`); an FPGA implementation has no contexts, timers or handlers
(`E-EXEC-04`), because it is clocked logic.

Everything that runs in one context is serialised. A component whose ports and timers share a
context needs no lock around its state; one that spreads them over several contexts is choosing
concurrency and must protect shared state itself.

```json
{ "id": "MacScheduler", "kind": "application",
  "ports": [ {"id": "from_app", "direction": "provides", "interface": "PduPush"},
             {"id": "to_phy",   "direction": "uses",     "interface": "BurstPush"},
             {"id": "from_phy", "direction": "provides", "interface": "BurstPush"},
             {"id": "to_app",   "direction": "uses",     "interface": "PduPush"} ],
  "properties": [ {"id": "slot_budget", "type": "u32", "default": 4, "access": "readwrite"},
                  {"id": "slots",       "type": "u32", "default": 0, "access": "readonly"} ],
  "implementations": [
    { "id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
      "contexts": [ {"id": "sched", "priority": 50, "stack_bytes": 65536} ],
      "timers":   [ {"id": "slot", "period_us": 500, "overrun": "coalesce", "context": "sched"} ],
      "handlers": [ {"port": "from_app", "context": "sched"},
                    {"port": "from_phy", "context": "sched"} ] },
    { "id": "rtos_c", "target_kind": "rtos", "language": "c", "memory_profile": "NO_HEAP", "…": "…" } ] }
```

(The excerpt is abridged; the exact values are in `contracts/ref_waveform.model.json`.)

### Instance

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Unique in the assembly |
| `component` | id | yes | Must exist (`E-REF-04`) |
| `properties` | object, ≤ 256 entries | no | Overrides by property id; must exist and be read-write (`E-PROP-02`) and fit the type (`E-PROP-01`) |

Two instances of one component share generated code and each has its own static instance object.

### Connection

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | Also the endpoint name suffix |
| `from` | `instance.port` | yes | A uses port (`E-REF-05`, `E-PORT-01`) |
| `to` | `instance.port` | yes | A provides port |
| `class` | `control`, `data`, `event` | yes | What the link carries; a transport on a board states which classes it may carry |
| `queue_depth` | 1..65535 | yes | Bound on messages loaned and not yet handled |
| `overflow` | `return_full`, `drop_new`, `drop_oldest`, `keep_latest` | yes | What happens at the bound; see 06 |
| `deadline_us` | 1..10⁹ | no | Commit-to-handler latency bound; late deliveries are counted |

Class, depth, overflow policy and deadline are properties of the connection and do not change when
the deployment changes its transport.

## 4. Deployments

| Field | Type | Required | Meaning |
|---|---|---|---|
| `id` | id | yes | |
| `description` | string ≤ 2000 | no | |
| `board` | id | yes | A board pack id (`E-PACK-01`) |
| `placements` | array 1..4096 | yes | One per instance (`E-DEP-02`) |
| `bindings` | array 0..16384 | yes | One per connection (`E-DEP-05`) |

Placement: `instance`; `domain`, which the board must have (`E-DEP-03`); `implementation`, which
the component must have and whose target kind must equal the domain's kind (`E-DEP-04`);
`process`, optional. Instances with the same process id share an executable; a process cannot span
domains (`E-DEP-06`). Without `process` the default is `<domain>_main`, and for an FPGA domain
`<domain>_sim` (Verilated) or `<domain>_top`.

Binding: `connection`; `transport`, one of `direct`, `local_queue`, `shm_ring`, `unix_socket`,
`rpmsg`, `axi_lite`, `axi_stream`; `config`, an object of transport-specific settings (for example
`poll_us`).

Rules against the board pack: the link between the two domains must offer the transport and the
transport must carry the connection's class (`E-LINK-01`); in-process transports only inside one
process, cross-process transports only across, AXI transports exactly when an endpoint is on the
FPGA (`E-LINK-02`); the message must fit the transport's payload limit (`E-LINK-03`); RPMsg on a
data link is a warning (`W-LINK-01`); an illustrative transport or pack is noted (`I-QUAL-01`,
`I-QUAL-02`).

```json
{ "id": "host_split", "board": "host_sim",
  "placements": [ {"instance": "app", "domain": "apu", "implementation": "linux_c"},
                  {"instance": "mac", "domain": "rpu", "implementation": "rtos_c"},
                  {"instance": "phy", "domain": "apu", "implementation": "linux_c"} ],
  "bindings":   [ {"connection": "c_app_mac", "transport": "shm_ring"},
                  {"connection": "c_mac_phy", "transport": "shm_ring"},
                  {"connection": "c_phy_mac", "transport": "shm_ring"},
                  {"connection": "c_mac_app", "transport": "shm_ring"} ] }
```

Changing `mac` from `rpu`/`rtos_c` to `apu`/`linux_c` and the four transports to `local_queue`
gives `host_linux`. No other part of the model and no user file changes.

## 5. Semantic checks beyond JSON Schema

All checks are listed with their rule ids in 04 section 3. In summary: unique ids in every scope;
all references resolve; property values fit their types; execution rules per target kind;
connection direction, interface and cardinality; complete placement and binding; link, class,
scope and payload checks against the board pack. Arithmetic is on Python integers and cannot wrap.
The compiler computes each message's maximum wire size and a memory ledger per instance (stacks
plus inbound message pools; see 07).

Not checked in v0.2: memory-region overlap and address facts (the pack SDK validates packs
separately), stack sufficiency, schedulability, queue depth against rates (the agent layer's
deterministic analysers give hints on the last two), and SCA profile rules.

## 6. Mapping of v0.1 concepts to v0.2

| v0.1 (`contracts/system.schema.json`) | v0.2 | Note |
|---|---|---|
| `system` with `profile` | model with `standard {name, version, profile}` | SCA is a first-class value |
| `message`, `field` | `message`, `field` | Adds `f32`, `f64`, `array` |
| — | `interface` | New; ports are typed by interfaces |
| `target` (kind, pack ref) | board pack `domains[]` | Moved out of the model |
| `target.regions` | board pack `memory_regions[]` | Bases are null until imported |
| `component` (target ref, one context, ports, timers, stack, memory profile) | `component` definition + `implementation` + `instance` + `placement` | The main structural change |
| component execution type (`passive`, `active`, `event_loop`, `rtos_task`, `clocked`) | `contexts[]` + `handlers[]`; FPGA implementations are clocked | `passive` corresponds to a `direct` binding |
| `port` (message, kind, required) | `port` (interface, direction, optional) | |
| `timer` | `timer` inside an implementation, bound to a context | |
| `connection` with `plugin` ref, `queue_depth`, overflow | `connection` (class, depth, overflow, deadline) + deployment `binding` (transport, config) | Transport separated from the logical link |
| `plugin` manifest (`transport.schema.json`) | transport entries in board-pack `links[]` | See 06 |
| `static_bytes` budget per component | memory ledger computed by the compiler | Declared budget replaced by a computed estimate |
| Layout file | `<model>.layout.json` sidecar | Unchanged principle |
| Target kinds `host-linux`, `baremetal`, `rtos`, `fpga` | domain kinds `linux`, `rtos`, `fpga` | Bare metal is not in the v0.2 schema |
| Planned `SCAClaim` | `standard`, component `kind`, `properties` | Product boundary and evidence are documents, not model fields |
| Planned `HardwareResource`, `SecurityPolicy`, `ResolvedAllocation` | not in v0.2 | Board facts live in packs; the rest is future work |

## 7. Model evolution

`schema_version` is a constant, so a model written for another version is rejected rather than
half-understood. A new version comes with a migration that is pure and deterministic and keeps
ids stable. The model schema (0.2.0), the board-pack schema (0.1.0), the IR (0.2.0), the manifest
(0.1.0) and the runtime ABI (1) are versioned independently. No default is inserted silently for
queue depth, overflow policy, memory profile or priority: they are required fields.
