# WaveForge v0.2 status

Updated 16 December 2026, 19:44 UTC. This page says what exists, what was run and the result.
Every result below was run on the in-progress working tree on that day, not on a committed
commit, while other agents were still editing it; the time is given where it matters. At 19:40
UTC, with several packages being changed, the `zcu102` compile check of the RTOS sources failed on
runtime files that were being added (`wf_event.c`, `wf_logsvc.c`); the results below are from
before those edits. Work packages finished after 19:44 UTC are listed in "Added after 19:44 UTC",
with the host runs made for this page between 22:55 and 23:05 UTC. The state that is presented is the tag
`showcase-final`; its verification on a clean checkout is recorded in
`docs/plan/freeze-verification.md`.

The answers to the four independent reviews are in `docs/review/responses.md`. The plan tracker
(`python3 scripts/verify_plan.py`, output in `docs/plan/tracker.md`) decides the state of every
plan item by a check it runs, not by hand.

## Works

### Reference waveform (`examples/ref_waveform`)

Run at 18:33 UTC with `wf generate`, then `wf test OUT --strict` (the same results at 18:01 UTC, except the deadline-miss counts).

| Deployment | Result |
|---|---|
| `host_linux`: application, MAC and PHY model in one Linux process | PASS. 2000 of 2000 PDUs returned intact (`app.pdus_ok=2000`); dropped 0; heap violations 0. Deadline misses 12 in this run (0 at 18:01): host timing, reported as informational. Component tests: 3 programs, 49 tests, 783 checks, 0 failed |
| `host_split`: MAC as FreeRTOS tasks on the POSIX simulator, connected by shared-memory rings | PASS. 2000 of 2000 PDUs; dropped 0; heap violations 0. Deadline misses 0 in this run (26 at 18:01): host timing, reported as informational |
| `host_full`: application on Linux, MAC on the FreeRTOS simulator, PHY as generated RTL in Verilator | PASS. 2000 of 2000 PDUs; `loop_count` read back from the simulated FPGA register is 2000; dropped 0; heap violations 0 |
| `zcu102`: cross-build | `wf build`: the Linux process is built with `aarch64-linux-gnu-gcc`; the RTOS sources are compiled with `arm-none-eabi-gcc -mcpu=cortex-r5` (compile check only, nothing linked or run); the FPGA part is skipped (vendor flow). Nothing has run on a board |
| Showcase script `scripts/demo.sh` | Exit code 0, `RESULT: PASS` |

Deadline misses are wall-clock checks on a shared development machine. They say nothing about
the timing of a target and the run report labels them "host timing, informational". Late
messages do occur under load; dropped messages did not occur in these runs.

### SCA showcase (`examples/sca_showcase`)

Three components: `RadioDevice` (a device), `Modem` and `Controller`. Two deployments:
`host_linux` and `host_split`. All three interface styles are used: `push` (FramePush),
`request_reply` (RadioControl) and `operations` (ModemMgmt). The properties include string,
struct and sequence types.

Run at 18:33 UTC (first at 18:00 UTC), deployment `host_linux`:

| Check | Command | Result |
|---|---|---|
| Strict test | `wf test OUT --strict` | PASS. 3 component test programs (62 tests, 1259 checks, 0 failed); system run with `modem.frames_ok=400`, dropped 0, heap violations 0 |
| SCA life cycle in the running program | `OUT/build/sca/framework/sca_demo --quiet` | Rerun at 22:58 UTC on a fresh `wf generate` and `wf build` (no `--strict`): every step OK, `SCA_DEMO_RESULT {"status": "ok", "steps": 118, "failed": 0, ...}`, heap violations 0 with the heap guard not linked. The count grows as packages add steps (45 at 19:20 UTC). Rerun on 17 December at 03:06 UTC on a fresh `wf generate` and `wf build --strict`: 125 steps, 0 failed, heap violations 0; `sca_split_demo` on `host_split`: 37 steps, 0 failed |
| CORBA server and client | see below | client `RESULT ok` after 24 steps; server `WF_RESULT` with `"status": "ok"`, `"transfer": "corba"`, heap violations 0. Rerun on 17 December at 03:06 UTC: the default scenario ends with `RESULT ok` after 65 steps (file manager, event channels, log and run-time connections were added), `--scenario domain` after 49 |

