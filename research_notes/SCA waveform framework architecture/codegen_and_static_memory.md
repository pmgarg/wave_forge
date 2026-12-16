# Model-driven code generation for component-based embedded frameworks, and zero-dynamic-memory design in C and C++ (state as of 16 December 2026)

Reading notes for the report writer (not a separate section):

- Evidence grades used below. **[P]** = primary page fetched and read in this session (GitHub repositories and release pages). **[S]** = taken from a web-search result summary of the linked page; the page itself was not opened, so wording may be paraphrased. **[U]** = flagged as unverified or conflicting.
- GitHub release pages print day and month without a year for current-year entries. Where a date is written "(2026, year inferred)", the year was inferred from that convention and from surrounding dated releases; it was not printed on the page.
- Session limits that shaped coverage: (1) the shared web-search budget ran out part-way through, so several topics were never searched (listed in each Gaps block); (2) these hosts were not reachable from the session network and could not be fetched directly: `www.typefox.io`, `gcc.gnu.org`, `developer.arm.com`, `www.mathworks.com`. They need to be allowed in the session's network settings before a follow-up can read them. Facts attributed to those hosts come from search summaries only.
- Nothing in "Cited Findings" is from memory. Background knowledge that could not be sourced in this session is confined to "Gaps" and labelled as unverified.

---

## A1. Closest analogue frameworks: status in 2026, what is generated, how user code is kept separate

### Takeaway
NASA F Prime with FPP is the closest working analogue to the planned tool: a textual component/port/topology model generates C++ base classes, the user writes a derived class, and heap allocation is forbidden after initialisation. QP/QM, Lingua Franca (with its new heap-free `reactor-uc` runtime) and STM32CubeMX each demonstrate a different way of mixing generated and hand-written code, and the STM32CubeMX protected-region approach is the one with a visible record of lost user code.

### Cited Findings

