# 06 — Transport contracts

Version 0.2 · 2026-12-16

**Purpose.** This document defines how a connection behaves regardless of what carries it, the
interface a transport implements, the frame format between processes and domains, the design of
each transport family in v0.2, how a board pack declares what it offers, and how a board support
package adds a transport. It follows the section structure of the v0.1 document and ends with a
mapping from the v0.1 transport contracts.

> **Changes from v0.1**
> - **Connection semantics moved up** into a `wf_conn` object above the transport. Bounds,
>   overflow policy, deadline and statistics are the same for every transport; a transport only
>   moves frames.
> - A **loan API** (loan, fill in place, commit) replaces copy-only sends. Inside a process no
>   byte is copied.
> - The transport interface keeps the v0.1 shape (`init`, `start`, `try_send`, `try_recv`,
>   `stop`, `release`, `stats`). **`poll` is removed** (polling is done by the ingress in an I/O
>   context) and the **stop deadline is removed** from the transport.
> - A **24-byte frame header** with type hash, sequence number and send time is defined; v0.1 left
>   framing to each plugin.
> - **Host plugin manifests are replaced by board-pack link entries.** A transport is offered per
>   pair of domains with the classes it may carry, a payload limit and a qualification.
> - **Link classes** (control, data, event) are new. RPMsg is offered for control and events only.
> - The v0.1 conformance-test contract becomes the **runtime transport tests** and the **pack
>   acceptance suite**; signed plugins and per-plugin config schemas are not built.

**Status.** The interface in `wf.h` exists. `shm_ring` and `unix_socket` are implemented in
`runtime/transports/` and under test with the rest of the runtime. The AXI4-Stream side exists as
generated RTL with a Verilator bridge. RPMsg, reserved-memory, AXI DMA and UIO implementations for
a real board are **not** implemented: the generator emits stubs that return `WF_UNAVAILABLE` and a
board support package supplies the real ones. See `docs/status.md`.

## 1. Where the transport sits

```mermaid
flowchart LR
  U[User hook] -->|loan / commit| C[wf_conn]
  C -->|DIRECT: call| H1[Handler, sender's context]
  C -->|LOCAL_QUEUE: post block| X[Receiver context]
  C -->|REMOTE: header + encode| T[wf_transport_v1]
  T -. shared memory, socket, AXI, RPMsg .-> T2[wf_transport_v1]
  T2 --> I[wf_ingress: check, decode]
  I -->|post block| X2[Receiver context]
```

There is no host-side plugin process and no dynamic loading. The compiler reads what a board
offers from its pack; the generator selects the runtime transport object by name; everything is
linked statically.

| Binding in the model | Scope | Runtime realisation |
|---|---|---|
| `direct` | same process | `WF_CONN_DIRECT`: the handler runs in the sender's context, synchronously |
| `local_queue` | same process | `WF_CONN_LOCAL_QUEUE`: the block is posted to the receiving context |
| `shm_ring`, `unix_socket`, `rpmsg`, `axi_stream`, `axi_lite` | across processes or domains | `WF_CONN_REMOTE` + a `wf_transport_v1` + a `wf_ingress` on the far side |

## 2. Connection semantics, independent of the transport

A connection is declared in the assembly with `class`, `queue_depth`, `overflow` and an optional
`deadline_us`. These do not change when a deployment changes the transport.

**Bounded.** Messages loaned and not yet handled never exceed `queue_depth`. Storage is a fixed
pool of `queue_depth` blocks sized for the C struct of the message.

**Loan API.**

| Call | Meaning |
|---|---|
| `loan(&msg)` | Get a block. `WF_FULL` when `queue_depth` blocks are outstanding and the policy is `return_full` |
| `commit(msg)` | Hand the filled block to the runtime. Ownership passes; the sender must not touch it again |
| `cancel(msg)` | Give an unused loan back |
| `send(&msg)` | Convenience: loan, copy, commit |

The receiver's handler gets a pointer that is valid only for the duration of the call.

**Overflow policies.**

