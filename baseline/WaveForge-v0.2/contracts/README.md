# Machine-readable contracts, v0.2

Version 0.2 · 2026-12-16

These files are copies taken from the repository so that the package can be reviewed on its own.
**The repository files are authoritative.** If a copy and its source differ, the source is right
and this package is out of date.

| File | Source in the repository | What it is |
|---|---|---|
| `model.schema.json` | `schemas/model.schema.json` | Model schema v0.2 (JSON Schema Draft 2020-12). Reference: 05 |
| `board-pack.schema.json` | `schemas/board-pack.schema.json` | Board-pack schema v0.1. Reference: 06 section 6 |
| `wf.h` | `runtime/include/wf/wf.h` | Runtime C11 API, ABI 1. Reference: 06 and 07 |
| `host_sim.json` | `packs/boards/host_sim.json` | Host simulation board pack (experimental) |
| `zcu102.json` | `packs/boards/zcu102.json` | ZCU102 board pack (illustrative; memory bases are null; nothing has run on hardware) |
| `tools.manifest.json` | `host/wf/agent/tools.manifest.json` | Pinned manifest of the agent layer's tools (name and hash of each tool definition). Reference: 08 |

The reference model is in `../examples/ref_waveform.model.json`.

## State of the copies

- `model.schema.json`, `board-pack.schema.json`, `host_sim.json` and `zcu102.json` are frozen
  inputs of v0.2 and are covered by the compiler tests.
- `wf.h`: existing signatures are frozen. The runtime work package may still **add** declarations
  and change the `*_OPAQUE_BYTES` sizes while the runtime is being completed. This copy already
  contains its additions so far (`wf_conn_flush`, `wf_conn_pending`, `wf_ingress_poll_handler`,
  `wf_transport_wait_ready`, `wf_unix_socket_config`, `wf_app_wait_reason`,
  `wf_lifecycle_state_str`, `WF_LOG_LINE_MAX`). Opaque sizes at the time of copying: pool 128,
  timer 128, context 1024, connection 640, ingress 640, transport state 512 bytes.
- `tools.manifest.json` was copied while the agent work package was still running (29 tools at
  the time). It is regenerated with `wf agent manifest --write`; treat this copy as a snapshot.

## SHA-256 of the copies

```
e467a359ee9849c4b23887057f1ee39ac2bd5b3ee304eb99b74f4eaeb6340b63  board-pack.schema.json
4156749818800206bb3b7bfe86655fb7c4df4c7e23ff21e5bfb216f357315a02  host_sim.json
a783b65fcfe1bc48e9ba14562ff3dbdc52af77da92ee7ca13e5d1108a8dff0a1  model.schema.json
5a98ea913f3cf3a49d4d406dd2e25047524e2b83a102853d734375b6fde42210  tools.manifest.json
1662e403287e4fd49dc6e6238dcd38deba9833ba02f77109927f12f13afc93ec  wf.h
fce8201dd53a1107476a2166330ac8598d5e26575ce4206a6f41e6cf9f9e177b  zcu102.json
```

To refresh: copy each source over its copy and update the hashes with `sha256sum`.

## What replaced the v0.1 contracts

| v0.1 file | v0.2 |
|---|---|
| `system.schema.json` | `model.schema.json` (mapping in 05 section 6) |
| `transport.schema.json` | The `links[].transports[]` part of `board-pack.schema.json` (mapping in 06 section 9) |
| `transport_api.h` | The transport section of `wf.h` |
| `tools.json` (draft tool list) | `tools.manifest.json` (the implemented tools, pinned by hash) |