`sca_demo` is built by `wf build` from `gen/sca/framework`, as a separate executable next to
the process executables. It links the framework facade (`wf_sca::framework`: `DomainManager`,
`DeviceManager`, `ApplicationFactory`, `Application`) and the generated per-component CF
adapters into one process with the real waveform components and user code. Run at 18:33 UTC
on the showcase, `host_linux`:

- Every step OK (see the table above for the latest run), `SCA_DEMO_RESULT` status ok, heap
  violations 0.
- The facade drives install, create, initialize, configure, start, run-time disconnect and
  connect, stop, release and uninstall. In the 22:58 UTC run, create, start, stop and
  `releaseObject` went through the per-component adapters (`Resource::start` once on each
  component in start order, `Resource::stop` in reverse order).
- After create and configure, and before the application starts, the adapters bound in
  `apu_main_ScaAssembly` are called through the CF base classes: for each component
  `identifier`, `query` of all properties, `configure` with the current value (read back
  unchanged), `runTest(1)` (the generated self check declared in the PRF) and `runTest(99)`
  (`UNKNOWN_TEST`); for `modem` also `start`, `stop`, `start` (ControllableInterface)
  and `disconnectPorts` / `connectUsesPorts` (PortAccessor). Since 19:44 UTC the demo also
  makes a run-time connection to another provides port, runs the declared test of `ctl`, and
  stops and starts `modem` through `ControllableInterface` while the traffic runs. The life-cycle
  operations of the adapter `wf_sca::ApplicationManager` itself are not called (only
  `getComponents`).
- `nm -C sca_demo`: 246 `wf_sca`/`CF::` symbols, 71 of them `_Resource::` or
  `wf_sca::ApplicationManager`. `gen/sca/framework/README.md`, section "What sca_demo links and
  calls", describes this.
- The CORBA server (below) also links the per-component adapters.
- The ordinary process executable `wf_apu_main` holds no SCA symbol: `wf run` and `wf test`
  run the waveform through `wf_app`, not through SCA.

The CORBA backend writes `gen/sca_corba`. It was built with omniORB 4.3.2:

```
cmake -S OUT/gen/sca_corba -B OUT/build-corba -G Ninja -DWF_RUNTIME_DIR=$PWD/runtime \
      -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON
cmake --build OUT/build-corba --target scashowcase_corba_server sca_corba_client
```

The server publishes its object references in a file; `sca_corba_client --ior-file <file>
--expect modem.frames_ok=400` runs the same life cycle over CORBA and ends with `RESULT ok` in
24 steps. The server ends with status ok, transfer `corba`, heap guard on and 0 violations. The
messages of the waveform itself still travel over the WaveForge transports, not over CORBA.
A second, independent ORB was tried: a JacORB 3.9 (Java 21) client built from the same IDL by the
JacORB IDL compiler (`tests/sca_corba/jacorb_client`) drives this omniORB server through
identifier, query, configure, start/stop of `modem`, three refused requests
(`InvalidConfiguration`, `UnknownProperties`, `InvalidPort`) and releaseObject, and ends with
`RESULT ok` in 17 steps while the server reports status ok (`tests/sca_corba/test_jacorb_interop.py`, 1 passed).

### Other parts