| Policy | At the bound | Returned / counted |
|---|---|---|
| `return_full` | The new message is refused; the sender decides | `WF_FULL`; `full` |
| `drop_new` | The new message is accepted and discarded | `WF_DROPPED`; `dropped` |
| `drop_oldest` | The oldest undelivered message of this connection is discarded to make room | `WF_OK` for the new one; `dropped` |
| `keep_latest` | At most one undelivered message; a new one replaces it | `dropped` when one is replaced |

No policy lets a queue grow, and nothing is dropped unless the model says so. The exact return
values per policy are documented with the runtime (`runtime/README.md`).

**Deadline.** With `deadline_us` set, the time from commit to handler entry is measured and late
deliveries are counted in `deadline_miss`. Across processes the send time travels in the frame
header. A miss is counted, not prevented: the message is still delivered.

**Statistics.** Per connection: `sent`, `delivered`, `full`, `dropped`, `deadline_miss`, `errors`,
`high_water`. Per ingress: `received`, `delivered`, `malformed`, `version_mismatch`, `dropped`,
`deadline_miss`, `seq_gaps`. They appear in the process result line.

**Classes.** `control` (configuration and commands), `data` (the traffic path) and `event`
(asynchronous notifications). A board pack states which classes each transport may carry on a
link, and the compiler refuses a binding outside that set.

## 3. The transport interface

```c
typedef struct {
    const char *endpoint;       /* link name, unique per connection */
    uint32_t max_frame_bytes;   /* 24 + maximum encoded message */
    uint32_t queue_depth;
    bool sender;                /* this end sends */
    bool owner;                 /* this end creates and destroys the underlying resource */
    const void *plugin_config;  /* transport-specific, may be NULL */
} wf_transport_config;

typedef struct {
    uint32_t abi_version;
    const char *name;
    size_t state_bytes;         /* <= WF_TRANSPORT_STATE_MAX_BYTES (512) */
    wf_status (*init)(void *state, const wf_transport_config *cfg);
    wf_status (*start)(void *state);
    wf_status (*try_send)(void *state, const uint8_t *frame, size_t len);
    wf_status (*try_recv)(void *state, uint8_t *frame, size_t cap, size_t *len);
    wf_status (*stop)(void *state);
    wf_status (*release)(void *state);
    wf_status (*stats)(const void *state, wf_transport_stats *out);
} wf_transport_v1;
```

| Operation | Semantics |
|---|---|
| `init` | Receives caller-provided state storage (a `wf_transport_state`, 512 bytes, 16-byte aligned) and the configuration. Checks bounds. The owner creates the underlying resource. No allocation |
| `start` | Establishes readiness with the peer. Returns `WF_UNAVAILABLE` until the peer is attached and both agree; `WF_VERSION` on a format or ABI mismatch. Start-up code retries for a bounded time (`wf_transport_wait_ready`) |
| `try_send` | Nonblocking. `WF_OK` means the frame was accepted, not that it was handled. `WF_FULL` and `WF_UNAVAILABLE` consume nothing |
| `try_recv` | Nonblocking. Writes one whole frame into the caller's buffer and its length; `WF_EMPTY` when there is none; `WF_TOO_SMALL` when the buffer cannot hold it |
| `stop` | Closes admission on this end |
| `release` | Gives up the resource; the owner destroys it. The state storage itself is static and is not freed |
| `stats` | A bounded snapshot: `sent`, `received`, `full`, `malformed`, `unavailable`, `resets`, `high_water` |

Rules for every implementation: no blocking system call and no allocation in `try_send` and
`try_recv`; one frame per call, message boundaries preserved; frames are opaque bytes to the
transport; one sender and one receiver per link; state lives entirely in the caller's storage.
A transport never calls back into user code.

One direction per link: a model connection is one-way, so a transport instance has one sending end
and one receiving end. The sending end is the owner. The endpoint name is
`<model_id>.<connection_id>`, and the value of the environment variable `WF_RUN_ID` is appended so
parallel runs do not collide.

## 4. Frame format

Between processes and domains each message travels in a frame:

