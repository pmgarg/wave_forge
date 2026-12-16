# 10 — Verification and validation plan

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document says how each requirement in `02-SRS.md` is verified, what counts as evidence, and what cannot be
verified in the environment where v0.2 is being built. It keeps the verification groups `V01` to `V21` of v0.1,
amends them for the v0.2 design and adds `V22` to `V26`. The trace from requirement to group, method and artefact
is `verification/rtm.csv`.

> **Changes from v0.1**
> - Evidence now has three tiers: host simulation, full-system emulation and hardware. A lower tier never stands in
>   for a higher one (v0.1 had host simulation and hardware only).
> - The system acceptance test is the reference waveform, run per deployment on an acceptance ladder:
>   `host_linux`, `host_split`, `host_full`, `zcu102` cross-compile, hardware.
> - Five groups are new: board-pack acceptance (`V22`), SCA generated output (`V23`), generated component tests
>   (`V24`), deterministic analysers (`V25`), guide and showcase (`V26`).
> - Every verification group names the test directory or command in the repository that implements it.
> - The golden vectors moved from the v0.1 sample message to the reference messages `Pdu` (264 bytes) and `Burst`
>   (266 bytes).
> - A section lists what is blocked here: hardware, the official SCA DTDs and the JTEL requirements list.

## 1. Strategy

Every requirement has a verification group, a method and an acceptance criterion in the trace matrix. The rule
from v0.1 stands: verify the generated source **and run the generated application**. A compile, a unit-test count
or a model review alone is not acceptance.

Methods: **Test** (an executable case with a fixed input and expected result), **Analysis** (a reasoned comparison
against an authority, for example the official requirements list), **Inspection** (reading a generated or written
artefact against a rule) and **Demonstration** (an end-to-end run shown to a reviewer).

The builder does not approve its own work. An independent verifier owns the held-out cases and signs a gate. While
that role is unfilled, results recorded by the builder are evidence for review, not acceptance; `docs/status.md`
at the repository root reports them as such.

No radio transmission is needed. The reference waveform exchanges numbered digital messages; user algorithms are
outside the tests.

## 2. Evidence tiers

![Deployment across domains](diagrams/03-deployment-domains.svg)

| Tier | What runs | What it can prove | What it cannot prove |
|---|---|---|---|
| T1 host simulation | The real generated code for every domain as host processes: Linux natively, the RTOS part on the FreeRTOS POSIX simulator, the FPGA part as RTL in Verilator | Function, ordering, bounds, lifecycle, codec agreement between software and RTL, absence of allocator calls in checked contexts | Timing, cache and interrupt behaviour, drivers, device tree, remoteproc |
| T2 full-system emulation | Linux on emulated Cortex-A53 cores with RTOS firmware on emulated Cortex-R5 cores (QEMU or Renode) | Boot, remoteproc, RPMsg, device-tree and linker glue, cross-compiled binaries | Latency, jitter, real programmable logic |
| T3 hardware | The board | Timing against declared deadlines, cache coherency, DMA, clock-domain behaviour, the FPGA build | Nothing beyond the measured workload and conditions |

A row that needs T2 or T3 evidence is `BLOCKED` until that tier has run. It is never `PASS` on T1 evidence. Board
pack qualification follows the tiers: `illustrative` needs none, `experimental` needs T1 or T2, `qualified` needs T3.

Only T1 is available in the environment where v0.2 is being built. The tools present are GCC 13, Clang 18, CMake,
Ninja, Valgrind, Verilator 5, Icarus Verilog, cppcheck, the AArch64 Linux and Arm bare-metal cross-compilers and
user-mode QEMU. Full-system QEMU, Zephyr's build tool and Vivado are not present.

## 3. Verification levels