**NASA F Prime (F´) and FPP**
- [S] F Prime v4.0.0 was released on 7 August 2025 as a major release that adopts CCSDS standards — [F Prime news](https://fprime.jpl.nasa.gov/news/2025/08/07/f-prime-v400-released)
- [P] Later releases on GitHub: v4.3.0 (20 Aug), v4.4.0 (30 Sep), v4.4.1 (07 Oct), v4.4.2 (04 Nov) (2026, year inferred) — [nasa/fprime releases](https://github.com/nasa/fprime/releases)
- [P] v4.3.0: deployments are modelled as FPP systems, topologies must use the `deployment` keyword and add a `system.fpp` file; generated code supports direct port calls; generated command handlers take non-primitive arguments by `const` reference — [nasa/fprime releases](https://github.com/nasa/fprime/releases)
- [P] v4.4.0: adds `Svc::WasmSequencer` (runs WebAssembly sequences, driven by two FPP state machines, takes a project-supplied memory allocator, needs a Rust toolchain to build); `Svc::ComAggregator` now sizes its buffer from an allocator; `Os::Mutex` and `Os::ConditionVariable` become compile-time selectable aliases — [nasa/fprime releases](https://github.com/nasa/fprime/releases)
- [P] v4.4.1 adds opt-in Linux task priorities so tasks can use real-time scheduling — [nasa/fprime releases](https://github.com/nasa/fprime/releases)
- [P] FPP compiler: v3.4.0 (28 Sep, latest stable; 2026, year inferred) upgrades the toolchain to Java 25 and Scala 3.9.0 with a revised native-image procedure. v4.0.0a1 (26 Oct, pre-release) is the "Initial template release": template support in spec, syntax and semantics, an `expand T { ... }` syntax, absolute qualified identifiers, and `fpp-format` renamed to `fpp-to-fpp` — [nasa/fpp releases](https://github.com/nasa/fpp/releases)
- [S] The FPP compiler produces C++ base classes from the model; the developer writes classes that derive from those base classes. For input ports and commands the base classes declare pure virtual methods, and a missing implementation is a compile error — [F Prime autocoded functions](https://fprime.jpl.nasa.gov/latest/docs/user-manual/framework/autocoded-functions)
- [S] The first generation step for a new component emits `MathSender.cpp-template` and `MathSender.hpp-template`, which the developer copies and fills in — [F Prime math-component tutorial](https://fprime-community.github.io/fprime-tutorial-math-component/docs/creating-components-1.html)
- [P] Memory rule, quoted: "Flight Software coding standards forbid dynamic memory allocation outside of system initialization." `Fw::MemAllocator` "is intended for use during initialization only"; a component's `setup()` method "should accept a reference to an `Fw::MemAllocator`" and `Topology.cpp` passes the chosen allocator. The shipped `Fw::MallocAllocator` "delegates to the C/C++ `malloc()` and `free()` functions" — [F Prime memory-allocation guide](https://github.com/nasa/fprime/blob/devel/docs/user-manual/framework/memory-management/memory-allocation.md)

**NASA cFS**
- [P] cFS Draco: v7.0.0 (26 Jan) and "cFS Bundle - v7.0.1" (14 May, marked Latest) are described as an "Open source release of the cFS framework bundle under the Apache 2.0 license"; v7.0.2-rc1 (22 Oct, pre-release) removes the Memory Manager App from the open-source bundle and adds an OSAL config for max CPUs on multicore platforms (2026, year inferred) — [nasa/cFS releases](https://github.com/nasa/cFS/releases)
- [S] NASA's cFS page still says Draco "is scheduled to release by December 2025", which is stale relative to the GitHub releases — [NASA cFS page](https://etd.gsfc.nasa.gov/capabilities/core-flight-system/)

**Quantum Leaps QP and QM**
- [P] QP/C releases: 8.1.3 (10 Mar), 8.1.4 (13 Apr), 8.1.5 (05 Aug), 8.1.6 (12 Nov), 8.1.7 (09 Dec) (2026, year inferred) — [QuantumLeaps/qpc releases](https://github.com/QuantumLeaps/qpc/releases)
- [P] QP/C is dual-licensed (GPLv3 or commercial). The "QP/C Extras" (QS tracing, QXK kernel, PC-Lint-Plus configs, test suite) are "licensed commercially only". SafeQP/C and SafeQP/C++ are commercial-only editions that remain "fully API- and functionally compatible" and come with "SafeQP Certification Kits" — [QuantumLeaps/qpc](https://github.com/QuantumLeaps/qpc)
- [P] QM "is freeware. It is free to download and free use, but is not open source." "QM models without a valid QP license certificate (assumed to be covered by GPL) can only generate up to 20 states." Platforms: Windows x64, Linux x64, macOS ARM64. The repository contains a `version-7.0.4` folder and `qm.xsd`/`qm7.xsd` schema files — [QuantumLeaps/qm](https://github.com/QuantumLeaps/qm)
- [S] QM revision history lists version 7.0.3 dated 2026-02-28; the 20-state cap in unlicensed mode started with QM 7 — [QM history](https://www.state-machine.com/qm/history.html), [QM licence](https://state-machine.com/qm/license.html)
- [S] The native `QMPool` can serve as the event pool or as "a fast, deterministic fixed block-size heap"; free blocks sit in a linked list; SafeQP keeps a redundant duplicate of the link for integrity checking; event pools must be initialised in increasing order of event size — [QP/C QMPool reference](https://state-machine.com/qpc/struct_q_m_pool.html), [QP/C++ qf_mem source](https://www.state-machine.com/qpcpp/qf__mem_8cpp_source.html)

**AUTOSAR**
- [S] AUTOSAR R25-11: the Classic Platform release overview is dated 2025-11-27 and supersedes R24-11; the release had about 1,900 incorporation tasks across the three standards; the ARXML Serialization Rules and the Classic Platform Methodology (ARXML to RTE and BSW code) are published for R25-11 — [CP release overview](https://www.autosar.org/fileadmin/standards/R25-11/CP/AUTOSAR_CP_TR_ReleaseOverview.pdf), [R25-11 available](https://www.autosar.org/news-events/detail/release-r25-11-is-now-available), [ARXML serialization rules](https://www.autosar.org/fileadmin/standards/R25-11/FO/AUTOSAR_FO_TPS_ARXMLSerializationRules.pdf), [CP methodology](https://www.autosar.org/fileadmin/standards/R25-11/CP/AUTOSAR_CP_TR_Methodology.pdf)

**ROS 2 and micro-ROS**
- [S] ROS 2 Lyrical Luth, the twelfth release, shipped in May 2026 (announced 22 May) as an LTS supported until May 2031, Tier 1 on Ubuntu 26.04; the announcement highlights `rosidl::Buffer` improvements for zero-copy GPU data transfer — [Lyrical Luth release page](https://docs.ros.org/en/lyrical/Releases/Release-Lyrical-Luth.html), [release announcement](https://discourse.openrobotics.org/t/ros-2-lyrical-luth-released/55021)

**Zephyr**
- [P] Zephyr 4.5.0 was released 28 Oct (2026, year inferred), marked Latest and supported until 28 October 2027; 4.4.2 (07 Aug) and 4.3.2 (30 Oct) are bugfix releases; the only LTS entry on the page is v3.7.3-rc1. The 4.5.0 notes list, among networking items, "an MCP server for AI agents" — [zephyr releases](https://github.com/zephyrproject-rtos/zephyr/releases)
- [S] Zephyr 4.4 release notes mention Zephyr SDK 1.0 — [Zephyr 4.4 release notes](https://docs.zephyrproject.org/latest/releases/release-notes-4.4.html)

**STM32CubeMX**
- [S] Hand-written code survives regeneration only between `USER CODE BEGIN`/`USER CODE END` markers; an ST moderator states code outside those blocks "is lost, by design". Protection covers only CubeMX-generated files, not user-added files or files from custom `.ftl` templates. Users report blocks being emptied after regeneration in CubeIDE 1.14.1 and after firmware-package updates; ST advises backing up before upgrading and regenerating — [ST forum: lost all code](https://community.st.com/stm32cubemx-mcus-29/i-lost-all-my-code-after-regeneration-using-cubemx-29195), [ST forum: 1.14.1 deletes user block](https://community.st.com/stm32cubeide-mcus-28/stm32cubeide-1-14-1-deletes-code-from-user-code-begin-end-block-128537), [ST forum: avoiding removal](https://community.st.com/stm32cubemx-mcus-29/avoiding-cubemx-to-remove-user-changes-to-original-code-154880)

**Eclipse Capella and Papyrus**
- [S] Capella 7.0.0 is dated 2024-04-17; the project metrics page lists 7.1.0 dated 2026-07-01 [U: not confirmed on a release page] — [Capella 7.0.0 review](https://projects.eclipse.org/projects/polarsys.capella/releases/7.0.0/review), [Capella metrics](https://metrics.eclipse.org/projects/polarsys.capella/)
- [S] Papyrus 7.0 is based on Eclipse 2025-06 and introduces new UML diagrams built on Sirius Diagram; Papyrus Software Designer generates C/C++, Java and Python — [Papyrus 7.0.0](https://projects.eclipse.org/projects/modeling.mdt.papyrus/releases/7.0.0/review), [Papyrus Designer code generation](https://gitlab.eclipse.org/eclipse/papyrus/org.eclipse.papyrus-designer/-/wikis/code-generation)

**AADL / Ocarina**
- [P] Ocarina "is an AADL model processor, it acts as a 'compiler' for AADL models", supports "AADLv2 language from AS5506C standard" plus the Behavioral, ARINC653 and EMV2 annexes, and generates code for the PolyORB-HI/Ada and PolyORB-HI/C runtimes and ARINC653 APEX. The citation block names v2021.1 (September 2021) — [OpenAADL/ocarina](https://github.com/OpenAADL/ocarina)

**SysML v2**
- [P] OMG formally adopted KerML 1.0, SysML 2.0 and Systems Modeling API and Services 1.0 as of 30 June 2025; the formal specifications "were updated editorially in March 2026 for submission to ISO". The pilot implementation provides Eclipse plugins and a Jupyter kernel under EPL-2.0 — [SysML-v2-Release](https://github.com/Systems-Modeling/SysML-v2-Release)
- [S] OMG's press release is dated 21 July 2025; formal documents carry September 2025 numbers (for example SysML 2.0 Part 1 formal/2025-09-03) — [OMG press release](https://www.omg.org/news/releases/pr2025/07-21-25.htm)
- [S] Commercial tools: Ansys SAM 2026 R1 (live textual display, SysML v2 REST API); CATIA Magic / Cameo 2026x Refresh1 released 26 June 2026 with a read-only textual view and a "SysML v2 Open API technology preview"; Sparx imports textual notation. These are vendor claims — [Ansys SAM 2026 R1](https://www.ansys.com/blog/advancing-mbse-ansys-sam-2026-r1), [No Magic 2026x Refresh1](https://docs.nomagic.com/VN/2026x-refresh1/sysml-v2-plugin-314180114.html), [Sparx SysML v2](https://sparxsystems.com/mbse/sysml2/), [OMG tool list](https://www.omg.org/sysml/sysmlv2/sysml-tool/)
- [S] Open-source parsers outside the Java pilot: OpenSysML (Go; claims 96 of 96 standard-library files parse), `sysml-v2-parser` 0.23.0 (Rust; changelog entries dated June 2026), SysML2.NET — [OpenSysML](https://pkg.go.dev/github.com/Open-MBEE/OpenSysML), [sysml-v2-parser changelog](https://docs.rs/crate/sysml-v2-parser/latest/source/CHANGELOG.md)
- [P] SysON is "web-based graphical modelers for SysMLv2", built on Sirius Web, EPL-2.0; it "will support the SysML v2 textual specifications as an exchange format" (stated as a plan) and is the core of SysML v2 editing in Papyrus — [eclipse-syson/syson](https://github.com/eclipse-syson/syson)

**Franca IDL**
- [P] Franca is "a textual language for specification of APIs", built on Eclipse EMF, Xtext and Xtend, licensed EPL-1.0, linked to CommonAPI C++ (GENIVI, now COVESA). The repository shows no releases, 84 open issues and 2 open pull requests — [franca/franca](https://github.com/franca/franca)

**Lingua Franca**
- [P] v0.11.0 (2025-12-05) introduced the preliminary `reactor-uc` runtime and code generator "particularly tuned for embedded platforms" and a `uC` target; v0.12.0 (2026-04-16) added a network abstraction layer and dropped ROS 2 support in the C++ target; v0.13.0 (2026-08-16) adds TLS and SST security for federated execution, a package system, transient federates, a Polyglot target mixing C and Python federates, and Protobuf serialisation — [lingua-franca releases](https://github.com/lf-lang/lingua-franca/releases)
- [P] LF is "a polyglot coordination language for concurrent and possibly time-sensitive applications"; "The logic of each reactor is written in one of a suite of target languages" (the README lists C, C++, Python and TypeScript) — [lf-lang/lingua-franca](https://github.com/lf-lang/lingua-franca)
- [P] `reactor-uc` is "the embedded runtime for micro-LF", offers "pre-allocated memory (no heap allocation at runtime)", supports Zephyr, RIOT, FreeRTOS, Raspberry Pi Pico, ESP-IDF, Patmos and POSIX, supports federated execution, is BSD-2-Clause, and has no tagged release — [lf-lang/reactor-uc](https://github.com/lf-lang/reactor-uc)
- [S] A paper on reactor-uc reports generated output about one-third the size of reactor-c with half the cyclomatic complexity, achieved by object-oriented C patterns and a macro-based interface that avoid dynamic allocation — [cfaed publication](https://cfaed.tu-dresden.de/publications?pubId=3912)

### Inferences
- F Prime is the reference design to copy for three of the tool's requirements at once: a small textual model with components, typed ports and a topology; a generation-gap split (generated base class, user-derived class, one-time implementation templates); and an "allocate only in `setup()` through an injected allocator" memory rule that is enforced by convention at the topology level.
- F Prime's new FPP 4.0 alpha "templates" (`expand T { ... }`) and v4.3 "FPP systems"/`deployment` keyword show the model language growing toward parameterised reuse and multi-deployment description, which is what a multi-processor FPGA + Linux + bare-metal waveform needs. Both are very recent and FPP 4.0 is still alpha.
- No analogue found covers the full heterogeneous target set (FPGA + Linux + bare-metal + RTOS on one board) from one model. F Prime, QP and LF are software-only; STM32CubeMX and Zephyr devicetree cover hardware configuration only. That gap is the tool's differentiator and also its main technical risk.
- Lingua Franca embeds target-language reaction bodies inside the model file, and QM keeps action code inside the model; both avoid the regeneration problem by having no separate hand-written file, at the cost of editing C inside a non-C file. This is an inference from the LF README statement above and from the QM `.qm` model format; the QM mechanism was not confirmed from a fetched page.
- QM's licence (freeware, closed, 20-state cap without a commercial certificate, EULA forbidding "similar competitive products") makes it a reference to study, not a component to embed.
- Ocarina's last cited version is 2021 and Franca shows no releases; both look like low-activity projects and are weak foundations for a new tool. This is an inference from repository signals, not a stated project status.

### Gaps
- Not researched because the search budget ran out: Simulink Embedded Coder (also `mathworks.com` is blocked), RAMSES, OMG IDL4 (version and building blocks), micro-ROS static-memory configuration, Zephyr devicetree/Kconfig generator internals, AUTOSAR RTE generator outputs and file split, cFS Electronic Data Sheet tooling. No sources found in this session for any of these.
- AUTOSAR R26-11: one unverified secondary page mentioned an R26-11 release event on 3 December 2026; not confirmed on autosar.org.
- FPP user's guide chapter on implementing components could not be fetched (guessed GitHub path returned 404), so the exact regeneration rules for `*.template.*` files are not confirmed from a primary page.
- Unverified background (researcher knowledge, no source fetched this session): AUTOSAR Classic generates `Rte_<Swc>.h` contract headers while runnables live in hand-written `.c` files that only call RTE macros; ROS 2 `rosidl` generators are EmPy-template based; Zephyr generates `devicetree_generated.h` and `autoconf.h` at build time into the build directory and never mixes them with user sources; Simulink Embedded Coder keeps custom code in S-functions, legacy-code wrappers and custom-code blocks. These should be checked before being stated as fact.

---

## A2. Separating generated code from hand-written code

### Takeaway
The documented consensus is to keep generated files and hand-written files physically separate (generation gap, or a `src-gen` directory regenerated by the build) and to treat protected regions as a fallback; the one large tool in this survey that relies on protected regions, STM32CubeMX, has a long forum record of lost user code.

### Cited Findings
- [S] Fowler's DSL catalogue describes Generation Gap as separating generated code from hand-written code through inheritance; generated code should never be edited by hand, otherwise it cannot be safely regenerated — [Fowler: Generation Gap](https://www.martinfowler.com/dslCatalog/generationGap.html)
- [S] The InfoQ model-driven best-practices article calls protected regions a relatively widespread breach of best practice: regions must be activated or code is lost, and the problem grows in teams when another developer has changed a region meanwhile. It recommends a separate directory such as `src-gen` with the generator run in the build, and says checking in generated code only makes sense when the generator cannot be integrated into the build — [InfoQ: MDD best practices](https://www.infoq.com/articles/model-driven-dev-best-practices/)
- [S] The Xtext Protected Regions project is marked discontinued and its README recommends the generation gap pattern when the target language supports inheritance — [xtext-protected-regions README](https://github.com/danieldietrich/xtext-protected-regions/blob/master/README.textile)
- [S] Dissent: a 2011 post by an Xtext user prefers protected regions in some cases because generation gap can add many base classes that exist only for tooling — [eclipsedriven blog](https://eclipsedriven.blogspot.com/2011/10/generation-gap-pattern-vs-protected.html)
- [S] EMF community practice: keep changeable logic in a separate method, using a "Gen"-suffixed generated method that a hand-written wrapper calls — [Eclipse forum thread](https://www.eclipse.org/forums/index.php/t/1086174/)
- [S] F Prime uses generation gap: generated base class with pure virtual handlers, user-derived implementation, missing handlers fail the compile — [F Prime autocoded functions](https://fprime.jpl.nasa.gov/latest/docs/user-manual/framework/autocoded-functions)
- [S] STM32CubeMX uses protected regions, and ST forum threads document lost code when code is outside markers, when the "Keep User Code when re-generating" option is off, and in some tool versions even inside markers — [ST forum: lost all code](https://community.st.com/stm32cubemx-mcus-29/i-lost-all-my-code-after-regeneration-using-cubemx-29195), [ST forum: 1.14.1](https://community.st.com/stm32cubeide-mcus-28/stm32cubeide-1-14-1-deletes-code-from-user-code-begin-end-block-128537)
- [P] F Prime v4.4.2 backported a build fix "so that CMake treats every FPP-to-dictionary output as a dictionary rather than C++ autocode", which shows generated artefacts are produced by the build system, not committed by hand — [nasa/fprime releases](https://github.com/nasa/fprime/releases)

### Inferences
- Recommended split for the new tool, derived from the findings above: (1) generated files live in a separate tree, are regenerated on every build, carry a "do not edit" header and are never merged; (2) user files are emitted once as a starting template (F Prime's `*-template` idea) and are never overwritten; (3) the contract between the two is checked by the compiler or linker, so a model change that adds a port produces a build error in the user file instead of a silent overwrite.
- In C++ the contract is a generated abstract base class with pure virtual handlers (F Prime). In C, where there is no inheritance, the equivalent is a generated header that declares handler prototypes plus a generated dispatch table; the user file defines the handlers and an unresolved symbol fails the link. Weak-symbol default handlers trade that link-time check for convenience and hide missing implementations, so they fit optional hooks only.
- Protected regions should not be the primary mechanism. If they are offered at all (for example in generated VHDL or device-tree fragments where inheritance does not exist), region identifiers must be stable model IDs, and the generator must refuse to run when a region present in the old file has no home in the new output.
- Model renames are the failure mode generation gap does not solve by itself: renaming a component orphans the user file. The tool needs stable element IDs in the model and a rename operation that moves user files, or a report of orphaned files.

### Gaps
- No 2024-2026 survey or experience report comparing these patterns was found; most written guidance located is from 2011-2012. The search budget ended before a dedicated query on golden-file tests, deterministic output and versioned templates could be run, so no sources were found for those practices.
- Unverified background (no source fetched): common practice is byte-deterministic generator output (sorted iteration, no timestamps), golden-file snapshot tests per template, a generator/template version stamped into each output header, and a three-way merge offered only for the one-time user stubs.

---

## A3. Single source of truth: textual DSL, JSON/YAML with schema, XML, or SysML v2; tooling in 2026

### Takeaway
SysML v2 is now a formal standard with growing but uneven tool support, which makes it a credible import/export bridge and a poor sole core for a small tool; among DSL toolkits Langium is the actively released option for a TypeScript/web stack, and schema-first formats (TypeSpec, CUE, Pkl) are all active but none is aimed at embedded component models.

### Cited Findings
- [P] SysML v2, KerML and the Systems Modeling API were formally adopted on 30 June 2025 and editorially updated in March 2026 for ISO submission — [SysML-v2-Release](https://github.com/Systems-Modeling/SysML-v2-Release)
- [S] Tool support is uneven: CATIA Magic's textual view is read-only and its Open API is a "technology preview" as of 26 June 2026; SysON states textual exchange as a plan — [No Magic 2026x Refresh1](https://docs.nomagic.com/VN/2026x-refresh1/sysml-v2-plugin-314180114.html), [eclipse-syson/syson](https://github.com/eclipse-syson/syson)
- [P] Langium releases in 2026: v4.2.1 and v4.2.2 (16 Apr), v4.3.0 (02 Jul), v4.4.0 (21 Sep) — [langium releases](https://github.com/eclipse-langium/langium/releases)
- [S] Langium 4.0 (31 July 2025) added multi-reference support, infix operator rules and a strict grammar mode — [TypeFox: Langium 4.0](https://www.typefox.io/blog/langium-release-4.0/)
- [S] TypeFox's 16 December 2025 post says Xtext and Langium come from the same school of thought and both hit performance limits at scale for different reasons; in March 2026 TypeFox announced Fastbelt, a Go-based DSL toolkit it claims outperforms both by orders of magnitude (vendor claim, no independent benchmark found) — [TypeFox: Xtext, Langium, what next](https://www.typefox.io/blog/xtext-langium-what-next/), [TypeFox blog feed](https://www.typefox.io/blog/rss.xml)
- [S] The most recent Xtext release notes found are 2.37.0 (November 2024) and include a call to action about securing long-term maintenance [U: a later release may exist] — [Xtext release notes](https://eclipse.dev/Xtext/releasenotes.html)
- [P] F Prime's FPP is a purpose-built textual DSL with its own compiler written in Scala (Scala 3.9.0, Java 25, native image builds) — [nasa/fpp releases](https://github.com/nasa/fpp/releases)
- [P] Franca IDL, an Xtext/Xtend-based interface DSL, shows no releases and 84 open issues — [franca/franca](https://github.com/franca/franca)
- [P] TypeSpec: `typespec-stable@1.19.0` released 09 Dec (2026, year inferred), with emitters for OpenAPI 3, JSON Schema and Protobuf in the same release train — [typespec releases](https://github.com/microsoft/typespec/releases)
- [P] Pkl 0.33.1 was released 2026-11-18 — [pkl releases](https://github.com/apple/pkl/releases)
- [P] CUE v0.18.0 (24 Nov; 2026, year inferred) is described as the first long-term support release; v0.18.1 followed on 16 Dec; no 1.0 release is listed — [cue releases](https://github.com/cue-lang/cue/releases)
- [P] QM stores models in `*.qm` files with published XML schemas (`qm.xsd`, `qm7.xsd`) — [QuantumLeaps/qm](https://github.com/QuantumLeaps/qm)
- [S] AUTOSAR keeps XML (ARXML) as the exchange format with a dedicated serialization-rules specification in R25-11 — [ARXML serialization rules](https://www.autosar.org/fileadmin/standards/R25-11/FO/AUTOSAR_FO_TPS_ARXMLSerializationRules.pdf)

### Inferences
- A layered arrangement fits the evidence best: (1) one canonical, versioned, schema-validated intermediate representation in plain JSON or YAML (diffable in Git, trivially readable by generators in any language, and directly usable as tool-call arguments or structured output for an LLM); (2) an optional human-friendly textual DSL front end, built with Langium, that compiles to that IR, following FPP's example; (3) SCA domain-profile XML (SAD, SCD, SPD, PRF) emitted as a generated artefact; (4) SysML v2 textual notation offered as import/export for customers who hold a systems model.
- XML as the hand-edited source is the weakest choice for diffs and reviews; AUTOSAR and SCA keep it as an interchange format written by tools.
- SysML v2 as the sole core would tie a small tool to a very large metamodel whose editors are still read-only or preview-level in places. The existence of independent Go, Rust and .NET parsers lowers the cost of an importer.
- Xtext should be avoided for a new start (maintenance concern, Java/Eclipse stack). Langium's main risk is the performance ceiling its own vendor acknowledges, which is unlikely to matter for waveform-sized models (tens to low hundreds of components).
- TypeSpec, CUE and Pkl are useful as the schema/validation layer for the IR (CUE and Pkl add constraints that JSON Schema cannot express, such as cross-field rules), but adopting one makes it a toolchain dependency for every user; JSON Schema plus custom semantic checks in the generator is the lowest-dependency option.

### Gaps
- LLM friendliness of DSL versus JSON-with-schema: no sources found; the planned search could not be run. Unverified background: models produce valid output more reliably for formats with a published JSON Schema and constrained decoding than for a novel DSL with few public examples, which favours a JSON/YAML IR as the LLM-facing surface.
- JetBrains MPS, tree-sitter and Protobuf/Buf plugins: not researched; no sources found in this session.
- OMG IDL4 as the interface-definition layer (relevant to SCA 4.1 PIM IDL): not researched here.

---

## A4. Visual editor technology in 2026

### Takeaway
Three credible routes exist: xyflow/React Flow (MIT, lightest, you build the model layer yourself), Eclipse GLSP (protocol-based diagram server with Theia, VS Code, Eclipse and web integrations), and Sirius Web (low-code modelling platform with a Java backend); tldraw and JointJS+ carry commercial licence terms that matter for a product.

### Cited Findings
- [P] xyflow releases on 10 Dec (2026, year inferred): `@xyflow/react@13.1.0`, `@xyflow/svelte@2.1.0`, `@xyflow/vue@2.1.0`, `@xyflow/system@1.0.2`; React Flow's current major is 13 — [xyflow releases](https://github.com/xyflow/xyflow/releases)
- [S] React Flow and Svelte Flow are MIT licensed; React Flow Pro is a paid subscription (Starter $169/month, Professional $289/month listed) for advanced examples, templates and attribution removal, not a licence for the library — [React Flow attribution](https://reactflow.dev/attribution), [React Flow Pro](https://reactflow.dev/pro)
- [P] Eclipse GLSP v2.6.0 (09 Feb), v2.7.0 (01 Jun), v2.8.0 (28 Aug), v2.9.0 (16 Dec) (2026, year inferred). v2.9.0 requires Node.js 24, Theia 1.75 or later and React 19, targets Eclipse 2026-09, and ships client, Java server, Node server, Theia, Eclipse and VS Code integrations plus Playwright test helpers — [glsp releases](https://github.com/eclipse-glsp/glsp/releases)
- [S] GLSP provides integration layers for web pages, Eclipse Theia, VS Code and Eclipse desktop; servers can be Java or Node with optional EMF integration — [Eclipse GLSP](https://www.eclipse.dev/glsp), [GLSP integrations](https://eclipse.dev/glsp/documentation/integrations/)
- [S] No ready-made GLSP-Langium synchronisation component was found. A 2026 MODELS Companion paper (Zhang, Hell, Zschaler, Bork) attaches Langium grammars to string attributes of graphical model elements with a backend that maintains one complete abstract syntax graph; a 2024 TU Wien thesis uses a model service to coordinate textual and graphical edits; EMF Cloud offers a Model Hub Langium integration — [KCL paper](https://kclpure.kcl.ac.uk/ws/files/384851745/main.pdf), [TU Wien thesis](https://repositum.tuwien.at/handle/20.500.12708/197412), [EMF Cloud Langium approach](https://eclipse.dev/emfcloud/documentation/langiumapproach/)
- [P] Sirius Web is "a framework to easily create and deploy studios to the web": Spring Boot backend (Java 21, Maven), React frontend (Node >= 24.20), PostgreSQL, licensed EPL-2.0 — [eclipse-sirius/sirius-web](https://github.com/eclipse-sirius/sirius-web)
- [S] Sirius Web 2026 releases: 2026.1 (bulk actions, cross-project search), 2026.3, 2026.5.0 (node decorators), 2026.7.0 (first public documentation site, SBOM publication) — [Obeo: Sirius Web 2026.5 and 2026.7](https://blog.obeosoft.com/what-s-new-in-sirius-web-2026-5-and-2026-7), [Sirius Web 2026.7.0 notes](https://docs.obeosoft.com/sirius-web/release-notes/2026.7.0.html), [Eclipse newsletter Feb 2026](https://newsroom.eclipse.org/eclipse-newsletter/2026/february/html)
- [P] Eclipse Theia v1.77.0 (05 Nov), v1.77.1 (02 Dec, upgrades Electron 44.9.1 to 45.4.1), v1.78.0 (11 Dec) (2026, year inferred) — [theia releases](https://github.com/eclipse-theia/theia/releases)
- [P] Tauri: the newest core entry is `tauri-v3.0.0-alpha.7` (13 Dec, pre-release; 2026, year inferred); the stable line is therefore still 2.x — [tauri releases](https://github.com/tauri-apps/tauri/releases)
- [P] tldraw SDK licence: the base grant says "Not to use the Software in Production Environments"; production use needs a trial or commercial licence with a licence key; "The Software may collect and transmit usage data to tldraw for license compliance purposes" — [tldraw LICENSE.md](https://github.com/tldraw/tldraw/blob/main/LICENSE.md)
- [S] JointJS+ is charged per developer; a cached pricing page dated 2026-03-22 lists $2,990 per developer (one-time) with $1,490/year optional updates, while another copy lists $3,490 and $1,690 [U: conflicting] — [JointJS pricing](https://www.jointjs.com/pricing), [JointJS licensing](https://www.jointjs.com/license)
- [S] Papyrus 7.0 moved its new UML diagrams onto Sirius, and SysON (SysML v2) is built on Sirius Web, so the Eclipse modelling ecosystem is converging on Sirius — [Papyrus 7.0.0](https://projects.eclipse.org/projects/modeling.mdt.papyrus/releases/7.0.0/review), [eclipse-syson/syson](https://github.com/eclipse-syson/syson)
- [P] QM, the closest commercial analogue, is a native desktop application for Windows, Linux and macOS, not a web tool — [QuantumLeaps/qm](https://github.com/QuantumLeaps/qm)

### Inferences
- For a product with a constrained diagram vocabulary (components, ports, connections, containers for cores/OS/FPGA), React Flow 13 gives the shortest path and the cleanest licence. The model, validation, undo/redo and persistence must then be built by the team, which is acceptable when the canonical model is a JSON IR and the canvas is only a view and editor of it.
- Diagram and text stay in sync most simply when the diagram never owns semantic data: the IR file holds components, ports and connections; a sidecar layout file holds only x/y positions keyed by stable element IDs; both the canvas and any text editor operate on the same in-memory model service. The 2024 thesis and 2026 paper above both centralise on one model service or one abstract syntax graph, which supports this design.
- GLSP is the better fit if the tool must live inside Theia or VS Code next to code editors and debuggers, and it comes with multi-host integrations already maintained. The costs are a client/server protocol and a quarterly release train with rising baseline requirements (Node 24, React 19).
- Sirius Web suits a team that accepts a Java/Spring/PostgreSQL server and wants a metamodel-driven low-code studio; it is heavy for a single-user desktop engineering tool and awkward to ship offline.
- Packaging: a VS Code extension with a webview reaches embedded developers where they already work; a Theia-based or Tauri/Electron desktop build serves air-gapped defence sites. Tauri 3 is still alpha, so Tauri 2.x or Electron are the stable shells today.
- tldraw should be excluded for a commercial product unless a licence is purchased, and its usage-data clause is a concern for defence customers.

### Gaps
- Rete.js, Node-RED-style editors, Blockly and JointJS open-source core: not researched; no sources found in this session.
- Theia AI, MCP and agent features: the release pages fetched do not describe them; not confirmed.
- Which canvas library specific comparable tools use (for example Vivado IP Integrator, MATLAB System Composer, Sirius Web's own diagram renderer): not found. The Sirius Web README does not state whether React Flow is used.
- Tauri versus Electron trade-offs for engineering tools: not researched.

---

## A5. Template and generator technology

### Takeaway
Little could be verified here: the only confirmed data point is that F Prime's generator is a real compiler (Scala, typed AST) and not a template engine; choices among Jinja2, Mustache, Tera, StringTemplate and Xtend remain an engineering judgement not backed by sources gathered in this session.

### Cited Findings
- [P] The FPP toolchain is a compiler implemented in Scala 3.9.0 on Java 25 and distributed as native images; it includes separate back ends such as FPP-to-C++ and FPP-to-dictionary, and `fpp-to-fpp` for formatting — [nasa/fpp releases](https://github.com/nasa/fpp/releases), [nasa/fprime releases](https://github.com/nasa/fprime/releases)
- [P] Franca recommends Xtend for writing generators — [franca/franca](https://github.com/franca/franca)
- [S] STM32CubeMX supports custom FreeMarker (`.ftl`) templates, and files produced from them are not covered by user-code protection — [ST forum: avoiding removal](https://community.st.com/stm32cubemx-mcus-29/avoiding-cubemx-to-remove-user-changes-to-original-code-154880)
- [S] reactor-uc deliberately moved complexity out of the code generator into the runtime ("object-oriented C patterns and a macro-based interface") to simplify generation — [cfaed publication](https://cfaed.tu-dresden.de/publications?pubId=3912)
- [S] Papyrus Software Designer generates C/C++, Java and Python from UML models — [Papyrus Designer code generation](https://gitlab.eclipse.org/eclipse/papyrus/org.eclipse.papyrus-designer/-/wikis/code-generation)

### Inferences
- The reactor-uc lesson applies directly: keep templates thin by putting as much behaviour as possible into a hand-written, tested runtime library (ports, queues, pools, timers, IPC transports) and generate mostly declarative glue (static instances, connection tables, pool sizes, handler prototypes). Thin templates are easier to review, to golden-test and to port to a second language.
- A two-stage generator is the safest structure: stage 1 validates and normalises the IR into a fully resolved "generation model" (every pool size, queue depth, ID and name computed, ordering fixed); stage 2 renders with logic-light templates. This keeps computation out of templates and makes C, C++, VHDL/Verilog, device-tree, CMake and linker-script back ends consume the same resolved data.
- Output should be post-processed by `clang-format` for C and C++ so template whitespace never causes diffs.

### Gaps
- No sources found comparing Jinja2, Mustache/Handlebars, Tera, StringTemplate, Xtend or typed AST builders; the search budget ended before this topic was queried.
- No sources found on multi-target generation practice for VHDL/Verilog wrappers, device-tree overlays or linker scripts from one model.
- Unverified background (no source fetched): Zephyr and ROS 2 both use Python-based generators (Zephyr scripts, rosidl with EmPy); Jinja2 is the most widely used engine in embedded code generators; StringTemplate enforces model-view separation by design.

---

## B1. What safety and coding standards say about dynamic memory

### Takeaway
Every standard located either bans heap use outright or bans it after initialisation: MISRA C (Dir 4.12, Rule 21.3) and MISRA C++:2023 (Rule 21.6.1, advisory) are the strictest, while NASA Power of Ten Rule 3, JSF AV Rule 206 and F Prime's flight rules allow allocation during initialisation only, and AUTOSAR C++14 A18-5-5 allows custom allocators that are deterministic.

### Cited Findings
- [S] MISRA C:2025 Dir 4.12: "Dynamic memory allocation shall not be used"; the rationale notes that if dynamic allocation is used, program behaviour must be shown to be predictable. Polyspace lists the checker as available since R2026b — [Polyspace: MISRA C:2025 Dir 4.12](https://www.mathworks.com/help/bugfinder/ref/misrac2025d4.12.html)
- [S] MISRA C:2025 Rule 21.3 is a Required rule banning the memory allocation and deallocation functions of `<stdlib.h>`; the checker flags `calloc`, `malloc`, `realloc`, `aligned_alloc` and `free` — [Polyspace: MISRA C:2025 Rule 21.3](https://www.mathworks.com/help/bugfinder/ref/misrac2025rule21.3.html)
- [S] Dir 4.12 and Rule 21.3 carry the same numbers in MISRA C:2012 and MISRA C:2023 — [Polyspace: MISRA C:2023 Dir 4.12](https://www.mathworks.com/help/bugfinder/ref/misrac2023d4.12.html), [Polyspace: MISRA C:2012 Rule 21.3](https://www.mathworks.com/help/bugfinder/ref/misrac2012rule21.3.html)
- [S] MISRA C++:2023 Rule 21.6.1 (Advisory): "Dynamic memory should not be used". It covers `operator new`/`delete`, `calloc`, `malloc`, `realloc`, instantiating a standard-library entity with `std::allocator`, and calling a library function that may allocate; it notes that dynamic memory may be used implicitly "when throwing exceptions or using C++ Standard Library classes". Use must be justified in documentation, and a project may reclassify the rule if the risks are addressed — [Polyspace: MISRA C++:2023 Rule 21.6.1](https://www.mathworks.com/help/bugfinder/ref/misrac2023rule21.6.1.html), [Sonar: M23_225](https://rules.sonarsource.com/cpp/tag/misra-advisory/M23_225)
- [S] MISRA C++:2023 Rule 21.6.2 (Required): dynamic memory shall be managed automatically — [Polyspace: MISRA C++:2023 Rule 21.6.2](https://au.mathworks.com/help/bugfinder/ref/misrac2023rule21.6.2.html)
- [S] AUTOSAR C++14 Rule A18-5-1: `malloc`, `calloc`, `realloc` and `free` shall not be used (they are not type safe and do not run constructors or destructors); overloaded `new`/`delete` or custom implementations do not violate it — [Polyspace: A18-5-1](https://de.mathworks.com/help/bugfinder/ref/autosarc14rulea1851.html)
- [S] AUTOSAR C++14 Rule A18-5-5: memory management functions shall ensure (a) deterministic behaviour with a worst-case execution time, (b) no fragmentation, (c) no running out of memory, (d) no mismatched allocations or deallocations, (e) no dependence on non-deterministic kernel calls. Classification differs between sources ("Required, Partially automated" versus "required, toolchain, partially automated") — [Polyspace: A18-5-5](https://www.mathworks.com/help/bugfinder/ref/autosarc14rulea1855.html), [A18-5-5 mirror](https://sbmueller.github.io/autosar_cpp_guidelines/A18-5-5.html)
- [S] NASA/JPL Power of Ten Rule 3: "Do not use dynamic memory allocation after initialization" — [Holzmann, Power of Ten](https://www.cs.otago.ac.nz/cosc345/resources/nasa-10-rules.pdf)
- [S] JSF AV C++ Rule 206: allocation/deallocation from/to the free store (heap) shall not occur after initialization; placement `new` may be used only in low-level memory management routines — [summary of JSF AV 206](https://aafeijoo.github.io/source/code/2015/03/10/memory-allocation-safety-critical.html)
- [P] F Prime: "Flight Software coding standards forbid dynamic memory allocation outside of system initialization." — [F Prime memory-allocation guide](https://github.com/nasa/fprime/blob/devel/docs/user-manual/framework/memory-management/memory-allocation.md)
- [S] AdaCore's Ada/SPARK guideline DYN04 expresses the same "allocate only during start-up" policy — [AdaCore DYN04](https://learn.adacore.com/courses/Guidelines_for_Safe_and_Secure_Ada_SPARK/chapters/guidelines/dynamic_storage_management/dyn04_minimal_dynamic_allocation_policy.html)

### Inferences
- Two compliance tiers map cleanly onto product options. Tier "strict" (MISRA C Dir 4.12 / Rule 21.3, MISRA C++ 21.6.1 without deviation): no allocator in the link at all, all storage static and sized by the generator. Tier "init-only" (Power of Ten 3, JSF 206, F Prime, AUTOSAR A18-5-5 with a deterministic allocator): one arena or injected allocator used during start-up, then locked. The generator should emit either from the same model, selected by a profile switch.
- MISRA C++:2023 21.6.1 explicitly names `std::allocator` instantiation and implicit allocation by exceptions and library classes. A `std::pmr` container backed by a static buffer still instantiates an allocator-aware container and may throw, so PMR needs a documented deviation under MISRA C++:2023; fixed-capacity containers (`std::inplace_vector`, ETL) fit the rule more directly.
- Fixed-block pools carved from static arrays satisfy AUTOSAR A18-5-5 points (a) to (c) by construction, which is why pool designs and not general allocators are the norm in the frameworks surveyed under B2.

### Gaps
- Primary MISRA texts are paywalled and `mathworks.com` could not be fetched; all MISRA wording above is from search summaries of Polyspace and Sonar pages. The category of Dir 4.12 in MISRA C:2025 (required or advisory) was not confirmed; titles of MISRA C:2025 Rules 22.1 and 22.2 and of MISRA C++:2023 Rules 21.6.3 to 21.6.5 were not retrieved.
- CERT C / CERT C++ memory rules, DO-178C and DO-332 guidance, ISO 26262-6 and IEC 61508-3 tables on dynamic objects: not found; the search budget ended before these queries ran. No rule numbers are given here for them on purpose.
- What MISRA C:2025 changed relative to MISRA C:2023 in this area: not found.

---

## B2. Static memory pool designs in C and reference implementations

### Takeaway
The reference implementations converge on one design: fixed-size blocks carved from a statically defined buffer, a free list threaded through the unused blocks, allocation under a short critical section with a non-blocking option, a high-water-mark statistic, and exhaustion reported to the caller.

### Cited Findings
- [P] Zephyr memory slabs: blocks are allocated "from a designated memory region"; `K_MEM_SLAB_DEFINE(my_slab, 400, 6, 8)` defines slab and buffer at compile time and `K_MEM_SLAB_DEFINE_STATIC` does so in private scope; "The memory slab keeps track of unallocated blocks using a linked list" using "the first 4 bytes of each unused block" on 32-bit platforms (8 bytes on 64-bit); fixed-size blocks avoid "memory fragmentation concerns"; a thread "can optionally wait" for a block; `k_mem_slab_num_free_get`, `k_mem_slab_max_used_get` (needs `CONFIG_MEM_SLAB_TRACE_MAX_UTILIZATION`) and `k_mem_slab_runtime_stats_get` expose usage — [Zephyr slabs.rst](https://github.com/zephyrproject-rtos/zephyr/blob/main/doc/kernel/memory_management/slabs.rst)
- [S] FreeRTOS heapless configuration is `configSUPPORT_STATIC_ALLOCATION 1` with `configSUPPORT_DYNAMIC_ALLOCATION 0`; all `heap_x.c` files must be removed from the build or a compile-time `#error` fires; `xTaskCreateStatic` takes caller-supplied TCB and stack buffers; queues, event groups, timers and semaphores have equivalent static-creation APIs — [FreeRTOS forum: converting to static](https://forums.freertos.org/t/steps-to-convert-a-dynamic-allocation-build-into-a-static-allocation-build/19931), [FreeRTOS forum: complete static application](https://forums.freertos.org/t/i-cannot-build-a-complete-static-application-bug-or-feature/9553), [xTaskCreateStatic](https://FreeRTOS.org/xTaskCreateStatic.html), [FreeRTOS static allocation demo](https://freertos.org/Documentation/02-Kernel/02-Kernel-features/09-Memory-management/04-Static-allocation-demo)
- [P] ThreadX `_tx_block_allocate`: "This function allocates a block from the specified memory block pool." The code takes the head of an available list under `TX_DISABLE`/`TX_RESTORE`, stores the owning pool pointer in the block header, and on an empty pool returns `TX_NO_MEMORY` immediately with `TX_NO_WAIT` or suspends the thread with a timeout. The immediate path has no loops (observation from the code, not a documented guarantee) — [ThreadX tx_block_allocate.c](https://github.com/eclipse-threadx/threadx/blob/master/common/src/tx_block_allocate.c)
- [S] QP: `QMPool` is a "fast, deterministic fixed block-size heap"; initialisation "uses a potentially long critical section" and is intended only for system start-up; minimum free count is available through `QF::getPoolMin()`; event pools are initialised in increasing block-size order; SafeQP stores a redundant duplicate of the free-list link — [QP/C QMPool](https://state-machine.com/qpc/struct_q_m_pool.html), [QP/C++ QMPool](https://state-machine.com/qpcpp/class_q_p_1_1_q_m_pool.html), [QP/C++ qf_mem source](https://www.state-machine.com/qpcpp/qf__mem_8cpp_source.html)
- [S] F Prime `Svc::BufferManager`: memory is supplied by an `Fw::MemAllocator` at set-up, the store's size is fixed at component initialisation and never exceeded by outstanding allocations; components request buffers through an allocate port and return them through a deallocate port, and must check buffer validity to handle allocation failure — [BufferManager SDD](https://fprime.jpl.nasa.gov/devel/Svc/BufferManager/docs/sdd), [F Prime buffer pool guide](https://fprime.jpl.nasa.gov/devel/docs/user-manual/framework/memory-management/buffer-pool)
- [P] lwIP defaults: `MEM_LIBC_MALLOC` 0, `MEMP_MEM_MALLOC` 0 (pools, not heap), `PBUF_POOL_SIZE` 16; `MEMP_OVERFLOW_CHECK` 1 checks each element when freed and >= 2 "checks each element in every pool every time"; `MEMP_SANITY_CHECK` verifies "there are no cycles in the linked lists"; freeing from interrupt context needs `LWIP_ALLOW_MEM_FREE_FROM_OTHER_CONTEXT` or deferral through `pbuf_free_callback` — [lwIP opt.h](https://github.com/lwip-tcpip/lwip/blob/master/src/include/lwip/opt.h)
- [P] DPDK: "A memory pool is an allocator of a fixed-sized object."; "The default mempool handler is ring based."; a per-core cache exists because each ring access "requires a compare-and-set (CAS) operation", so "each core has full access to its own cache (without locks) of free objects"; "In debug mode, cookies are added at the beginning and end of allocated blocks."; "All allocations that require a high level of performance should use a pool-based memory allocator." — [DPDK mempool guide](https://github.com/DPDK/dpdk/blob/main/doc/guides/prog_guide/mempool_lib.rst)
- [P] picolibc's general-purpose `malloc` is first-fit and its time "scales with the total number of in-use and free blocks", which is the non-determinism pools avoid — [picolibc build.md](https://github.com/picolibc/picolibc/blob/main/doc/build.md)

### Inferences
- A generated pool layer for the tool should copy the common shape: one pool per message type or per size class, storage as a `static` aligned array whose length is a generated constant, an intrusive singly linked free list, `alloc` that never blocks when called from an ISR, a block header carrying the owning pool (ThreadX) so `free` needs no pool argument, and a min-free/high-water counter (Zephyr, QP).
- Pool sizing can be computed from the model: for each connection, queue depth times the number of producers gives the worst-case number of live messages; the generator sums these per message type and adds a configurable margin. High-water marks reported at runtime then confirm or correct the model figure.
- Exhaustion policy must be a model attribute per port, with a small fixed set of choices seen in the references: return an error to the sender (F Prime, ThreadX `TX_NO_WAIT`), block with timeout (Zephyr, ThreadX), drop-newest or drop-oldest with a counter, or assert (QP for events without margin). Assert-on-exhaustion as QP's default is researcher background and was not confirmed from a source in this session.
- Debug builds should add canaries and free-list sanity checks (lwIP `MEMP_OVERFLOW_CHECK`, DPDK cookies); a safety profile can add a duplicated free-list link as SafeQP does.
- Per-core caches (DPDK) are relevant only to the Linux multi-core data path; on a single-core MCU a critical section is simpler and bounded.

### Gaps
- Lock-free pool designs (ABA handling, tagged pointers) and ISR-safety guidance for Zephyr `k_mem_slab_alloc` with `K_NO_WAIT`: the fetched page does not state ISR usage; not confirmed.
- FreeRTOS `heap_1` to `heap_5` comparison and Linux kernel slab/SLUB design: not researched.
- QP event-pool exhaustion behaviour and the `margin` argument of event allocation: not confirmed from a source in this session.

---

## B3. C++ approach: std::pmr, fixed-capacity containers, C++23/26, alternatives, toolchains

### Takeaway
`std::pmr` gives heap-free containers only when every resource is explicitly given `null_memory_resource()` as upstream, because the default upstream is the heap; fixed-capacity containers (C++26 `std::inplace_vector`, ETL) remove that trap entirely, and C++26 support is arriving in GCC 16 while the stock Arm GNU bare-metal toolchain is still on GCC 15.2.

### Cited Findings
- [S] `std::pmr::null_memory_resource()`: `allocate()` always throws `std::bad_alloc` and `deallocate()` has no effect; cppreference's example pairs a fixed buffer with the null resource as upstream so over-allocation fails loudly — [null_memory_resource](https://www.fi.muni.cz/~xvaclav/cppreference/en/cpp/memory/null_memory_resource.html)
- [S] `monotonic_buffer_resource` constructors without an upstream argument use `get_default_resource()`, which is normally the new/delete resource, so a buffer-only monotonic resource spills to the heap when the buffer is exhausted; it is not thread-safe; its destructor calls `release()` — [monotonic_buffer_resource](https://www.fi.muni.cz/~xvaclav/cppreference/en/cpp/memory/monotonic_buffer_resource.html), [libstdc++ memory_resource source](https://gnu.googlesource.com/gcc/+/3ba1b0ac7ccbe7b01811302dc1d50dcdbd7dc2ac/libstdc++-v3/src/c++17/memory_resource.cc)
- [S] PMR pitfalls reported in talks and articles: initializer-list elements are constructed with the default resource and `vector::push_back` can allocate unexpectedly; nested containers must themselves be PMR types for propagation (a plain `std::string` inside a `pmr::vector` uses the heap); a container must not outlive its memory resource; `polymorphic_allocator` does not propagate on copy the way `std::allocator` semantics suggest — [C++ evolution podcast ep. 245](https://cppstd-evolution.pages.dev/episodes/245), [Meeting C++ 2022 slides](https://meetingcpp.com/mcpp/slides/2022/Basic usage of PMRs for better performance8308.pdf), [O'Dwyer: allocator model](https://quuxplusone.github.io/blog/2023/06/02/not-so-quick-pmr), [PVS-Studio article](https://pvs-studio.com/en/blog/posts/cpp/1212/)
- [S] LWG issue 3637 leaves open questions about `memory_resource::allocate` semantics around `release()` — [LWG 3637](https://wg21.link/lwg3637)
- [S] A CppCon 2026 session addresses "heap pinning" (long-lived allocations interleaved with transient ones) and proposes PMR resources to segregate allocations by lifetime — [CppCon 2026 session](https://cppcon2026.sched.com/event/2RT66)
- [S] C++26: WG21 completed technical work at the March 2026 London meeting (reported vote 114 for, 12 against, 3 abstaining); contracts stayed in and reflection is in. The document then went to international ballot — [Sutter trip report March 2026](https://herbsutter.com/2026/03/), [The Register](https://theregister.com/2026/03/31/cplusplus26_approved/?td=rt-3a)
- [U] A Wikipedia snippet states the C++26 DIS ballot closed on 13 October 2026 "but failed to pass". This conflicts with the tone of the March reports and was not verified; ISO publication status of C++26 is unconfirmed as of these notes — [Wikipedia: C++26](https://en.wikipedia.org/wiki/C%2B%2B26)
- [S] `std::inplace_vector` is a C++26 header with feature-test macro value 202406L — [cppreference: inplace_vector](https://www.cppreference.com/w/cpp/container/inplace_vector.html)
- [S] GCC 16.1 is released (isocpp.org post, April 2026) and implements C++26 reflection P2996R13, enabled with `-std=c++26 -freflection`; the tracking bug is RESOLVED FIXED for 16.0 — [isocpp: GCC 16.1](https://isocpp.org/blog/2026/04/gcc-16.1), [GCC bug 120775](https://gcc.gnu.org/bugzilla/show_bug.cgi?id=120775)
- [S] libstdc++ carries `std::inplace_vector` on the GCC 16 branch with fixes still landing in September to November 2026 (deprecation warning PR127325, `try_` function updates per P3981R2 and P4022R0 proposed); reflection with `_GLIBCXX_DEBUG` has an open issue (PR124312) — [libstdc++ list Sept 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-September/067761.html), [libstdc++ list Oct 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-October/068089.html), [libstdc++ list Nov 2026](https://gcc.gnu.org/pipermail/libstdc++/2026-November/068297.html)
- [S] Arm GNU Toolchain 15.2.Rel1 is dated 17 December 2025 (GCC 15.2.1, binutils 2.45); xPack `arm-none-eabi-gcc` v15.2.1-1.1 followed on 3 March 2026; no 16.x Arm GNU Toolchain release was found — [xPack release note](https://xpack-dev-tools.github.io/arm-none-eabi-gcc-xpack/blog/2026/03/03/arm-none-eabi-gcc-v15-2-1-1-1-released/), [Arm community post](https://community.arm.com/support-forums/f/compilers-and-libraries-forum/57653/xpack-gnu-arm-aarch64-embedded-gcc-v15-2-1-1-1-released)
- [P] Arm Toolchain for Embedded (LLVM-based): release-22.1.0-ATfE (23 Mar) and release-23.1.0-ATfE (10 Sep; 2026, year inferred), based on LLVM 22.1.0 and 23.1.0 — [arm-toolchain releases](https://github.com/arm/arm-toolchain/releases)
- [P] Embedded Template Library: 20.47.1 (05 Apr), 20.48.0 (30 Jun, headlined "Support for C++26", adds `intrusive_avl_tree`, Bazel support, compile-time format checks), 20.48.1 (11 Jul), 20.49.0 (08 Sep, adds `etl::apply`, safe integer comparisons, structured bindings for `array`, fixes to `etl::expected`, `etl::span` and delegates) (2026, year inferred) — [ETL releases](https://github.com/ETLCPP/etl/releases)
- [S] ETL design statement: "All storage is allocated either at compile-time or on the stack; heap usage is entirely avoided"; containers are sized at compile time; it works with any compiler supporting C++03 or later — [ETL README](https://raw.githubusercontent.com/ETLCPP/etl/master/README.md)
- [S] MISRA C++:2023 Rule 21.6.1 counts instantiating a standard-library entity with `std::allocator` and implicit allocation by exceptions as dynamic memory use — [Sonar: M23_225](https://rules.sonarsource.com/cpp/tag/misra-advisory/M23_225)

### Inferences
- Rule set the generator should enforce for C++ output: (1) no default-constructed PMR containers; every container receives an explicit resource; (2) every `monotonic_buffer_resource` and pool resource is constructed with `std::pmr::null_memory_resource()` as upstream; (3) `std::pmr::set_default_resource(std::pmr::null_memory_resource())` is called first thing in start-up so any accidental default use traps; (4) nested element types are PMR types too; (5) resources are static objects owned by the component instance so they outlive all containers.
- With `-fno-exceptions`, the `bad_alloc` thrown by the null resource becomes a call to `std::terminate`/abort, which is an acceptable "trap" on a bare-metal target only if a generated fault handler records which pool overflowed. This consequence is reasoned from the cited throw behaviour and was not confirmed against a toolchain document.
- A practical default: fixed-capacity containers for message payloads and queues (ETL today on any toolchain; `std::inplace_vector` where a C++26 library is available), and PMR only where node-based or variable-shape containers are needed on Linux.
- Offering C++26-only features (reflection, `inplace_vector`) as the baseline is premature for bare-metal: the vendor Arm GNU toolchain is on GCC 15.2, C++26 ISO publication is unconfirmed, and libstdc++ fixes for `inplace_vector` were still landing in late 2026. C++20 as the generated-code baseline with optional C++23/26 profiles is the low-risk choice.
- C++26 reflection is relevant to the generator in one specific way: serialisation, port metadata and registration tables that the tool would otherwise generate as text could be derived in-language from annotated structs. Because support is new (GCC 16.1 behind a flag), it should be treated as a later optimisation.

### Gaps
- GCC 16 release notes and the libstdc++ C++26 status table could not be fetched (`gcc.gnu.org` blocked), so the exact list of C++23/26 library features in GCC 16 (for example `std::expected`, `std::mdspan`/`submdspan`, `std::function_ref`, `std::hive`) is not confirmed. libc++ C++26 status was listed by search but not read.
- `synchronized_pool_resource` and `unsynchronized_pool_resource` behaviour (oversized requests go to upstream, internal bookkeeping allocations): not sourced in this session.
- EASTL and Abseil fixed containers: not researched; no sources found.
- Unverified background (no source fetched; must be checked before publication): `std::function` has had no allocator support since C++17 and may heap-allocate large callables; `std::shared_ptr` allocates a control block unless created with `std::allocate_shared`; `std::pmr::string` uses the small-string buffer first and only then the resource; throwing an exception allocates through the C++ runtime (libstdc++ has an emergency pool); iostreams and locale initialisation allocate; `std::stable_sort` and `std::inplace_merge` may allocate temporary buffers; `std::thread` and `std::promise` allocate. C++26 adds `std::function_ref` (non-owning) which avoids the `std::function` problem.

---

## B4. Enforcement: proving no heap use

### Takeaway
The strongest proof on bare-metal and RTOS targets is structural: build so that no allocator is linked and any reference to `malloc`, `sbrk` or `operator new` fails the link; on Linux, where glibc cannot be removed, the realistic guarantee is "no allocation in the real-time path", enforced by Clang's `nonblocking`/`nonallocating` effect analysis and RealtimeSanitizer plus `mlockall` and pre-faulting.

### Cited Findings
- [S] Setting the heap size to zero in a linker script does not stop newlib's `_sbrk()` from using the free space between stack and data; removing the heap definition so that a `malloc` reference causes a linker error is the suggested approach — [MCU on Eclipse: no dynamic memory](https://mcuoneclipse.com/2022/11/06/how-to-make-sure-no-dynamic-memory-is-used/)
- [S] With newlib, `malloc` cannot simply be redefined; linker `--wrap` flags on the internal `_malloc_r` family are the known way to substitute or trap allocations — [Launchpad: own malloc](https://answers.launchpad.net/gcc-arm-embedded/+question/246548)
- [P] picolibc build options: `enable-malloc` (default `true`) "Include the malloc family of functions in the library"; `internal-heap` (default 0) fixed block for `sbrk`; `malloc-error-abort` "Calls abort when the allocation subsystem detects errors"; `malloc-small-bucket` places small allocations "in power-of-two buckets for constant-time malloc/free" — [picolibc build.md](https://github.com/picolibc/picolibc/blob/main/doc/build.md)
- [S] picolibc's author notes that developers of long-running embedded software avoid dynamic allocation because it is easier to prove `malloc` will never fail if `malloc` is not linked into the application; picolibc's `sbrk` needs `__heap_start` and `__heap_end` from the linker script — [picolibc 2021 notes](https://www.keithp.com/picolibc/picolibc-2021-notes.pdf), [picolibc linking.md](https://sources.debian.org/src/picolibc/1.8.10-3/doc/linking.md)
- [S] FreeRTOS with `configSUPPORT_DYNAMIC_ALLOCATION 0` emits a compile-time `#error` if a `heap_x.c` file is still in the build — [FreeRTOS forum](https://forums.freertos.org/t/i-cannot-build-a-complete-static-application-bug-or-feature/9553)
- [S] RealtimeSanitizer: build with `-fsanitize=realtime`; inside a function marked `[[clang::nonblocking]]`, a call to `malloc`, `free`, `pthread_mutex_lock` "or anything else known to have a non-deterministic execution time" raises an error with a stack trace (the documented example is `std::vector::resize` reporting an intercepted `malloc`). It shares the attribute with Clang's compile-time Function Effect Analysis and the documentation recommends using both. Runtime slowdown is described as negligible; `__rtsan::ScopedDisabler` and a suppressions file exist — [Clang RealtimeSanitizer](https://clang.llvm.org/docs/RealtimeSanitizer.html)
- [S] `mlockall()` locks the address space into RAM but "will not fault in non-present pages" by itself; stack should be pre-faulted before the time-critical section; with `MCL_FUTURE`, later `mmap`, `sbrk` or `malloc` can fail if the locked-memory limit is exceeded; unprivileged use needs `CAP_IPC_LOCK` — [mlock(2)](https://man7.org/linux/man-pages/man2/mlock.2.html), [Red Hat RT guide](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux_for_real_time/8/html/optimizing_rhel_8_for_real_time_for_low_latency_operation/assembly_using-mlock-system-calls-on-rhel-for-real-time_optimizing-rhel8-for-real-time-for-low-latency-operation)
- [S] `mlockall` forces global variables and arrays into RAM so later access does not page-fault — [Linux Foundation RT wiki](https://wiki.linuxfoundation.org/realtime/documentation/howto/applications/memory/mlockall_globals_sample)
- [S] Lazy library initialisation is a real hazard: a forum report describes a maths library allocating on first call after `mlockall`, causing page faults that a warm-up call did not fully remove — [Intel forum report](https://community.intel.com/t5/Intel-oneAPI-Math-Kernel-Library/How-to-Ensure-Full-MKL-Initialization-and-Memory-Allocation/m-p/1741064)
- [P] F Prime v4.4.1 added opt-in Linux real-time task priorities, and its memory rule keeps allocation inside `setup()`; this is a working example of the "initialise, then never allocate" model on Linux — [nasa/fprime releases](https://github.com/nasa/fprime/releases), [F Prime memory-allocation guide](https://github.com/nasa/fprime/blob/devel/docs/user-manual/framework/memory-management/memory-allocation.md)

### Inferences
- Layered enforcement the tool can generate into every project, strongest first:
  1. Bare-metal and RTOS, strict profile: link a C library without `malloc` (picolibc built with `enable-malloc=false`) or omit heap symbols so any allocator reference is a link error; add `--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free` (and the `_r` variants on newlib) pointing at a trap as a second net; define global `operator new`/`delete` as deleted or as a trap; configure FreeRTOS with dynamic allocation off.
  2. CI check on the final ELF: fail the build if the symbol table contains `malloc`, `_sbrk`, `operator new` and similar. This is cheap and catches library pull-ins.
  3. Static analysis: MISRA checkers for Dir 4.12 / Rule 21.3 / Rule 21.6.1, plus clang-tidy.
  4. Linux, init-only profile: all generated real-time entry points (port handlers, timer callbacks, scheduler loops) are emitted with `[[clang::nonblocking]]`; CI builds one configuration with Clang `-Wfunction-effects` and `-fsanitize=realtime` and runs the component tests.
  5. Linux runtime: generated start-up code calls `mlockall(MCL_CURRENT | MCL_FUTURE)`, pre-faults thread stacks and every pool, creates all threads before entering the real-time phase, and then sets a "heap locked" flag that an optional interposed `malloc` checks and reports on.
- On Linux, full zero-allocation is not provable because glibc, the dynamic loader and `pthread_create` allocate internally. The honest claim for Linux components is "no allocation after the generated `init` phase on real-time threads", backed by RTSan in CI. That thread creation and loader activity allocate is researcher background, not sourced here.
- The lazy-initialisation report implies generated start-up code should exercise every code path of third-party libraries once (warm-up calls) before locking, and that RTSan runs are needed to find the ones warm-up misses.

### Gaps
- Clang Function Effect Analysis page (`nonallocating`, `-Wfunction-effects`, introducing version) returned 404 at the guessed GitHub path; details are from the RTSan search summary only.
- clang-tidy checks (`cppcoreguidelines-no-malloc`, `hicpp-no-malloc`, `cppcoreguidelines-owning-memory`): the search could not be run and the guessed documentation path returned 404; names are from researcher memory and are unverified.
- GCC `-fanalyzer`, glibc malloc hooks (removed from the public API in recent glibc, unverified), `LD_PRELOAD` interposers, `mallopt`/`M_MMAP_THRESHOLD` and `M_TRIM_THRESHOLD` tuning for real-time processes: no sources found in this session.
- Consequences of `-fno-exceptions` and `-fno-rtti` on libstdc++ (for example `bad_alloc` becoming `abort`): not sourced.
- Whether picolibc's `tinystdio` `printf` path is allocation-free: the build document fetched does not say.

---

## B5. Zero-copy message passing between components

### Takeaway
iceoryx2 is the leading open zero-copy transport for the Linux side (v0.10.1, Rust core with C, C++ and Python bindings, loan-based publish/subscribe, request/response, events and blackboard), yet its bare-metal support is still proof-of-concept and FreeRTOS/ThreadX are only planned, so inter-core links to bare-metal or RTOS cores need the tool's own ring-buffer-over-shared-memory transport fed from static pools.

### Cited Findings
- [P] iceoryx2 releases: v0.9.1 (27 May), v0.9.2 (18 Jun), v0.9.3 (08 Jul), v0.10.0 (18 Sep: guaranteed event delivery, Flatbuffers payloads for pub-sub and request-response, musl 1.2.x support, work-in-progress ROS 2 gateway), v0.10.1 (20 Nov: bugfixes) (2026, year inferred) — [iceoryx2 releases](https://github.com/eclipse-iceoryx/iceoryx2/releases)
- [P] iceoryx2 describes itself as "the true zero-copy data plane" with "fast and reliable zero-copy and lock-free inter-process communication mechanisms"; publish/subscribe, request/response and blackboard are supported, events are available, pipeline is planned; bindings: C, C++ and Python maintained by the core team, C# and Delphi by the community, Go in progress; licence Apache-2.0 or MIT; commercial support from ekxide IO GmbH — [eclipse-iceoryx/iceoryx2](https://github.com/eclipse-iceoryx/iceoryx2)
- [P] iceoryx2 platform table: Linux (x86_64, aarch64, 32-bit) done at tier 2 with tier 1 as target; QNX 7.1/8.0 done at tier 3; Bare Metal proof-of-concept ("The event messaging-pattern does not yet work", "the memory usage is not yet optimized"); VxWorks proof-of-concept on a fork branch; FreeRTOS, ThreadX and RTEMS planned. No safety-certification claim appears on the page — [eclipse-iceoryx/iceoryx2](https://github.com/eclipse-iceoryx/iceoryx2)
- [S] iceoryx2 `no_std` builds are proof-of-concept, still use the `alloc` crate so the application must supply a global allocator, and need a custom entry point on bare metal — [iceoryx2 book: no_std targets](https://ekxide.github.io/iceoryx2-book/main/how-to/build-for-nostd-targets.html)
- [S][U] A one-byte out-of-bounds write in the C API service-hash getters is reported as CVE-2026-115232 affecting iceoryx2 0.6.0 to 0.10.0 and fixed in 0.10.1; seen only on an aggregator, not confirmed against the project's advisory — [Feedly CVE entry](https://feedly.com/cve/CVE-2026-115232)
- [P] Cyclone DDS shared-memory exchange "is based on" iceoryx (classic), built from the iceoryx `release_2.0` branch with `-DENABLE_ICEORYX=On` — [Cyclone DDS shared memory doc](https://github.com/eclipse-cyclonedds/cyclonedds/blob/master/docs/manual/shared_memory/shared_memory.rst)
- [P] zenoh-pico "targets constrained devices, offering a native C API", supports Unix, Windows, Zephyr, Arduino, ESP-IDF, MbedOS, OpenCR, Emscripten, FreeRTOS-Plus-TCP and Raspberry Pi Pico, with a separate STM32 ThreadX guide ("Set static bytepool size bigger than 25kB"); the README documents buffer-size tuning but no no-heap mode; licence EPL-2.0 or Apache-2.0 — [eclipse-zenoh/zenoh-pico](https://github.com/eclipse-zenoh/zenoh-pico)
- [S] ROS 2 Lyrical Luth highlights `rosidl::Buffer` for zero-copy GPU data transfer, and an `rmw_iceoryx2` binding exists — [Lyrical Luth announcement](https://discourse.openrobotics.org/t/ros-2-lyrical-luth-released/55021), [rmw_iceoryx2](https://github.com/ekxide/rmw_iceoryx2)
- [P] Zephyr 4.5.0 adds an experimental "Multimedia Pipeline (mpipe)" described as a framework for zero-copy media pipelines — [zephyr releases](https://github.com/zephyrproject-rtos/zephyr/releases)
- [S] F Prime passes `Fw::Buffer` handles obtained from `Svc::BufferManager` through allocate and deallocate ports, which is a loan-and-return pattern over a pre-sized pool — [F Prime buffer pool guide](https://fprime.jpl.nasa.gov/devel/docs/user-manual/framework/memory-management/buffer-pool)
- [P] DPDK's ring-based mempool with per-core caches is the high-throughput form of the same pattern on Linux — [DPDK mempool guide](https://github.com/DPDK/dpdk/blob/main/doc/guides/prog_guide/mempool_lib.rst)

### Inferences
- A single generated "loaned message" port API can hide all transports: `loan()` takes a block from the message type's static pool, the producer fills it in place, `send()` transfers ownership by enqueueing a handle (pointer or pool index) on the connection's queue, and the consumer `release()`s it back to the pool. The same API maps onto iceoryx2 loans on Linux, onto an SPSC ring in shared DDR or BRAM between a Linux core and a bare-metal core, and onto a plain in-process queue between threads.
- For Linux-to-bare-metal links on one SoC, the handle must be a pool index or offset and not a pointer, because the two sides map the shared region at different addresses; the pool and both ring buffers live in a reserved-memory region described in the device tree, which the tool can generate from the same model.
- SPSC rings need no locks and are the natural default because a model connection has one producer and one consumer; fan-in connections become MPSC and need either a per-producer ring or a CAS-based queue.
- iceoryx2 should be an optional Linux-side transport binding, not a hard dependency: it is pre-1.0, changes minor versions several times a year, and offers nothing usable yet on FreeRTOS, ThreadX or bare metal.
- zenoh-pico and DDS fit the "between boards / over network" role, not the zero-copy intra-board role.

### Gaps
- Cyclone DDS loan API details, PSMX plugin interface and type restrictions: the page fetched is only an index; not confirmed. Whether Cyclone DDS has an iceoryx2 PSMX plugin by 2026: not found.
- Zenoh shared-memory transport on Linux and zenoh-pico heap behaviour: not found.
- OpenAMP/RPMsg and libmetal as the conventional Linux-to-bare-metal transport on Zynq-class SoCs: not researched in this task; no sources gathered.
- Published lock-free SPSC/MPMC ring implementations and their verification status: not researched.
- iceoryx (classic C++) status in 2026 and any ASIL certification status of either iceoryx line: not found.

---

## B6. Should Rust be offered as a generated target alongside C and C++?

### Takeaway
The evidence supports Rust as an optional third back end planned from the start and delivered after C and C++: government guidance since 2023 pushes new code toward memory-safe languages, a safety-qualified toolchain exists (Ferrocene, with a certified `core` subset reaching ISO 26262 ASIL B in release 26.02.0), and the embedded Rust stack is heap-free by default.

### Cited Findings
- [S] CISA, NSA, FBI and partners published "The Case for Memory Safe Roadmaps" in December 2023; CISA/FBI's Product Security Bad Practices set 1 January 2026 as the date by which manufacturers of products in memory-unsafe languages should publish a memory-safety roadmap, with products ending support before 1 January 2030 exempt; coverage stresses that the guidance does not call for immediate migration from C/C++ to Rust and that new software should be written in a memory-safe language — [CISA: memory safe roadmaps](https://www.cisa.gov/case-memory-safe-roadmaps), [The New Stack](https://thenewstack.io/feds-critical-software-must-drop-c-c-by-2026-or-face-risk/), [TechRepublic](https://techrepublic.com/article/cisa-fbi-memory-safety-recommendations)
- [S] June 2025 CISA/NSA guidance states adopting memory-safe languages "offers the most comprehensive mitigation" against memory-related vulnerabilities — [CISA alert June 2025](https://www.cisa.gov/news-events/alerts/2025/06/24/new-guidance-released-reducing-memory-related-vulnerabilities)
- [S] Ferrocene toolchain qualification by TÜV SÜD: ISO 26262 ASIL D, IEC 61508 SIL 3, IEC 62304 Class C. A first subset of the Rust `core` library was certified to IEC 61508 SIL 2 in December 2025 for qualified targets including Armv7E-M and Armv8-A — [The Register](https://www.theregister.com/2025/12/04/rust_core_library_partly_polished/), [Ferrous Systems: libcore release](https://ferrous-systems.com/blog/ferrocene-libcore-news-release/), [Ferrous Systems: qualified Ferrocene](https://ferrous-systems.com/blog/officially-qualified-ferrocene/)
- [S] Ferrocene 26.02.0 (shown at embedded world 2026) extends the certified `core` subset to ISO 26262 ASIL B, adds certified panic hooks and rolls in Rust 1.91 and 1.92; this rests on one trade-press article — [eeNews Europe](https://www.eenewseurope.com/en/ferrocene-26-02-0-automotive-core-certification)
- [U] An Arm partner-catalogue page lists Ferrocene at IEC 61508 SIL 4, which conflicts with the SIL 3 figure in the TÜV SÜD-based sources; treat SIL 3 as the confirmed level — [Arm partner catalogue](https://www.arm.com/partners/catalog/ferrous-systems-gmbh)
- [P] Embassy "requires no dynamic memory allocation and runs on a single stack, so no per-task stack size tuning is required"; "Tasks get transformed at compile time into state machines that get run cooperatively"; HALs cover STM32, nRF52/53/54/91 and RP2040/RP23xx, with Espressif support in `esp-hal`; licence Apache-2.0 or MIT — [embassy-rs/embassy](https://github.com/embassy-rs/embassy)
- [P] `heapless` provides "`static` friendly data structures that don't require dynamic memory allocation", is licensed Apache-2.0 or MIT, and is guaranteed to compile with the latest two stable Rust releases — [rust-embedded/heapless](https://github.com/rust-embedded/heapless)
- [S] A mid-2026 survey reports heapless v0.9.1 landed on 20 August 2025 after nearly two years without a release, and describes RTIC as mapping tasks onto interrupt priorities with statically checked resource sharing — [Molloy: state of embedded Rust mid-2026](https://derekmolloy.ie/the-state-of-rust-for-embedded-development-in-mid-2026/)
- [P] Rust is already entering the reference frameworks: F Prime v4.4.0's `Svc::WasmSequencer` needs a Rust toolchain to build, and iceoryx2 is a Rust core with C and C++ bindings — [nasa/fprime releases](https://github.com/nasa/fprime/releases), [eclipse-iceoryx/iceoryx2](https://github.com/eclipse-iceoryx/iceoryx2)
- [P] iceoryx2 v0.10.1 fixed header generation for Rust 1.100.0, which indicates the stable Rust version in late 2026 — [iceoryx2 releases](https://github.com/eclipse-iceoryx/iceoryx2/releases)

### Inferences
- The architecture cost of keeping Rust possible is small if decided now: keep the IR language-neutral, keep the runtime library's concepts (pool, port, queue, timer, component lifecycle) free of C++-only idioms, and define the inter-component wire format and shared-memory layouts in the model and not in C headers. Then a Rust back end is one more renderer plus a `no_std` runtime crate.
- Rust's zero-heap story is stronger by construction than C++'s: a `no_std` crate without `alloc` cannot call an allocator at all, so the "prove no heap" step of B4 becomes a compile-time property.
- Reasons to defer Rust behind C and C++: existing SCA waveform code, vendor SDKs (Xilinx/AMD bare-metal BSPs, RTOS APIs) and SCA core-framework implementations are C and C++; mixed C/Rust builds across Linux, bare-metal and RTOS targets add toolchain work; the certified `core` subset is still partial.
- Government guidance makes a memory-safe option a selling point for defence radio customers, since a published memory-safety roadmap has been expected from vendors since 1 January 2026.

### Gaps
- No 2026 reporting was found on how the 1 January 2026 CISA roadmap date was applied, extended or revised.
- Rust in the Linux kernel (status in 2026) and Rust support in Zephyr, FreeRTOS and Xilinx/AMD bare-metal BSPs: not researched; no sources found in this session.
- Embassy and RTIC current release numbers: the repository pages fetched show none; a secondary blog names "Embassy 0.6" [U].
- DO-178C status for Ferrocene: one source mentions support for qualification efforts toward DAL C; no certificate was found.
- Safe C++ profiles, hardened libc++/libstdc++ and other C++ memory-safety responses that could serve as an alternative to adding Rust: not researched.