| Offset | Size | Field | Meaning |
|---|---|---|---|
| 0 | 4 | `type_hash32` | First 32 bits of the message type hash; the receiver compares it with its own |
| 4 | 4 | `seq` | Per-connection sequence number; gaps are counted |
| 8 | 4 | `payload_len` | Length of the encoded message that follows |
| 12 | 4 | `flags` | 0 in v0.2 |
| 16 | 8 | `send_time_us` | Sender's monotonic clock at commit, for the deadline check |
| 24 | `payload_len` | payload | The message in the wire encoding of 05 section 2 |

All fields are little endian. The receiver drops and counts a frame whose hash differs
(`version_mismatch`), whose length is out of bounds or whose payload fails to decode
(`malformed`). The deadline check assumes both ends share a clock, which holds on one host and on
one SoC with a common time base; across unsynchronised clocks it is not meaningful and should be
left unset.

On an AXI4-Stream link the frame header is **not** sent: one message is one packet and the packet
bytes are the payload only. The CPU-side endpoint adds and removes the header.

## 5. Transport families in v0.2

| Family | Between | Classes | Status in v0.2 |
|---|---|---|---|
| `direct` | same process | all | Implemented as a connection kind |
| `local_queue` | same process | all | Implemented as a connection kind |
| `shm_ring` | Linux↔Linux, Linux↔RTOS | all | Implemented for POSIX shared memory (host). Reserved-memory variant for a board: not implemented |
| `unix_socket` | Linux↔Linux | control, event | Implemented, Linux only |
| `rpmsg` | Linux↔RTOS | control, event | Declared in the `zcu102` pack; not implemented |
| `axi_stream` | CPU↔FPGA, FPGA↔FPGA | data, event | RTL shell generated; host bridge through Verilator; AXI DMA on a board: not implemented |
| `axi_lite` | CPU↔FPGA | control | Register block generated; used for properties. See the note below |

Not in v0.2: TCP and UDP, custom signed plugins.

### `shm_ring`

A single-producer single-consumer ring of fixed-size slots in a shared region.

- **Region.** On the host a named POSIX shared-memory object; on a board a reserved memory region
  from the pack with an inter-processor interrupt as an optional doorbell.
- **Header.** A magic number, a layout ABI and the runtime ABI, the geometry (slot size, slot
  count as a power of two, depth, maximum frame size), the direction, and an **epoch** chosen by
  the owner at creation. The magic is written last, so a peer never attaches to a half-built
  region.
- **Indices.** `head` is written only by the producer and `tail` only by the consumer; each sits
  on its own cache line; C11 atomics with acquire/release ordering.
- **Data path.** Two atomic operations and a copy of the frame into or out of a slot. No system
  call, no lock, no waiting. The receiver polls. This is what lets a FreeRTOS task use it.
- **Ownership.** The sending end creates the region in `init` and removes it in `release`. A
  stale region left by an earlier run is removed before creation.
- **Peer not ready.** `start`, `try_send` and `try_recv` return `WF_UNAVAILABLE` until the peer
  has attached to the current epoch.
- **Stale or restarted peer.** A peer mapped to a region whose owner has closed or replaced it
  detects the epoch change, detaches and attaches to the new one; this is counted in `resets`.
- **Mismatch.** A different layout ABI, runtime ABI or geometry gives `WF_VERSION`.
- **Full.** `try_send` returns `WF_FULL`; the connection's overflow policy decides what follows.

On real hardware two more things are needed that the host cannot show: the cache policy of the
region (the pack records it) and memory barriers suited to two different cores. These are part of
the board support package and its evidence, not of the generic ring.

### `unix_socket`

A `SOCK_SEQPACKET` socket, nonblocking, one frame per packet. Abstract namespace by default; a
directory can be given through `wf_unix_socket_config`. Kernel buffering is outside the runtime's
memory claim, so the packs offer it for control and events only.

### RPMsg

Offered by the `zcu102` pack between Linux and the RTOS for `control` and `event` links, with a
maximum payload of 496 bytes (the usual 512-byte buffer less the RPMsg header) and implementation
`openamp`. It is not offered for data: the payload limit is small and reported latency varies
from a few microseconds to well over a hundred, which is unsuitable for a traffic path. Binding a
data link to RPMsg is refused where the pack does not list the class and warned about otherwise.
The implementation itself (resource table, channel naming, the OpenAMP glue) is board support
work and is not part of v0.2.