| Item | Evidence | Result |
|---|---|---|
| Compiler core: schema, semantic rules, resolution, artifact writer | `python3 -m pytest tests/core -q`, 18:00 UTC | 343 passed |
| Test packages | `python3 -m pytest tests/<package> -q`, one package at a time, 19:23 to 19:36 UTC | See "Test runs" below |
| SCA descriptors | Tests in `tests/sca` and `tests/sca_framework` validate every generated descriptor with `xmllint`/`lxml` | Validated against the official SCA 4.1 DTDs: the DTD text of the official SCA 4.1 release (JTNC, 20 August 2015), supplied by the owner as PDFs and turned into text by `third_party/import_sca41_official.sh`. The release files are git-ignored (`third_party/sca41-official/`); without them, as in a clean clone, the tests use the third-party copy (Geontech/sca-jtnc, commit 9059fc29fb333d81d2e39a83995ff13c7460b431), whose nine DTDs match the official ones except one corrupted content model in `softpkg` (`docs/review/sca41-official-check.md`). Checked here at 19:42 UTC on the in-progress tree (HEAD b6ac1a9 plus uncommitted changes): the 19 descriptors of `examples/sca_showcase` `host_linux` are valid with `xmllint --dtdvalid` against the official DTD each one names, and `tests/sca` and `tests/sca_framework` report that they used the official DTDs |
| Generated IDL | omniidl in the tests | Compiles for the reference waveform and the showcase |
| FPGA backend: AXI4-Lite register block, AXI4-Stream ports, wrapper, top level, register headers, testbenches | `tests/fpga` | Generated RTL is lint-clean in Verilator. The Vivado script has never been run |
| Board-pack SDK: list, show, validate, new, import, test | `tests/packs` | 26 of the 27 tests in `tests/packs/test_acceptance.py` use fake backends or a stubbed command line; the end-to-end test runs only with `WF_PACK_E2E=1` |

### Added after 19:44 UTC

These packages were finished later in the evening. Each has a status file in `docs/review/wp/`
with its own test runs. The rows marked "run here" were run for this page between 22:55 and
23:05 UTC on a fresh `wf generate` into a scratch directory; the others rely on the package's own
runs and were not repeated. Everything below is host simulation or a cross-compile check; none of
it has run on hardware.

| Item | Evidence | Result |
|---|---|---|
| Bare-metal target kind (`BAREMETAL.md`) | Run here: `examples/ref_waveform/baremetal`, `wf test OUT --strict` on `host_baremetal` and `host_baremetal_full`; `wf build` of `zcu102_baremetal` | PASS for both host deployments: `app.pdus_ok=2000` of 2000, heap violations 0. `zcu102_baremetal`: the R5 sources compile with `arm-none-eabi-gcc -mcpu=cortex-r5` (compile check only, nothing linked or run) |
| C++ components with `std::pmr` (`PMR.md`) | Run here: `examples/cpp_pmr_demo`, `wf test OUT --strict` on `host_split` (the C++ class on the FreeRTOS simulator) | PASS: `stats.processed=300`, heap violations 0. The `zcu102_r5` deployment is a cross-compile check |
| Two CPU domains under one core framework (`WP-F.md`) | Run here: `examples/sca_showcase` `host_split`, `wf run OUT --sca --json`; `sca_split_demo` with `wf_rpu_main --control` | `wf run --sca` exit 0, report `ok`; `sca_split_demo` status ok, every step OK. The control link is two shared-memory rings on the host; no RPMsg |
| Run-time connections and declared tests (`FIX-SCA.md`) | Run here: the `sca_demo` steps of the 22:58 UTC run | OK |
| Core framework over CORBA (`WP-G.md`) | Run here: `scashowcase_corba_domain` and `sca_corba_client --scenario domain` (omniORB, `-DWF_STRICT=ON`) | client `RESULT ok`; server status ok, heap violations 0. Run for `host_linux` only |
| FPGA transceiver, command mailbox, PL time (`FPGA-XCVR.md`) | Run here: `examples/transceiver_loopback` `host_fpga`, `wf build --strict` and `wf test OUT --strict` | PASS: `app.stamp_errors=0`, heap violations 0. Verilator only: not synthesised or timed |
| 64-bit register atomicity, bus responses, FIFO read (`FIX-FPGA.md`) | Package tests (Verilator; block-RAM inference with Yosys) | Not repeated here. No Vivado synthesis or timing |
| Schema migration and versioned library components (`FIX-TOOLS.md`) | Run here: `wf migrate` on `tests/compiler/fixtures/v01_loopback.model.json`; `wf library check` on the examples | `wf migrate` lists 31 changes and the result validates with 0 errors; `wf migrate --check` exits 1 on the old model. `wf library check`: 0 components with drift |
| Peer liveness and stale-loan tags (`FIX-RT.md`) | Package tests (runtime ctest, ASan/UBSan, TSan) | Not repeated here |
| Transceiver streams, field ranges, transceiver policies (`WINNF-XCVR2.md`); time service package 2 (`WINNF-TIME2.md`) | Package tests | Not repeated here. The UTC reference of the demos is the host clock |
| Agent-layer approvals, audit log, isolated runner (`AGENT-SEC.md`) | Package tests | Not repeated here, except `wf agent audit verify` on an empty project (log intact) |
| SCA platform deployment, channels, factoryparam (`SCA-REST.md`) | The `sca_demo` steps of the 22:58 UTC run | OK. Object references are in-process strings, not CORBA IORs |

