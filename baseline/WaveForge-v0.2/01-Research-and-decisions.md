# 01 — Research and architectural decisions

**Version 0.2 | 2026-12-16 | Status: proposed, not approved**

This document summarises the research behind WaveForge and records the architectural decisions, each with its
alternatives, rationale and status. The research was done on 16 December 2026; the full report is
`reports/SCA waveform framework architecture.md` in the repository and the sources are in `reference/sources.md`.

> **Changes from v0.1**
> - The landscape adds REDHAWK, FINS and RFNoC, MathWorks SoC Blockset, MHAL and IRSA, and states what the research
>   did not find in each prior work.
> - Every external claim is labelled **verified** (primary page read) or **reported** (search-result summary only).
> - `ADR-02`, `-03`, `-06`, `-08`, `-09` and `-12` are amended; `ADR-16` to `ADR-28` are new.
> - The owner's decisions (SCA first then IRSA, addable boards, Linux / RTOS / FPGA focus, Zynq UltraScale+ first)
>   are recorded as decisions with their date.
> - Open research now names the documents that could not be read and the risk each carries.

## 1. How to read the evidence

Many hosts could not be opened during the research, and the search budget ran out before every topic was covered.

| Label | Meaning | Applies to |
|---|---|---|
| Verified | A researcher opened and read the primary page | Public repositories and their documentation: OpenAMP and the Linux RPMsg documentation, Lopper and the System Device Tree generator, hdl-registers, FINS, OpenCPI, F Prime, Zephyr, FreeRTOS-class kernels, ETL, React Flow, the MCP specification changelog, the OWASP MCP cheat sheet |
| Reported | Taken from a search-result summary; wording, numbers and dates were not re-read | Everything about the SCA specification, JTNC and JTEL, VIAVI, IRSA, AMD user guides, latency measurements, MISRA rules, regulation and market figures |
| Recommendation | Design judgement built on the evidence | The architecture, the roadmap, the choice of boards |

Three consequences. "No matching tool exists" is absence of evidence from a limited search: vendor-internal
toolchains and unpublished tooling would not have surfaced. The SCA 4.1 appendices that decide where an RTOS or
FPGA part sits in the standard were located but not read. Every reported figure must be re-checked before it is
quoted in a proposal or contract.

## 2. Landscape

No product or project found combines what WaveForge proposes: a per-component choice of Linux, RTOS or FPGA on
one SoC, generated code for both ends of every cross-domain link, SCA 4.1-style interfaces and descriptors, and
heap-free generated code. Each element exists separately. Canvas-plus-skeleton generation for SCA is two decades
old and is not presented as new.

| Prior work | What it already does | What the research did not find in it | Evidence |
|---|---|---|---|
| VIAVI eCo Suite | Graphical SCA 4.1 modelling, C++ generation with regeneration, an SCA 4.1 Core Framework | Documented RTOS skeletons, generated processor-to-FPGA or inter-core transport, heap-free output | Reported; vendor literature could not be opened |
| ADLINK Spectra CX | Model-driven SCA tooling | Any activity after its 2017 announcement | Reported |
| REDHAWK | Graphical modelling and skeleton generation on Linux | SCA 4.1; any non-Linux domain | Verified (manual) |
| OpenCPI | One component specification with separate CPU and FPGA workers; generated skeletons | SCA; a first-class worker on a second processor cluster | Verified (repository, guide) |
| NASA F Prime | Typed ports, generated C++ base classes, no allocation outside initialisation | FPGA; multi-domain deployment on one SoC; SCA | Verified |
| ESA TASTE | Formal interface and deployment model, generated integration | Not assessed beyond v0.1 | From v0.1, not re-checked |
| AMD System Device Tree, Lopper, OpenAMP | One hardware description split into per-domain device trees; RPMsg and remoteproc | Component and port semantics, message schemas, skeletons | Verified (repositories); user guides reported |
| MathWorks SoC Blockset | Diagram-driven hardware/software partitioning | SCA; a component model; the real-time cores in its standard flow | Reported |
| FINS, RFNoC | One block descriptor drives HDL shells and software controllers | Anything beyond FPGA block packaging | Verified |
| JTNC MHAL and MHAL On-Chip Bus | The established SCA route to FPGA and DSP parts through a device proxy | A standard for message contents: each waveform writes its own | Reported |