### AXI4-Stream

One message is one packet. The packet bytes are exactly the wire encoding of the message, packed
little-endian into TDATA beats of the width the pack gives (`axi_stream_data_bits`, 32 in both
packs), with TKEEP marking the valid bytes of the last beat and TLAST on the final beat. Standard
TVALID/TREADY flow control applies in both directions. Because software and RTL use the same
encoding and the same model, both sides agree by construction.

On `host_sim` the implementation is `verilated_bridge`: a process holding the Verilated RTL
attaches to the CPU side's shared-memory rings, strips the frame header and drives the payload
onto the stream; in the other direction it collects a packet up to TLAST, adds a header and
sends it, applying backpressure to the RTL when the ring is full. On `zcu102` the implementation
is named `axi_dma` and is not built.

### AXI4-Lite

Each FPGA component gets an AXI4-Lite slave register block: ID, VERSION, CONTROL and STATUS at
offsets `0x00` to `0x0C`, then one or two 32-bit registers per property from `0x10`. Software
reaches it through a generated C header written against a small `read32`/`write32` interface, so
the same header serves the Verilator bridge, Linux UIO and bare memory-mapped access.

Note: the packs list `axi_lite` as a transport for `control` links and the compiler accepts such a
binding, but v0.2 defines AXI4-Lite only as the register path for properties. Carrying a push
message over registers has no defined mapping yet. Use `axi_stream` for messages to and from an
FPGA component.

## 6. How a board declares transports

A board pack lists, for each pair of domains (including a domain with itself), the transports
available:

```json
{ "a": "apu", "b": "rpu",
  "transports": [
    { "id": "rpmsg", "classes": ["control", "event"], "qualification": "illustrative",
      "max_payload_bytes": 496, "implementation": "openamp", "scope": "any" },
    { "id": "shm_ring", "classes": ["data", "control", "event"], "qualification": "illustrative",
      "max_payload_bytes": 4096, "implementation": "reserved_ddr_ipi", "scope": "any" } ] }
```

| Field | Meaning |
|---|---|
| `id` | One of the seven transport families |
| `classes` | Link classes it may carry on this link |
| `qualification` | `illustrative`, `experimental` or `qualified`; not higher than the pack's |
| `max_payload_bytes` | Largest encoded message; the compiler compares each message's maximum wire size with it |
| `implementation` | Name of the runtime implementation the generator links: `posix_shm`, `verilated_bridge`, `openamp`, `reserved_ddr_ipi`, `axi_dma`, `uio`, `mmio` |
| `scope` | `same_process` for in-process transports, `any` otherwise |

Transports offered by the two packs:

| Link | `host_sim` (experimental) | `zcu102` (illustrative) |
|---|---|---|
| `apu`–`apu` | direct, local_queue, shm_ring (64 KiB), unix_socket (control, event) | the same |
| `rpu`–`rpu` | direct, local_queue | the same |
| `apu`–`rpu` | shm_ring (4096, `posix_shm`) | rpmsg (496, control and event, `openamp`); shm_ring (4096, `reserved_ddr_ipi`) |
| `apu`–`pl` | axi_lite (control), axi_stream (data, event), `verilated_bridge` | axi_lite (`uio`), axi_stream (`axi_dma`) |
| `rpu`–`pl` | axi_lite, axi_stream, `verilated_bridge` | axi_lite (`mmio`), axi_stream (`axi_dma`) |
| `pl`–`pl` | axi_stream | axi_stream |

**Qualification levels.**

| Level | Meaning | Evidence |
|---|---|---|
| `illustrative` | Structure only. Shows how the board would be described | None. Memory bases are null; nothing has run |
| `experimental` | Passes the acceptance suite in simulation or emulation | `wf pack test` on the reference waveform |
| `qualified` | Evidence from the hardware | Not reachable in v0.2 |

The compiler reports `I-QUAL-01` for an illustrative transport and `I-QUAL-02` for an illustrative
pack, so a user cannot generate for `zcu102` without being told.

## 7. Platform integration and adding a transport