The requirements matrix was re-filled for these packages on 17 December 2026 at 02:06 UTC (see
"Test runs" below): bare metal (WF-RUN-04) and the isolated tool runner (WF-SEC-02) are now PARTIAL,
C++ memory resources (WF-MEM-06) PASS.

### Test runs

One package at a time on the working tree, `python3 -m pytest tests/<package> -q -p no:cacheprovider`,
19:23 to 19:36 UTC (a first round from 18:00 to 18:26 UTC passed as well, after agent and studio were
re-run once their work in progress had settled):

| Package | Result |
|---|---|
| core | 343 passed |
| tooling | 67 passed, 1 skipped |
| docs | 48 passed |
| agent | 286 passed |
| packs | 191 passed, 1 skipped |
| studio | 76 passed, including the browser test |
| fpga | 80 passed |
| sca | 265 passed |
| sca_framework | 211 passed |
| sca_corba | 35 passed, including the JacORB client against the omniORB server |
| native | 131 passed, 1 skipped |
| runtime | 11 passed (the C test suites for POSIX and the FreeRTOS simulator, cross builds) |

In all: 1744 passed, 3 skipped, 0 failed.

Many tests skip with a reason when a tool is missing (Verilator, cross compilers, QEMU, omniORB,
cppcheck, `lxml`, the FreeRTOS checkout). On a machine without those tools the suite can pass
while testing less. `lxml` is declared as a test dependency in `pyproject.toml`. There is no CI
configuration in the repository.

The requirements matrix `baseline/WaveForge-v0.2/verification/rtm.csv` was filled at 18:27 UTC, updated at 19:40 UTC,
and re-filled on 17 December 2026 at 02:06 UTC from a run of every test package between 23:05 and 23:46 UTC on
16 December (working tree, HEAD 0e5cb7b plus uncommitted changes) and a strict build of the SCA showcase from the
committed tree 0e5cb7b at 02:03 UTC: 121 requirements, 87 PASS, 27 PARTIAL, 5 BLOCKED (they need hardware, an
external core framework or an assessor's comparison with the official SCA requirements), 2 FAIL (not implemented:
IRSA, deployment to hardware). Rows with a hardware part are PARTIAL with the missing evidence named; bare metal and
C++ on the Cortex-R5 are compile checks. A row is PASS only when the tests it names passed in these runs.
`check_package.py` passes.

## Limits of what is claimed

