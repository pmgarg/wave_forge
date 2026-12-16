# WaveForge Engineering Baseline v0.1: design review

Reviewed on 16 December 2026: `WaveForge_Engineering_Specification_v0.1.md` and `WaveForge_Engineering_Baseline_v0.1.zip` (eleven documents, two JSON schemas, a C transport header, a tool catalogue, two examples and two trace matrices). The single-file specification is the archive's documents joined together, with no differences.

## Verdict

The baseline is a sound design and should be kept. It does not need replacing with a new architecture. It needs eight changes, four of which should land before the schemas are frozen, because they are cheap now and breaking later.

Against the 29-point checklist from the earlier research report, the baseline gives the good answer on 14 rows, a partial answer on 14 and no answer on 1 (national variants such as IRSA). Of the five rows that signal structural problems, it passes four outright (source of truth, generated versus user code, memory claims, role of the LLM) and is partial on one (inter-core transport).

The largest finding is a gap between the baseline's own requirements and its own schema, not a wrong idea. The requirements describe the right component model; the schema that would be frozen does not implement it yet.

## What I checked

- Read every document, both schemas, the header, the tool catalogue and the examples.
- Ran the package's `check_package.py`: it passes and reports what `package-check.txt` records (78 requirements, 21 verification groups, 91 SCA starter rows, 9 draft tools).
- Compiled `transport_api.h` as C11 and as C++17 with warnings on: both clean.
- Recomputed the worked numbers: the 262-byte wire size, the 21,408-byte queue ledger and the golden vector `04 03 02 01 02 00 AA BB` are all correct.

Not checked: the baseline's external references (many of those hosts were blocked in this session), and anything about runtime behaviour, since the baseline contains no implementation and says so.

Where this review cites measurements or tool status from the earlier research, those came from search-result summaries, not from documents read in full. They are marked "reported".

## Where the baseline is stronger than my earlier report

These parts should be adopted as written. On each, the baseline is more careful than the architecture I recommended.

| Area | Baseline | My earlier recommendation | Take |
|---|---|---|---|
| Memory profiles | Four: `STATIC_ONLY`, `NO_HEAP`, `INIT_ONLY`, `MANAGED`, each with a scope | Two: strict and init-only | Baseline. It separates "no allocation calls at all" from "pool checkout allowed", and names the managed control plane honestly |
| Runtime language | One C11 runtime ABI on every target, C++ as typed wrappers | C++ base classes on Linux, C on bare-metal | Baseline. One runtime to test, and it works on RTOS and bare-metal unchanged |
| Wire format | Explicit little-endian codec, no raw struct ever crosses a link | Structs with size assertions and a layout hash | Baseline as the default. Keep a fixed-layout option only for same-SoC data links (see change 2) |
| SCA claim discipline | "SCA-targeting generator"; separate claims for tool, application and operating environment; 91-row matrix all `UNDETERMINED` | Traceability matrix, no certification claim | Baseline. Same position, worked out in more detail |
| Evidence | Independent verifier, signed evidence records, `BLOCKED` is never a pass | A five-tier test pipeline | Baseline's governance plus the tiers (see change 6) |
| Transports | Static-linked plugins with a versioned contract and `illustrative` / `experimental` / `qualified` levels | A fixed table of transports | Baseline. The qualification levels make "supported" mean something |
| Agent | `OFF` / `LOCAL` / `APPROVED_REMOTE`, no automatic fallback, per-run budgets, proposal-only writes | Off by default, propose-only | Baseline. Equivalent, with a fuller threat model |

## Changes needed before the schemas are frozen

Stage 0 of the roadmap ends with "frozen schemas". Each change below alters a schema or an ABI, so it belongs before that point.

### 1. Make the schema implement the component model the requirements describe

**What the baseline says.** Requirement WF-MODEL-03 (gate A, mandatory) says the model shall separate logical components, execution contexts, deployment targets and transport bindings. The schema does the opposite: a `component` object carries its own `target`, `execution`, `memory_profile` and `stack_bytes`. The definition / instance / implementation split and the `ExecutionContext` entity are listed as "planned extension" and left to open decision D12.

**Why it matters.**
- A component cannot be moved from Linux to the bare-metal core without editing the component itself, which is the product's main promise.
- A component type cannot be reused. The loopback example declares `Transform` and `Loopback` twice with identical ports.
- Each component has exactly one execution context. Your requirement was a configurable number of threads and a timer service inside the application.
- A `target` has no link to a board or processor cluster. Linux on the A53 cores and bare-metal on the R5 would be two unrelated targets, with nothing tying them to one chip, shared memory regions or an interrupt line. `Region` appears in the metamodel diagram but not in the schema.

