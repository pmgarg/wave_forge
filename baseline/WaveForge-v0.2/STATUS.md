# WaveForge v0.2 status

Updated 16 December 2026, 15:50 UTC. This page says what exists, what was run and the result.
"Reported" means the result comes from the work package's own test run; "run at integration"
means it was repeated on the assembled repository.

## Works

| Item | Evidence | Result |
|---|---|---|
| Compiler core: schema, semantic rules, resolution, artifact writer | `python3 -m pytest tests/core -q`, run at integration | 34 passed |
| Reference waveform on Linux, one process (`host_linux`) | `wf generate`, `wf build --strict`, `wf run`, run at integration | 2000 of 2000 PDUs returned intact; no full, dropped or late messages on any of the four connections; heap violations 0; exit code 0 |
| Runtime, POSIX/Linux platform | Runtime unit tests, reported | 8 of 8 test executables pass |
| SCA backend: SPD, SCD, PRF, SAD, DCD, IDL, C++ base interfaces, component adapters | `python3 -m pytest tests/sca tests/docs -q`, reported | 181 passed, 4 skipped (official DTDs not available) |
| Documentation backend: architecture, interface control document, memory ledger | Included in the line above | |
| Board-pack SDK: list, show, validate, new, import, test; packs `zcu111` and `linux_fpga_generic` | `python3 -m pytest tests/packs -q`, reported | 184 passed, 1 skipped |

## In progress

| Item | State |
|---|---|
| Generated per-component tests and `wf test` | Being implemented |
| RTOS domain on the FreeRTOS simulator (`host_split`) | Runtime platform being implemented |
| FPGA domain in Verilator (`host_full`) | Backend being implemented |
| Studio | Being implemented |
| Agent layer: analysers, tool kernel, MCP server, assistant | Being implemented |

## Not done and not claimed

- Nothing has run on hardware. The `zcu102` and `zcu111` packs are illustrative.
- SCA output is SCA-targeting. It has not been validated against the official SCA 4.1 DTDs, IDL or
  requirement list, which were not reachable from the build environment. The four descriptors new
  in SCA 4.1 (platform deployment, application deployment, domain manager configuration, device
  package) are not generated.
- The hardware-export and device-tree importers have only been run on synthetic fixtures.
- C++ components and polymorphic memory resources are deferred; the v0.2 component API is C11.
- The first RTOS is FreeRTOS, because its simulator runs as a host process. Zephyr is a later port.
- Host simulation shows function, not timing.