| Level | What is checked | Where |
|---|---|---|
| Compiler | Schema, every semantic rule with a failing fixture, resolution against board packs, deterministic plan, writer behaviour (user files preserved, hand edits detected, stale files removed, path escape refused) | `tests/core` |
| Codec | Golden vectors computed independently in Python; boundary lengths; truncated, oversize, trailing-byte and bad-boolean inputs rejected | `tests/native` |
| Runtime | Each object in isolation (pool, context, timer, connection, ingress, application manager); two-process transport tests; AddressSanitizer, UndefinedBehaviorSanitizer and ThreadSanitizer runs; heap guard | `tests/runtime` |
| Generated components | Per-component generated test: lifecycle, properties, ports, codecs, no allocator use in a strict build; user logic tests through the harness | `OUT/gen/tests`, driven by `wf test` |
| FPGA simulation | Lint with all warnings, register-block testbench, stream testbench with random back-pressure, Verilated bridge process | `tests/fpga` |
| SCA output | Descriptors well-formed and cross-consistent with the plan, IDL sane, C++ interfaces compile without exceptions or RTTI, adapter test, wording check | `tests/sca` |
| System | The reference waveform end to end for a deployment | `wf test OUT --strict` |
| Board pack | Pack rules, SDK commands, acceptance suite, declared versus earned qualification | `tests/packs`, `wf pack test` |
| Editor | Service API, legality of offered choices, browser smoke test | `tests/studio` |
| Agent layer | Analyser rules, tool schemas, proposals, MCP round trip, budgets, injection refusal, no network when off | `tests/agent` |

## 4. Verification groups

