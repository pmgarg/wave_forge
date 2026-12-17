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
a994bf1287d9482434c7ede4cddd5fbc6074833b57fc30a3389ebca4694c85db  board-pack.schema.json
b0c41f62ece44916cdfeae77f7bdd9af53c75c04a2c6b4c78ebcc532855efcdf  host_sim.json
509e381ec387a4f5f266d744d7ebd5fe4a047bad09ddaa89117446ab35c3219a  model.schema.json
181d0f0b25cfa657e83c32a5bc268e6205facc4d914299a6df8165bebcbe8aae  tools.manifest.json
c3049c9b4b5356b9cc89e516cbb09b6d3c77bc90d3bcf8ac4ed67c6e7153975a  wf.h
c3915188cb3356b9dc8cf41755b87ebcb9c66a4ca1724a5259e0f907af7f1be5  zcu102.json
```

To refresh: copy each source over its copy and update the hashes with `sha256sum`.

## What replaced the v0.1 contracts

| v0.1 file | v0.2 |
|---|---|
| `system.schema.json` | `model.schema.json` (mapping in 05 section 6) |
| `transport.schema.json` | The `links[].transports[]` part of `board-pack.schema.json` (mapping in 06 section 9) |
| `transport_api.h` | The transport section of `wf.h` |
| `tools.json` (draft tool list) | `tools.manifest.json` (the implemented tools, pinned by hash) |