**Change.** Give the schema five separate entities: component definition (ports, properties), implementation (one per target kind), instance, execution domain (board, processor cluster, cores, OS), and deployment (instance to domain, handlers to execution contexts). This is OpenCPI's specification-and-worker pattern and it is what WF-MODEL-03 already asks for. Resolve D12 before the freeze, not after.

### 2. Put buffer loaning in the port API now, even if version 1 copies

**What the baseline says.** Transport ABI v1 is copy-only: `try_send(state, data, len)`, and the transport schema fixes `ownership` to `copy`. A loan-based API is described as future work. Message fields cap at 65,535 bytes.

**Why it matters.** WF-RUN-09 promises that user hooks stay independent of the transport. The hook signatures (`sample_send`, `sample_on_receive`) are the part users write against. Adding loaned buffers later changes those signatures and therefore every user's code. Copying and re-encoding on every hop is also expensive for sample-rate data and transport blocks.

**Change.** Define loan / commit / release in the generated port API from the first version. The first transports can implement it by copying internally. For shared-memory data links between cores of one SoC, allow a fixed-layout buffer view guarded by the type hash, with the codec remaining the default everywhere else.

### 3. Bring SCA concepts into the model at gate A, and add IRSA and MHAL

**What the baseline says.** The schema fixes `profile` to `native`. A port carries one message type. SCA arrives at gate D, after FPGA. The baseline does say to run an SCA feasibility spike in stage 0, which is right.

**Why it matters.**
- SCA ports are interfaces with operations, and SCA components have configurable properties and a prescribed lifecycle. The schema has no properties and no interface kind. A native model frozen without them may not map onto SCA at gate D.
- IRSA is not mentioned anywhere. India's DRDO released IRSA 1.0 in October 2025 (reported), and no IRSA toolchain was found in the research. If your customers are in India, this is the nearest open market.
- MHAL and the MHAL On-Chip Bus are not mentioned. They are the established SCA route to FPGA and DSP parts, and their documented weakness (message contents left to each waveform) is exactly what a schema-driven generator fixes.
- The plan depends on a "qualified external Core Framework". The only actively marketed SCA 4.1 Core Framework the research found belongs to VIAVI, which the baseline names as its strongest direct competitor.

**Change.**
- Make the stage 0 spike produce a written mapping: message port to SCA interface, native lifecycle to SCA lifecycle, properties, and where the bare-metal and FPGA parts sit behind a device proxy.
- Add properties and port interface kinds to the schema at gate A.
- Treat SCA 4.1 and IRSA as separate catalogues over one model, SCA 4.1 first (see the recorded decision below).
- Record the Core Framework supplier as an explicit risk, with a small Lightweight-profile runtime of your own as the fallback.

### 4. Give each kind of link a default transport and a richer delivery vocabulary

**What the baseline says.** RPMsg and the shared DDR / BRAM adapter are listed side by side for the same gate, with no rule for choosing. Overflow policy is `return_full` or `drop_new`.

**Why it matters.** Reported measurements put RPMsg between the Linux and real-time cores at roughly 2 to 160 µs with high variability, and one industrial study judged OpenAMP unsuitable below 30 µs. A user who picks RPMsg for slot-rate MAC data will find out on hardware. Periodic telecom data also needs "keep the newest" and "drop if late", which the vocabulary cannot express.

**Change.**
- Add a link class to connections: control, data, or event.
- Default control to RPMsg and data to a shared-memory ring with a doorbell interrupt, or DMA toward the FPGA.
- Have the validator warn when a data link with a declared deadline is bound to RPMsg, and reject any message larger than the negotiated RPMsg buffer.
- Add `drop_oldest`, `keep_latest` and a per-message deadline.
- Add a MAC-to-PHY link template modelled on Small Cell Forum FAPI: a configuration plane, a slot-synchronous data plane, the PHY as timing master, and late messages dropped and counted.

## Changes to the plan

### 5. Bring the cross-domain link forward and lighten gate A

Gate A carries 47 of the 78 requirements as mandatory, including the sandboxed tool runner, signed packs, tamper-evident audit, role separation and the editor. Its demonstration is three Linux threads exchanging messages over an in-process queue. The cross-core link first appears at gate B, the FPGA at gate C and SCA at gate D.

The in-process demo is the part with the least novelty; NASA's F Prime already does it. The part no existing tool does is the generated link between Linux, a bare-metal core and the FPGA. With the current order, the idea is not tested until most of the governance machinery is built.

**Change.** Split gate A in two. The first half is the command-line tool, model, generator, runtime, memory checks and host demo. Then build one thin slice across all three domains (Linux to bare-metal core to an FPGA register block) before the editor and the hardening. Keep the cheap invariants from day one: no overwrite of user code, deterministic generation, heap checks. Move the namespace sandbox, signed evidence store and role separation to pre-release. This is my judgement on sequencing, not a research finding.

### 6. Add an emulation tier so cross-core work is not blocked on a board