- **SCA.** The output is SCA 4.1-aligned. It is not a compliance claim: no assessment has
  taken place. The descriptors are validated against the official SCA 4.1 DTDs (text taken from
  the release PDFs the owner supplied; see the table above), and the generated CF IDL was compared
  with the official Appendix C IDL, as recorded in `docs/review/sca41-official-check.md`. That
  IDL comparison was not re-checked for this page: its test could not run at 19:43 UTC because
  `wf generate` fails on the in-progress tree. `traceability.csv`
  now carries the official SCAnnn requirement ids; the mapping is WaveForge's own reading and has
  not been reviewed by an assessor, and every row's applicability stays `UNDETERMINED`. The SPDs say `sca_non_compliant`
  and `aep_non_compliant` on purpose. The core framework is an in-process facade with static
  tables, not a core framework product; deployment is static (all components of a process are
  one executable, the connections are those of the model). Per-component `stop` (review 05
  S-01) and 64-bit PRF values (S-02) are fixed. The items of S-03 were added after 19:44 UTC and
  are present in the output generated at 23:00 UTC: the SAD places a component factory
  (`componentfactoryref`), a CPU domain that hosts only applications has its own DCD (`rpu` in
  the showcase's `host_split`), and an FPGA instance has a software device object
  (`<Component>_Device` in `gen/sca/platform/`). None of this has been assessed.
- **Heap.** The heap guard is a link-time `--wrap` of the allocator functions. It sees calls made
  through the linked symbols by WaveForge code and user code; it does not see calls made inside
  shared libraries on their own behalf (for example `fopen` or `pthread_create` inside glibc),
  nor `mmap` or `brk`. A run built without `--strict` has no guard and reports the heap as "not
  measured".
- **Heap on the Cortex-R5 RTOS target (newlib).** The objects of the `zcu102` RTOS process
  (compile check with `arm-none-eabi-gcc -mcpu=cortex-r5`, `nm -u`, 16 December 2026) call these C
  library functions: `strtod`, `strtoll`, `strtoull` (`--set` values, at start-up, before the heap
  freeze point), `snprintf` with `%g` (floating-point values in the result report, after the stop),
  `snprintf` and `vsnprintf` without floating-point conversions (context descriptions, `wf_log`),
  `getenv` (`WF_RUN_ID`, start-up), `__errno`, and `memcpy`, `memset`, `memchr`, `strcmp`, `strchr`,
  `strlen`. In newlib, `strtod` and the floating-point conversions of `printf` can allocate
  (`_Balloc` through `_malloc_r`), out of reach of the heap guard. The zero-heap statement for the
  target therefore holds after the freeze point only while no floating-point value is formatted;
  a `wf_log` call with `%f` or `%g` in user code would allocate. No image has been linked against
  newlib (REQ-15 BLOCKED), so this is from the object files, not from a run. The generated
  `README.md` of a deployment with an RTOS target says the same.
- **Host timing.** Host simulation shows function, not timing.

## In progress

| Item | State |
|---|---|
| Review findings | Each finding of reviews 01, 02, 04 and 05 has a status in `docs/review/responses.md`; open items are listed there |
| Package work | Several packages (among them the SCA component factory and new runtime services) were being changed after 19:40 UTC; the full suite and the clean-clone check are run again at integration, before the freeze |
| Freeze | Tag `showcase-final` and its clean-checkout verification (`docs/plan/freeze-verification.md`) |

## Not done and not claimed

- Nothing has run on hardware. The `zcu102` and `zcu111` packs are illustrative.
- Bare-metal components run on the host simulation of the bare-metal executive; for the R5 the
  sources are compile-checked only. The R5 tick timer and interrupt hookup, linker script,
  start-up file and the target transports are board work.
- C++ components with `std::pmr` run on the host and the FreeRTOS simulator; on the Cortex-R5 they
  are a cross-compile check. On a target there is no heap guard.
- The FPGA transceiver, the command mailbox and the PL time counter run in Verilator only: no
  synthesis, timing, DMA engine or interrupt routing.
- Two CPU domains under one core framework run as a host simulation over shared-memory rings. The
  RPMsg/OpenAMP link, a DeviceManager on the R5 and new connections between processes at run time
  are not done.
- Time sources: PPS, GNSS, PTP and NTP need the board; the demos' UTC reference is the host clock.
  The shared time table is host shared memory only.
- IRSA: not started.
- The hardware-export and device-tree importers have only been run on synthetic fixtures.
- LLM assistant: the OpenAI-compatible provider was run live on 16 December against one hosted
  model through OpenRouter (seven runs, about 0.18 US dollars in all; `docs/plan/live-assistant-test.md`).
  The Anthropic provider has only been run against a fake transport. Seven runs with one model say
  nothing about reliability. One applied proposal made existing user code unsafe; since then a
  shared-state check (A-CODE-11) names such a case, and `wf agent apply` refuses the proposal
  without an acknowledgement (repeated live at 18:20 UTC; recorded in the same file).
- The RTOS domain is FreeRTOS on its host simulator. There is no Cortex-R5 port and no RPMsg
  transport.
- The first RTOS is FreeRTOS, because its simulator runs as a host process. Zephyr is a later port.
