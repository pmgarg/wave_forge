# Examples

Version 0.2 · 2026-12-16

Self-contained examples for reviewers. The files are copies; the repository paths are the
originals. If a copy and its original differ, the original is right.

> **Changes from v0.1**
> - `loopback.json` (schema 0.1.0, one target, plug-in reference with a zero digest) is replaced by
>   two v0.2 models: the reference waveform and a minimal two-component model.
> - `local_queue.plugin.json` has no v0.2 file. Transports are now offered by board packs and bound
>   per deployment; see the mapping table below.
> - New: the resolved plan (IR) for two deployments, so reviewers can see what the generators consume.

## Files

| File | Source | What it shows |
|---|---|---|
| `ref_waveform.model.json` | `examples/ref_waveform/model.json` | The reference waveform: `AppSource`, `MacScheduler`, `PhyLoopback`; messages `Pdu` (264 wire bytes) and `Burst` (266); four deployments (`host_linux`, `host_split`, `host_full`, `zcu102`) |
| `ref_waveform.host_linux.ir.json` | Output of `wf plan examples/ref_waveform/model.json --deployment host_linux` | Resolved plan: one process `apu_main`, four connections inside the process on `local_queue` |
| `ref_waveform.host_split.ir.json` | Output of `wf plan examples/ref_waveform/model.json --deployment host_split` | Resolved plan: `apu_main` (Linux) and `rpu_main` (FreeRTOS simulator), the MAC connections cross domains on `shm_ring` |
| `minimal.model.json` | Written for this package | Smallest useful model: `Producer` sends `Sample` (70 wire bytes) to `Sink` in one Linux process on board `host_sim` |

The IR files carry digests of the model and the board pack. They were produced by tool version
0.2.0 on 2026-12-16 and will differ if the model, the pack or the resolver changes.

## Check them yourself

From the repository root, after `pip install -e .`:

```
wf validate baseline/WaveForge-v0.2/examples/ref_waveform.model.json
wf validate baseline/WaveForge-v0.2/examples/minimal.model.json
wf plan     baseline/WaveForge-v0.2/examples/minimal.model.json --deployment host_linux
```

Results recorded when this package was written:

| Command | Result |
|---|---|
| `wf validate` on `minimal.model.json` | 0 errors, 0 warnings, 0 notes |
| `wf validate` on the reference model | 0 errors, 0 warnings, 5 notes (the `zcu102` pack and its transports are illustrative) |
| `wf plan` on `minimal.model.json`, `host_linux` | one process `apu_main`; connection `c_samples` is `intra_process` on `local_queue`; start order `producer`, `sink` |
| `wf generate ... --backends sca` on `minimal.model.json` | 23 files written by the SCA backend |

Building and running `minimal.model.json` needs user logic for `Producer` and `Sink`; none is
supplied here. The reference waveform has user logic in `examples/ref_waveform/user/`. See
`docs/status.md` in the repository for what has been built and run.

## From the v0.1 examples to v0.2

### `loopback.json`

| v0.1 element | v0.2 equivalent | Why it changed |
|---|---|---|
| `schema_version: "0.1.0"` | `schema_version: "0.2.0"` | New model schema, `schemas/model.schema.json` |
| `profile: "native"` | `standard: {name, version, profile}` | SCA is the first target; `native` remains as `standard.name` |
| `messages[]` with `fields` | Unchanged in shape | The wire format is the same idea: little endian, no padding, `u16` length before `bytes` |
| Ports typed by `message`, with `mode` and `required` | Ports typed by an `interface`; `interfaces[]` name a `push` style and a message | Interfaces are what SCA descriptors and IDL refer to |
| `targets[]` inside the model, each naming a pack with a digest | `deployments[]`, each naming a board pack by id; domains come from the pack | Architecture and deployment are separate, so one model has several deployments |
| `components[]` that are both definition and instance, each bound to a target | `components[]` are definitions with `implementations[]`; `assembly.instances[]` are instances; `deployments[].placements[]` choose the domain and implementation | One component can have a Linux, an RTOS and an FPGA implementation |
| `execution: "active"`, `stack_bytes`, `static_bytes` on the component | `contexts[]` (threads or tasks with priority and stack), `timers[]`, `handlers[]` per implementation | Threads and timers are modelled and generated |
| `connections[]` with `source`, `destination`, `plugin {id, version, sha256}`, `delivery`, `ordering` | `assembly.connections[]` with `from`, `to`, `class`, `queue_depth`, `overflow`, `deadline_us`; the transport is chosen in `deployments[].bindings[]` | The same connection can travel on different transports in different deployments |
| Three components `Producer`, `Transform`, `Loopback`, message `Sample` (262 wire bytes) | `minimal.model.json` keeps `Producer` and `Sample` in a two-component form; the reference waveform is the three-component loop | The reference waveform adds a timer-driven scheduler and properties, which the acceptance test needs |

### `local_queue.plugin.json`

v0.1 described each transport as a plug-in package with its own contract file. v0.2 has no
per-transport contract file yet. The same facts live in three places:

| v0.1 plug-in field | Where it is in v0.2 |
|---|---|
| `package {id, version, sha256}` | Transport id in the board pack link (`packs/boards/<board>.json`, `links[].transports[].id`). No per-transport version or digest; the IR carries the digest of the whole pack |
| `abi_version` | `WF_RUNTIME_ABI` and the `abi_version` field of the `wf_transport_v1` table in `runtime/include/wf/wf.h` |
| `qualification` | `links[].transports[].qualification` in the board pack, never higher than the pack's own |
| `target_pairs` | The pack link's two domains (`a`, `b`); a self link carries the in-process transports |
| `contexts`, `mode` | Not declared per transport. Delivery is always asynchronous into the receiving context, except `direct`, which calls the handler in the sender's context |
| `memory_profiles` | Not declared per transport. The runtime transports allocate nothing, so they are usable under every profile |
| `max_wire_bytes` | `max_payload_bytes` in the pack; checked against the message layout (rule `E-LINK-03`) |
| `max_queue_depth`, `overflow`, `ordering`, `delivery` | `queue_depth` and `overflow` are properties of the model connection; ordering is first in, first out; a message is delivered or counted as dropped according to the overflow policy |
| `ownership: "copy"` | Loan and commit: inside a process the block is handed over without a copy; across processes it is encoded into a frame |
| `state_bytes`, `state_alignment` | Sized by the generated assembly from the model; reported in the IR memory ledger |
| `config_schema` | `bindings[].config` in the deployment; free-form per transport in v0.2 |
| `evidence_refs` | Not in the pack. Evidence is the pack acceptance suite (`wf pack test`) |

What v0.1 had and v0.2 does not yet have: a separately versioned, digest-pinned transport package
with its own configuration schema. It returns when third-party transports are admitted; until
then every transport ships with the tool or with a board support package.