The baseline's simulator runs generated code natively on the host with the transport swapped out, and it rules that missing hardware means `BLOCKED`. That is honest, but it leaves remoteproc, RPMsg and device-tree glue untestable in continuous integration.

**Change.** Add a tier between host simulation and hardware: full-system emulation of Linux on the A53 cores with firmware on the R5. Renode and AMD's QEMU fork are both reported to run this configuration with RPMsg traffic. Emulation evidence checks function only and never substitutes for hardware timing, which fits the baseline's existing rule.

### 7. Name what is reused, and derive board packs from the vendor's hardware description

The baseline is deliberately tool-neutral ("candidate", "approved vendor flow"). Board packs are signed manifests, but nothing says how board facts get into one. That leaves twelve open decisions and a real chance of building things that exist.

**Change.**
- Derive board packs from the Vivado hardware export through AMD's System Device Tree generator and Lopper, and export Lopper domain descriptions so the vendor flow produces the per-domain device trees. AMD removed XSCT in 2026.1 and lists winter 2026 as the last PetaLinux release (both reported), so the adapters should target the Vitis Python API and the Yocto-based flow.
- Reuse an existing register-map generator (hdl-registers or PeakRDL) behind an adapter instead of writing one.
- Put Zephyr ahead of FreeRTOS: AMD lists Zephyr on the Cortex-R52 as production (reported). Confirm its status for the real-time cores of the board you choose.
- Declare each shared memory region once and emit it to the device tree, linker script, memory-protection setup and C constants. The baseline validates these against each other; generating them from one declaration removes the mismatch at source.

### 8. Fix the agent tool catalogue

**What the baseline says.** The catalogue has nine tools: `model_slice`, `validate`, `resource_report`, `profile_lookup`, `symbol_query`, `interface_diff`, `build`, `test` and `proposal_create`.

**Gaps.**
- No tool searches or fetches the component and transport catalogue. Your requirement was to expose known components as tools so the agent composes them instead of inventing them.
- Model edits go through one free-form patch in `proposal_create`. Typed operations are easier for a model to get right and easier to validate per call.
- Every tool returns `summary` as an untyped object.
- The per-run limits do not fit together: 12,000 input tokens for the whole run, but a 256 KiB cap on tool output, which is several times that budget. Nothing says how results are trimmed before they reach the model.
- Drafting an architecture from a prose description is not among the agent's roles. It is the most useful thing an LLM can do for a new user of this tool.

**Change.**
- Add `catalogue_search` and `catalogue_get`.
- Add typed edit operations (`add_component`, `connect_ports`, `set_property`, `bind_transport`) with a dry-run mode that assemble the proposal.
- Type each tool's result.
- Set a per-tool result limit that fits the token budget.
- Add a schema-constrained "describe it, get a draft model" flow that always re-runs the validators.
- Keep the system prompt and tool list byte-stable so provider prompt caching applies.

## Smaller additions

- **PMR:** set the process default memory resource to the null resource at start-up, so a forgotten allocator fails loudly. The baseline says never to rely on the default but does not trap it.
- **MISRA C++:2023:** Rule 21.6.1 is reported to count allocator-aware containers as dynamic memory, so PMR needs a documented deviation for customers who apply that standard. MISRA is not mentioned in the baseline.
- **Heap checks:** add Clang's `[[clang::nonblocking]]` attribute and RealtimeSanitizer on Linux real-time threads, and build the bare-metal C library without `malloc` so any reference fails at link time.
- **Renames:** add a rename operation that moves user files with the element. The baseline flags orphans but does not prevent them.
- **Wire types:** version 0.1 has integers, booleans and bytes only. MAC and PHY messages need enums, fixed arrays and nested structures before gate B.
- **FPGA:** generate HDL record definitions from the same message schema as the C codec.
- **Regulation:** add the EU Cyber Resilience Act to the SBOM and SSDF work already planned; its main obligations are reported to apply from December 2027.

## Checklist scorecard

