# WaveForge v0.2 status

Updated 16 December 2026, 16:10 UTC. This page says what exists, what was run and the result.
"Reported" means the result comes from the work package's own test run; "run at integration"
means it was repeated on the assembled repository.

## Works

| Item | Evidence | Result |
|---|---|---|
| Compiler core: schema, semantic rules, resolution, artifact writer | `python3 -m pytest tests/core -q`, run at integration | 34 passed |
| Reference waveform on Linux, one process (`host_linux`) | `wf test OUT --strict`, run at integration | PASS. 2000 of 2000 PDUs returned intact; no full, dropped or late messages; heap violations 0 |
| Generated component tests on Linux | Part of `wf test`, run at integration | 3 of 3 test programs pass: 36 tests (20 written for the reference components), 504 checks, heap violations 0 |
| Showcase script | `scripts/demo.sh`, run at integration | Exit code 0 |
| Linux + RTOS split (`host_split`): MAC as FreeRTOS tasks on the POSIX simulator, four shared-memory rings | `wf build --strict`, `wf run`, run at integration | 2000 of 2000 PDUs; no full, dropped or late messages; heap violations 0 |
| Three domains on the host (`host_full`): application on Linux, MAC on the FreeRTOS simulator, PHY as generated RTL in Verilator | `wf build --strict`, `wf run`, run at integration | 2000 of 2000 PDUs; `loop_count` read back from the FPGA register is 2000; no full, dropped or late messages; heap violations 0 |
| FPGA backend: AXI4-Lite register block, AXI4-Stream ports, wrapper, top level, register headers, testbenches | `python3 -m pytest tests/fpga -q`, reported | 63 passed; generated RTL is lint-clean in Verilator. The Vivado script has never been run |
| Cross-build for `zcu102` | `wf build`, run at integration | Linux process built with `aarch64-linux-gnu-gcc`; RTOS sources compile with `arm-none-eabi-gcc` (compile check only); nothing run |
| Runtime: POSIX/Linux and FreeRTOS simulator platforms, transports, heap guard | Runtime tests, reported | 14 of 14 test programs; 8 of 8 under AddressSanitizer + UBSan; 8 of 8 under ThreadSanitizer; AArch64 build passes its tests under QEMU; Cortex-R5 compile check |
| SCA backend: SPD, SCD, PRF, SAD, DCD, IDL, C++ base interfaces, component adapters; documentation backend | `python3 -m pytest tests/sca tests/docs -q`, reported | 181 passed, 4 skipped (official DTDs not available) |
| Studio: canvas, inspectors, deployment view, diagnostics, generate, build, run | `python3 -m pytest tests/studio -q`, reported, includes a browser test | 41 passed |
| Agent layer: analysers, tool kernel, MCP server, assistant with the mock provider | `python3 -m pytest tests/agent -q`, reported | 149 passed |
| Board-pack SDK: list, show, validate, new, import, test; packs `zcu111` and `linux_fpga_generic` | `python3 -m pytest tests/packs -q`, reported | 184 passed, 1 skipped |

## In progress

| Item | State |
|---|---|
| Whole-repository test run | 740 passed, 2 failed, 5 skipped on the last full run; both failures are a helper-module name clash in the native generator's tests. Being fixed |

## Not done and not claimed

- Nothing has run on hardware. The `zcu102` and `zcu111` packs are illustrative.
- SCA output is SCA-targeting. It has not been validated against the official SCA 4.1 DTDs, IDL or
  requirement list, which were not reachable from the build environment. The four descriptors new
  in SCA 4.1 (platform deployment, application deployment, domain manager configuration, device
  package) are not generated.
- The hardware-export and device-tree importers have only been run on synthetic fixtures.
- The hosted and local LLM providers of the assistant have not been run against a live endpoint.
- The RTOS domain is FreeRTOS on its host simulator. There is no Cortex-R5 port yet.
- C++ components and polymorphic memory resources are deferred; the v0.2 component API is C11.
- The first RTOS is FreeRTOS, because its simulator runs as a host process. Zephyr is a later port.
- Host simulation shows function, not timing.