| ID | Tests and expected outcomes | Evidence / gate |
|---|---|---|
| V01 | Model round trip through the command line and the editor; stable identifiers; layout in the sidecar only; undo and redo; malformed model, duplicate keys and unknown schema version refused; legal-choice lists in the deployment view | Canonical digests, browser automation, schema logs; 1 and 2 |
| V02 | Duplicate and missing references, port direction and interface mismatch, unconnected required port, unknown context, out-of-range and read-only property overrides, placement and implementation mismatch, link-class and payload rules | Exact rule identifier and path; no artefact written on error; 1 |
| V03 | Two generations byte-identical; user tree hash preserved; edited generated file raises a conflict; stale generated files removed; path escape and symlink refused; manifest verifies; documents match the plan | Manifest, digests, negative results; 1 |
| V04 | Generate, build with the heap guard and run the reference waveform; every PDU returns intact and in order; no drop; zero heap violations; the same user files build for each host deployment; agent layer absent | Executable identities, result lines, oracle verdict; 1 (`host_linux`), 2 (`host_split`), 3 (`host_full`) |
| V05 | Unknown board, unknown domain, unsupported transport or payload rejected; a qualified configuration accepted | Diagnostics; 2 |
| V06 | Lifecycle order, invalid transitions and rollback; timers with skip and coalesce under a slow handler; stop and drain; queue full under each overflow policy; loan bound; deadline-miss counting; log overload | Unit and integration traces; 1 |
| V07 | The RTOS adapter on the FreeRTOS simulator with static objects; shared-memory ring between a Linux process and the RTOS process; peer not ready, stale epoch, version mismatch; then cross-built firmware in emulation and on a board | T1 traces at gate 2; T2 and T3 logs for an `experimental` or `qualified` claim |
| V08 | RTL lint; register read, write, read-back and error response; stream packets of 1 byte, word multiples and maximum size under random back-pressure; software and RTL exchange intact messages; then clock-domain analysis, synthesis, timing and hardware loop-back | Simulator results at T1; vendor reports and T3 evidence at gate 3 |
| V09 | Golden vectors for `Pdu` and `Burst` from an independent reference; length 0, maximum and maximum + 1; truncated and trailing input; invalid boolean; type-hash change on any layout change; fuzzing of the decoder under sanitizers | Sanitizer and fuzzer reports; 1 |
| V10 | Pool alignment, exhaustion, double release and foreign pointer; freeze instrumentation; an allocation injected into a strict context is counted and fails the run; allocation in a linked library is seen; high-water marks; error paths; C++ PMR with a null upstream when the C++ API exists | Heap-guard counters, static analysis, target counters; 1 and 2 |
| V11 | Memory ledger equals the model's bounds; region overlap and overflow; null base addresses stay null until imported; linker map and reserved-region ownership on a board | Ledger, pack fixtures, map-file audit; 1 and 2 |
| V12 | Transport interface contract; full, empty and unavailable; delivery order; frame header with wrong type hash, truncated payload and sequence gap; incompatible binding rejected by the validator | Contract suite, endpoint traces; 1 and 2 |
| V13 | Import of the official requirement tags; applicability analysis; descriptor validation against the official DTDs; operations and exceptions against an external Core Framework; independent assessment | Official method per row; 4. `BLOCKED` until the official documents are obtained |
| V14 | Explicit argument lists, no shell; clean build; wrong toolchain reported; two builds compared; digest tamper; software bill of materials and provenance at release | Build logs, digests; 1, with pinning and signing at 6 |
| V15 | Unapproved or wrong-target deployment denied; approved deployment and roll-back | Lab authorisation and target identity; 3 |
| V16 | Path traversal, symlink escape, zip-slip, XML external entities, duplicate keys, oversize inputs; local service Host-header guard and file scope; secret canary; then sandbox escape and audit tamper tests | Adversarial logs; 1 and 2, sandbox and audit at 6 |
| V17 | A missing, failed or skipped mandatory case fails the gate; evidence tier recorded per row; self-approval denied; held-out cases run real binaries | Signed trace matrix, independent report; every gate |
| V18 | Agent layer off: no network attempt, no model load, identical outputs; provider unavailable; every budget forced to exhaustion; cancellation | Network guard, resource report; 5 |
| V19 | Tool-definition tampering, malformed tool input, unknown tool, apply tool absent by default, cross-project path, injected instruction inside a tool result, audit completeness, MCP round trip | Refusals and audit records; 5 |
| V20 | Typed edit operations give the expected model change and diagnostics delta; stale proposal refused; apply re-validates and keeps a backup; draft-from-prose yields a model that validates | Proposal records, diffs; 5 |
| V21 | Compiler scale fixtures; host benchmark; on a target: latency, jitter, throughput, worst observed memory against deadlines, with measurement conditions | Raw data with p50, p95, p99 and maximum; 1 (scale), 2 and 3 (targets) |
| V22 | Pack schema and every semantic pack rule; scaffold, import and test commands; a second board added with the SDK alone; re-targeting by changing the board identifier; cross-compile check; declared versus earned qualification | Pack test report; 2 |
| V23 | Descriptors parse with external entities disabled and agree with the plan; every component, port, property, instance and connection appears where expected; IDL for every interface; C++ base interfaces and adapters compile with `-fno-exceptions -fno-rtti`; adapter test drives lifecycle, configure, query and port listing; nothing emitted for a non-SCA model; wording check | Test results at 1; official validation under `V13` |
| V24 | Generated component tests build and pass for every software component; the harness injects messages and timer ticks and captures sent messages; a failing user test fails `wf test` | CTest report inside `wf test`; 1 |
| V25 | Each analyser rule fires on its positive fixture and stays silent on its negative one; analysers never read generated code and need no model | Rule fixtures; 5 |
| V26 | Every command in the user guide executes against the reference waveform; the showcase script exits zero; the generated tree description matches the manifest | Script log; 1 |

## 5. Test design detail

**Codec.** The wire format is little-endian, fields in order, no padding; a byte string is a 16-bit length followed
by that many bytes. For `Pdu {seq u32, dst u16, payload bytes(256)}` with `seq` 0x01020304, `dst` 0x0A0B and payload
`AA BB`, the encoding is `04 03 02 01 0B 0A 02 00 AA BB` (10 bytes). An empty payload gives 8 bytes; the maximum is
264. The decoder is checked against an independent Python reference, not only against its own encoder. A length of
257, missing bytes and extra bytes are each rejected.

**Memory.** A pool of capacity N gives N blocks, fails on N + 1, accepts one back and reuses it; a double release
and a foreign pointer return an error. The heap guard is tested in both directions: a message storm produces zero
counted calls after the freeze point, and a deliberately injected `malloc` in a strict context is counted and turns
the process result to failed. The guard covers every allocator call in the process after the freeze from strict
contexts, including those made inside linked libraries; it does not cover the kernel.

**Concurrency.** Runtime tests run again under ThreadSanitizer on the POSIX platform. That finds data races in the
host build; it says nothing about cache coherency or interrupt timing on a target.