| # | Decision | Baseline | Note |
|---|---|---|---|
| 1 | Source of truth | Good | Canonical JSON, layout separate, SCA XML an output |
| 2 | Diagram and text consistency | Partial | Stable IDs; no rename operation |
| 3 | Generated versus user code | Good | Separate trees, ownership manifest |
| 4 | Component model | Partial | Required in the SRS, absent from the schema (change 1) |
| 5 | Hardware and domain description | Partial | Vendor exports required; derivation not specified (change 7) |
| 6 | Inter-core transport | Partial | Both transports listed, no control / data rule (change 4) |
| 7 | Shared memory | Partial | Sound principles; regions validated, not generated |
| 8 | Wire format | Good | Explicit codec, type hash, versioning |
| 9 | Boot and readiness | Partial | Start order and peer epochs; no boot manifest |
| 10 | PS-PL interface | Partial | Modelled; register generator not named |
| 11 | Timing | Partial | Measured-only claims; no MAC-PHY template or late policy |
| 12 | RTOS abstraction | Good | Own static abstraction, capability-gated |
| 13 | Memory claim | Good | Scoped per profile; no whole-Linux claim |
| 14 | PMR use | Good | Null upstream, fixed-capacity default |
| 15 | Heap-freedom evidence | Good | AST, link, runtime and configuration checks |
| 16 | SCA mapping | Good | Explicit profile and boundary; MHAL missing (change 3) |
| 17 | Compliance wording | Good | No conformance claim anywhere |
| 18 | National variants | Missing | IRSA not mentioned (change 3) |
| 19 | Role of the LLM | Good | Deterministic first; advisory only |
| 20 | Agent optionality and deployment | Good | Three modes, no fallback |
| 21 | Tool and MCP packaging | Partial | Few typed tools; catalogue and edit tools missing (change 8) |
| 22 | Agent security | Good | Broker, isolation, threat table |
| 23 | Cost control | Good | Rule router, caching, budgets |
| 24 | Verification pipeline | Partial | No emulation tier (change 6) |
| 25 | FPGA scope | Good | Wrappers only; timing and CDC separate |
| 26 | Platform security | Partial | Trust boundaries; no isolation or secure-boot outputs |
| 27 | Third-party choices | Partial | Careful policy, few named choices (change 7) |
| 28 | Scope and roadmap | Partial | Narrow first target; differentiator arrives late (change 5) |
| 29 | Regulation | Partial | SBOM, SLSA, SSDF; no Cyber Resilience Act |

## The merged architecture

No new architecture is needed. The recommended design is the baseline with these amendments:

1. **Model:** the baseline's canonical JSON model, with definition / implementation / instance / execution domain / deployment as separate entities, multiple execution contexts per component, properties, and interface kinds.
2. **Runtime:** the baseline's C11 ABI and four memory profiles, with a loan-based port API from version 1.
3. **Links:** the baseline's plugin contract, plus link classes with default transports, deadline-aware delivery policies and a FAPI-style MAC-to-PHY template.
4. **Platform:** board packs derived from the vendor hardware description through System Device Tree and Lopper; an existing register-map generator; Zephyr first.
5. **SCA:** the baseline's claim discipline and external Core Framework first, plus a stage 0 mapping document for SCA 4.1, MHAL-style device proxies, IRSA as a second catalogue after the SCA gate, and an own Lightweight runtime as the fallback.
6. **Verification:** the baseline's evidence gate, plus an emulation tier.
7. **Agent:** the baseline's modes, broker and budgets, plus catalogue and typed edit tools and a prose-to-draft-model flow.
8. **Roadmap:** a thin three-domain slice before the editor and the governance hardening.

## Decision recorded: SCA 4.1 first, IRSA second

The owner decided on 16 December 2026 that SCA 4.1 is the first standard and IRSA the second. What this fixes:

- **Catalogue order.** The stage 0 mapping document, the schema additions in change 3 (properties, interface kinds) and the first standards backend all target SCA 4.1. The baseline's 91-row starter matrix, built from the JTEL application requirements list, stays the working trace.
- **IRSA as data, not code.** IRSA becomes a second catalogue after the SCA backend passes its gate. To keep that cheap, nothing SCA-specific is hard-coded in the core model or generator: profiles, units of functionality, requirement tags and descriptor rules are loaded from a versioned catalogue. IRSA 1.0 is reported to be built on SCA 4.1, so most of the mapping should carry over, but that is not confirmed.
- **One cheap IRSA task stays in stage 0.** Read IRSA-001 once and list where it departs from SCA 4.1. The aim is only to avoid a model decision that blocks IRSA later; no IRSA implementation is planned before the SCA gate.
- **Test authority.** The authority that matters first is JTEL. Whether a non-US company can obtain JTEL testing was not found in the research, so confirm it early. Until an assessment exists the product stays an "SCA-targeting generator", as the baseline already says.
- **Core Framework supplier.** With SCA first, the dependency on an external SCA 4.1 Core Framework (change 3) becomes the earliest commercial risk. Open that conversation, or decide on an own Lightweight-profile runtime, during stage 0.

## Later decisions

The owner then decided to move SCA to the front of the roadmap, to make boards addable, and to focus on Linux, RTOS and FPGA interfaces. Those decisions, the revised roadmap and the resulting changes to the baseline are in `WaveForge revised architecture and roadmap.md` in this folder. Where that document and the roadmap advice in change 5 above differ, that document wins.

## Decisions still open

- **Which specific boards?** The owner has confirmed the Zynq UltraScale+ class as the first family (baseline decision D01). The two boards within it are suggested in the revised architecture document and still to be confirmed.