Design references taken from this: OpenCPI's specification-and-worker split (now the component definition and
implementation split), F Prime's generator and memory discipline, and MHAL's device-proxy pattern with the message
contents generated from one schema.

**SCA.** SCA 4.1 remains the current version; it is modular, groups requirements into units of functionality and
Lightweight, Medium and Full profiles, no longer requires CORBA, and defines lightweight POSIX profiles for
RTOS-class processors (all reported). JTEL is the test authority and performs an applicability analysis per
product; no scheme that certifies a code generator was found (reported). A lightweight non-CORBA SCA 4.1 deployment
was measured in 2017 at 46.7 ms to deploy three components against 843.3 ms for full SCA 4.1 (reported).

**IRSA.** India's DRDO is reported to have released the Indian Radio Software Architecture 1.0 in October 2025,
built on SCA 4.1 with three profiles; no IRSA development toolchain was found.

**Inter-core latency.** RPMsg between the Linux and real-time cores is reported at roughly 2 to 160 µs with high
variability, and one study judged OpenAMP unsuitable below 30 µs. This is the basis of `ADR-20`.

## 3. Opportunity and validation hypothesis

Primary customers are SDR, telecom and heterogeneous embedded teams that repeatedly integrate an application, a
real-time part and programmable logic. The claim to test is integration time and defect count on a new platform,
not novelty of the canvas. As in v0.1: test with independently specified sample projects, compare integration
time, defects, memory predictability, build reproducibility and the amount of user code that changes when a
component is moved between domains. Commercial assessment needs customer interviews and licensed trials of the
competing tools. Only public standards and independently written examples are used.

Four claims need restraint and are written into the requirements: the tool generates FPGA interface shells, not
timing-closed designs; it generates SCA-targeting structure with a traceability report, not a certified product;
"zero dynamic memory" is a claim about generated code, the runtime and checked contexts, not about a Linux
process as a whole; host simulation and emulation check function, not latency.

## 4. Decisions

Status: **kept** (as in v0.1), **amended**, **new**. All are proposed until the baseline is approved; decisions
marked "owner" were taken by the product owner on the date shown.