**Negative fixtures** assert the exact rule identifier or status, and that nothing was written or changed.

**System oracle.** The application component is its own oracle: it numbers each PDU, fills the payload from the
sequence number and checks sequence and content on return. It reports failure if a PDU is lost, duplicated,
corrupted or late beyond a bound derived from the number of PDUs.

## 6. Acceptance ladder

![Implementation plan](diagrams/09-implementation-plan.svg)

| Step | Deployment | Domains exercised | Tier | Gate |
|---|---|---|---|---|
| 1 | `host_linux` | Application, MAC and PHY model in one Linux process | T1 | 1 |
| 2 | `host_split` | MAC as FreeRTOS tasks in a second process, shared-memory rings | T1 | 2 |
| 3 | `host_full` | PHY as RTL in a Verilated third process, AXI4-Stream bridge | T1 | 3 |
| 4 | `zcu102` build | Cross-compile for AArch64 Linux, compile check for the Cortex-R5, RTL and vendor script generated | none: a build is not a run | 2 and 3 |
| 5 | `zcu102` in emulation | Linux and RTOS firmware with RPMsg and shared memory | T2 | 2 |
| 6 | `zcu102` on the board | All three domains | T3 | 2 and 3 |

Steps 1 to 4 can run in the build environment. Steps 5 and 6 cannot.

## 7. Gates and reporting

| Gate | Blocking conditions |
|---|---|
| 1 | All gate 1 P0 requirements traced; `host_linux` passes with the heap guard; generation reproducible; user code preserved; SCA output generated and internally consistent; generated tests pass; guide commands executed |
| 2 | Gate 1 retained; `host_split` passes; pack SDK and acceptance suite pass; a second board added with no core change; editor round trip. For an `experimental` board: T2 evidence |
| 3 | Gate 2 retained; RTL lint and simulation pass; `host_full` passes. For a hardware claim: synthesis, timing, clock-domain review and T3 loop-back |
| 4 | Official requirement list reconciled; every applicable row has evidence; descriptors validated against the official DTDs; external Core Framework integrated; independent assessment |
| 5 | Agent off changes nothing; security and budget tests pass; no agent applies its own proposal |
| 6 | Sandbox, signed evidence store and role separation verified; IRSA catalogue reviewed against IRSA-001 |

A report separates mandatory functional results from measurements. Skipped is not passed. A release with an
unsupported claim is rejected even if its tests pass.

## 8. What cannot be verified in the build environment

| Item | Why | Consequence |
|---|---|---|
| Anything on hardware (T3) | No board is attached | Timing, DMA, cache, interrupts and the FPGA build are unverified. The `zcu102` pack stays `illustrative` |
| Full-system emulation (T2) | Full-system QEMU and Renode are not installed | remoteproc, RPMsg and device-tree glue are unverified |
| Official SCA 4.1 descriptor DTDs and IDL | The hosts that publish them were not reachable | Descriptors and IDL are written from knowledge of the standard and are not validated against the official files |
| JTEL application requirements list | Not reachable | `verification/sca-matrix.csv` cannot be reconciled with the official tags; applicability stays `UNDETERMINED` |
| Vivado project script and synthesis | Vivado is not installed | The generated script is untested; no synthesis or timing result exists |
| Vendor hardware-export importers | No real export file is available | The importers are tested on synthetic fixtures only |
| Zephyr | Its build tool is not installed | The RTOS evidence is for FreeRTOS on its POSIX simulator |
| Hosted language-model providers | No credentials | The assistant is tested with a mock provider only |

## 9. Status of this document's evidence

At the time of writing the foundations exist: the two schemas, two board packs, the reference model, the compiler
core with 33 passing tests in `tests/core`, the runtime interface header and the implementation contracts. The
work packages (runtime, native generator, FPGA backend, SCA and document backends, editor, agent tools, pack SDK)
are being implemented. This package therefore records every row of the trace matrix as `NOT_RUN`. What was built
and run by delivery is reported in `docs/status.md` at the repository root, and the trace matrix is updated from
it.