A board support package adds a transport without changing the compiler or the runtime core:

1. Write a `const wf_transport_v1 wf_transport_<implementation>` that meets section 3, with its
   state inside 512 bytes of caller storage.
2. Name that implementation in the pack's link entry, with the classes it carries, its payload
   limit and an honest qualification.
3. Link it with the generated process. For a board whose pack names an implementation the runtime
   does not ship, the generator already declares
   `extern const wf_transport_v1 wf_transport_<implementation>` and emits a stub file,
   `gen/target_stubs/wf_target_transports.c`, whose functions return `WF_UNAVAILABLE`; the board
   support package replaces that file.
4. Run the transport tests and the pack acceptance suite, and raise the qualification only as far
   as the evidence goes.

The conditions v0.1 set for platform integration still hold and are the board support package's
to meet: memory regions, interrupts and DMA ownership come from the vendor's hardware export, not
from guesses; cache policy and barriers are tested on the target; Linux reaches hardware through
drivers such as UIO and the DMA framework, not through unrestricted `/dev/mem`; a missing board
fact is a null in the pack, never a made-up address.

## 8. Conformance tests

Every transport implementation is expected to pass: initialisation with invalid arguments; exact
maximum frame and maximum plus one; empty and full; order preserved; no silent overwrite; peer not
ready; peer restart and stale epoch; format or ABI mismatch; repeated start and stop; no allocator
call on the data path; two-process exchange of a large number of frames with content checks. The
ingress adds malformed frame, wrong type hash, truncated payload and sequence gap. These tests
exist for `shm_ring` and `unix_socket` in the runtime suite. A board-specific transport inherits
the list plus its own cases: reset of one core, lost doorbell, DMA completion and timeout.

Replacing a transport is allowed only if the connection's declared semantics are preserved; a
change in class, bound or overflow policy is a change to the architecture, made in the assembly.

## 9. Mapping of v0.1 transport contracts to v0.2

| v0.1 (`transport_api.h`, `transport.schema.json`) | v0.2 |
|---|---|
| `wf_t_status` | `wf_status` (same values 0..10; adds `WF_DROPPED`) |
| `wf_t_config {abi_version, max_wire_bytes, queue_depth, config_bytes, plugin_config}` | `wf_transport_config {endpoint, max_frame_bytes, queue_depth, sender, owner, plugin_config}` |
| `wf_transport_v1.struct_bytes`, `state_alignment` | Removed; state is at most 512 bytes, 16-byte aligned |
| `init(state, bytes, cfg)` | `init(state, cfg)` |
| `try_send`, `try_recv` (copy mode) | Unchanged in shape; they carry frames, and the copy happens only at a process boundary |
| `poll(max_work, work_done)` | Removed; `wf_ingress_poll(max_msgs, done)` in an I/O context |
| `stop(deadline_ticks)` | `stop()`; bounded drain is done by the context (`wf_context_stop(timeout_us)`) |
| `stats`: `sent, received, full, malformed, unavailable, timeouts, resets, high_water` | `sent, received, full, malformed, unavailable, resets, high_water`; timeouts and deadlines are counted by the connection |
| Manifest `target_pairs`, `contexts` | Pack `links[]` between domains |
| Manifest `max_wire_bytes`, `max_queue_depth` | `max_payload_bytes` per link transport; depth is a property of the connection |
| Manifest `delivery`, `ordering`, `overflow`, `ownership`, `notification` | Fixed by the connection contract (ordered, bounded, declared overflow policy, loan ownership, polled) rather than declared per plugin |
| Manifest `memory_profiles`, `state_bytes`, `state_alignment` | Runtime rule: no allocation, state in caller storage |
| Manifest `qualification`, `evidence_refs` | `qualification` per pack and per link transport; evidence from `wf pack test` |
| Manifest `config_schema` | `bindings[].config` object; no per-transport schema yet |
| Signed immutable plugin package | Not built |
| Future loan-based API | Implemented at the connection level |

Native transports are not SCA platform-specific transfer mechanisms. In the SCA output a
connection appears in the software assembly descriptor; how it travels is a WaveForge binding and
is stated as such.