| ID | Decision | Alternatives and rationale | Status |
|---|---|---|---|
| `ADR-01` | A versioned model is resolved into a plan (IR), and backends produce artefacts from the plan | Using the canvas graph as the source, or templates straight from the model, cannot carry the semantics reliably | Kept |
| `ADR-02` | Native and SCA backends over one model. An in-house lifecycle runtime sits behind a narrow Core Framework adapter and carries no conformance claim; an adapter to an external qualified Core Framework follows at gate 4 | v0.1 integrated an external Core Framework first. With SCA at the front that would block the first gate on procurement, and the one marketed SCA 4.1 Core Framework found belongs to the main competitor | Amended |
| `ADR-03` | One C11 runtime interface on every software target. The v0.2 component API is C11; the generated SCA adapters are C++17 without exceptions, RTTI or heap; SystemVerilog for FPGA shells | A C interface works on Linux and the RTOS unchanged. The C++ component API with PMR follows at gate 2; VHDL shells are not planned yet | Amended |
| `ADR-04` | Strict memory profiles for native code; the managed boundary is stated separately | Heap prohibition cannot be assumed for the Linux C library, the kernel or vendor drivers; the scope is named | Kept |
| `ADR-05` | An explicit fixed-width little-endian wire format with a type hash; no raw structure crosses a link | Avoids padding, endianness and ABI mismatches. A fixed-layout view for same-SoC shared memory may be added later | Kept |
| `ADR-06` | Hardware support comes from board packs: versioned data files validated against a schema, with facts imported from the vendor hardware export and a recorded provenance. Signing follows at gate 6 | Generating board support for unknown boards is unsafe. v0.1 required signed manifests from the start; signing is moved so that the mechanism can be proven first | Amended |
| `ADR-07` | Static linking and build-time transport selection on targets | Dynamic loading complicates the resource proof | Kept |
| `ADR-08` | Editor in React and TypeScript on a React Flow canvas, served by a small local Python service on the loopback interface; compiler and command line in Python | Desktop packaging is a later choice. The service calls the real compiler so the browser holds no second copy of the rules | Amended |
| `ADR-09` | Deterministic tools first. One typed tool kernel serves direct calls, an MCP server and an optional bounded assistant | v0.1 treated MCP as an optional host adapter; the owner asked for known components as MCP tools, so the server is part of the design. Still no multi-agent conversation | Amended |
| `ADR-10` | Separate generated, user, vendor and evidence trees; content-addressed generation | Preserves user code and makes stale or edited output detectable | Kept |
| `ADR-11` | No build script from the model; tools run with explicit argument lists; pinned toolchains and a sandbox for release builds | The threat includes templates, packs and compilers, not only a language model | Kept (sandbox at gate 6) |
| `ADR-12` | Host simulation of all three domains first; Zynq UltraScale+ is the first SoC family, with ZCU102 as the first board pack | v0.1 named a ZynqMP board as a candidate. Owner decision of 16 Dec 2026 fixes the family; the boards to buy are still open | Amended (owner) |
| `ADR-13` | A real-time claim is made per bounded workload on a measured target | No hard real-time claim for generic Linux or arbitrary user code | Kept |
| `ADR-14` | Data plane and management plane are isolated | Management services may allocate; strict contexts must not inherit that | Kept |
| `ADR-15` | Diagnostics, schemas and compact plan summaries are the assistant's primary context; private source is not retrieved automatically | Lower cost, auditable, works offline | Kept |
| `ADR-16` | SCA 4.1 is the first standard and IRSA the second, added as a catalogue over the same model | IRSA first would target a nearer market but has no public tooling or test process found; SCA 4.1 has a known test authority and IRSA is reported to build on it | New (owner, 16 Dec 2026) |
| `ADR-17` | The model separates component definition, implementation (one per target kind), instance, execution domain and deployment; one model carries several deployments | The v0.1 schema put target and execution on the component. A component could not move, be reused or have several threads | New (review change 1) |
| `ADR-18` | The active target kinds are Linux, RTOS and FPGA; bare metal is reserved | Bare metal had no confirmed place in the SCA text, and an RTOS with a POSIX subset may host an SCA component directly (to be confirmed against Appendix B) | New (owner, 16 Dec 2026) |
| `ADR-19` | Board support is data. Adding a board changes no compiler, generator or runtime-core code. A pack and each transport carry a qualification no higher than their evidence | A board-specific backend per board does not scale and hides what is supported | New (owner, 16 Dec 2026) |
| `ADR-20` | Every connection has a link class. RPMsg carries control and events; data uses a shared-memory ring between CPU domains and AXI4-Stream toward the FPGA; registers use AXI4-Lite | Offering RPMsg for slot-rate data fails on hardware, late | New (review change 4) |
| `ADR-21` | The generated port API is loan / commit / cancel / send from the first version | Adding loans later changes every user's hook code | New (review change 2) |
| `ADR-22` | SCA interfaces are generated as code: IDL for the base interfaces and port interfaces, heap-free C++ abstract classes, and one adapter class per component over the runtime's component object | A lightweight C++ mapping chosen by WaveForge instead of the CORBA C++ mapping, which needs an ORB and dynamic memory. It is a platform-specific mapping to be reviewed against Appendix E | New (owner, 16 Dec 2026) |
| `ADR-23` | The host board pack runs the RTOS domain on the FreeRTOS POSIX simulator and the FPGA domain as RTL in Verilator, each as a process. Evidence has three tiers: host simulation, emulation, hardware | Swapping the transport on a single host process (v0.1) does not exercise the RTOS adapter or the RTL | New (review change 6) |
| `ADR-24` | FreeRTOS is the first RTOS port; Zephyr follows | The review suggested Zephyr first. FreeRTOS's POSIX simulator runs as a host process without further tooling, which the working model needs; the vendor status cited for Zephyr concerned a different core | New |
| `ADR-25` | Memory enforcement starts with a link-time wrapper around the allocator that counts calls from strict contexts after a freeze point; static analysis follows | Run-time evidence is cheap, executable and covers linked libraries. It cannot prove absence on paths the tests do not reach, so static checks remain planned | New |
| `ADR-26` | User code lives in a user directory outside the generated output tree (by default next to the model) | User files inside a disposable output tree invite loss | New |
| `ADR-27` | The FPGA backend generates its own AXI4-Lite register block and AXI4-Stream shell around a user core; one message is one stream packet in the software wire encoding | An external register-map generator was recommended and remains an option behind an adapter; generating directly keeps the working model free of extra dependencies | New |
| `ADR-28` | The first demonstration is on Linux: complete generated code structure, SCA interfaces, user guide and tests. The RTOS split and FPGA follow on the same model | Trying to gate the first demonstration on all three domains risks having nothing to show | New (owner, 16 Dec 2026) |

![System overview](diagrams/01-system-overview.svg)

## 5. Reference technology strategy

Build first-party: the model and schemas, the compiler and plan, the runtime, the generators and the evidence
gate. Reuse: compilers and build tools, the operating-system kernels, Verilator for RTL simulation, OpenAMP and
libmetal where a board supports them, vendor IP and board support. Do not build an ORB, a synthesis engine or a
kernel.

| Component | Use in v0.2 | Licence note |
|---|---|---|
| FreeRTOS kernel | RTOS domain on its POSIX simulator port; fetched by a script at a pinned release, not vendored | MIT (to be confirmed at the pinned version) |
| Verilator | RTL lint and simulation of the FPGA domain | LGPL-3.0 or Artistic-2.0 (tool, not linked into the product) |
| CMake, Ninja, GNU and Clang toolchains | Builds, cross-compilation | Tools only |
| Python with `jsonschema` and `jinja2` | Compiler and templates | Permissive |
| React, React Flow, Vite | Editor | Permissive |
| MCP Python SDK | MCP server of the agent layer | Permissive |

Licences are to be reviewed at the pinned versions before distribution, as v0.1 requires; nothing here is a
statement of licence compatibility. A software bill of materials and notices are release deliverables.

## 6. Open research and limitations

| Open item | Why it matters | Risk if wrong |
|---|---|---|
| SCA 4.1 Appendix B (POSIX profiles) was not read | Decides whether an RTOS component can be an SCA component directly or must sit behind a device proxy | The RTOS part's place in the product boundary changes; `09-SCA-conformance.md` assumes the proxy as the safe default |
| Appendix D (descriptor DTDs) and Appendix E (platform-specific mappings) were not read | Descriptors and the C++ mapping are written from knowledge of the standard | Element names, required attributes or the mapping need rework at gate 4 |
| The JTEL application requirements list was not reachable | The trace matrix cannot be reconciled with official tags | Applicability analysis is still to do; no row can be claimed |
| Whether a non-US company can obtain JTEL testing | The route to an assessment | A different assessor or a national scheme is needed |
| IRSA-001 was not read | IRSA is assumed to be a profile over the same model | A model decision could block IRSA; one reading task stays in gate 0 |
| The first boards are not chosen or bought | Packs stay illustrative without emulation or hardware evidence | No timing or hardware claim for any board |
| VIAVI capabilities are from summaries | The competitive gap may be smaller than stated | Positioning, not design |
| Latency figures are reported, from other people's boards | `ADR-20` rests on them | The default transport per link class may be over-cautious; it is a default, not a prohibition |
| Hosted model providers were not exercised | The assistant is tested with a mock provider | Provider adapters may need fixes on first live use |

At the time of writing the foundations of v0.2 exist (schemas, two board packs, the reference model, the compiler
core with 33 passing tests, the runtime interface header, the implementation contracts) and the work packages are
being implemented. The delivery status is in `docs/status.md` at the repository root.
