# Review 04: requirements and claims

Independent review for the product owner. I did not write any of WaveForge. Every verdict below
rests on something I ran or opened myself on 16 December 2026 between 16:15 and 16:56 UTC; a
sentence in a project document was never taken as evidence. Experiments are listed in section 9
(E01 to E30) and were run on copies under `/tmp/claude-0/s/343991668916/scratchpad/review4/`.
I changed nothing in the repository except this file, `assets/04/rtm-reviewed.csv` and the
screenshots under `assets/04/`.

**The repository moved during the review.** Commits `5c0036d`, `030f94f`, `12b4398`, `813b70c`,
`4fa8028`, `fcf9b72`, `719965f`, `613749d` and `73a3dd1` landed while I worked, and from 16:48 the
working tree again held uncommitted changes to the runtime and the generators. Each result names the
time it was measured. Finding B2 is about this.

Not done by me: no call to a hosted LLM (no key, and project data must not leave the machine), no
hardware, no Vivado, no official SCA files. Security depth is in `03-security.md`, not repeated.

## 1. Executive summary

- **Show:** the reference waveform on Linux with `scripts/demo.sh`: 36 tests, 2000 of 2000 PDUs, heap violations 0.
- **Show:** the same model on Linux + FreeRTOS simulator + Verilator PHY; `zcu102` cross-build; `wf pack new`.
- **Show:** the studio on the reference model (four deployments); agent checks, proposals, MCP server.
- **Do not claim** "SCA compliant": the output is SCA-shaped and unvalidated; the running waveform holds no SCA symbol.
- **Do not claim** anything on a real board, bare metal, IRSA, or an LLM assistant that has run live.
- **Do not claim** PMR for STL as delivered, or a proof of zero allocation (calls inside the C library are unseen).
- **Fix 1:** freeze the tree. In 40 minutes the demo script failed twice (still failing at 16:56) and the suite went from 0 to 2 failures.
- **Fix 2:** do not draw a new waveform live: Run waits 60 s, then shows "failed"; library components have no logic.
- **Fix 3:** rebuild the document zip: built at 15:50, calls most parts "being implemented", matrix all NOT_RUN.
- **Fix 4:** walk the new-model path of the studio after the freeze: error page at 16:42, gallery at 16:52, Generate crashed.
- Owner's 27 requirements: 14 met, 10 partial, 2 not met (bare metal, IRSA), 1 not verifiable here (live LLM).
- Traceability matrix, 121 rows: 81 PASS, 28 PARTIAL, 9 NOT_RUN, 3 BLOCKED, 0 FAIL.
- Findings: 2 blockers, 10 major, 13 minor, 9 notes. Last all-green state I saw: 16:18 to 16:19 (`5c0036d`).

## 2. The owner's requirements

Status values: MET, PARTIAL, NOT MET, NOT VERIFIABLE HERE.

| # | Requirement (owner's words, shortened) | Status | Evidence I produced |
|---|---|---|---|
| 1 | Drag-and-drop framework: pick, drag, drop, link | MET | E13: new component dialog, three components dragged from the palette, two connections drawn, saved, generated (109 files), built, run. Screenshots `studio-B-01` to `studio-B-08` |
| 2 | Component types Linux, RTOS, FPGA | MET (host simulation) | E01, E03, E04; schema accepts exactly `linux`, `rtos`, `fpga` (E09) |
| 3 | Component type bare metal | NOT MET | E09: `target_kind: baremetal` is refused by the schema. Stated as deferred in the SRS (WF-RUN-04) |
| 4 | Define architecture and interfaces, including Linux interfaces | MET | Types tab adds messages and interfaces (E14, `studio-C-01-types.png`). `local_queue`, `direct`, `shm_ring`, `unix_socket` all carry traffic in tests I ran (tests/native relay fixture, tests/runtime) |
| 5 | PS-PL interfaces | PARTIAL | AXI4-Stream message path and AXI4-Lite register block are generated and pass in Verilator (E04, tests/fpga 63 passed). No CPU-side register access code, no DMA or UIO driver, Vivado script never run (M8) |
| 6 | Framework generates APIs, interface APIs, function skeletons; user writes the core logic | MET | E01, E06: generated `gen/`, user files created once and never overwritten; edited generated file is refused (exit 4) |
| 7 | Example: Linux app + MAC on RTOS + FPGA part | PARTIAL | E04: three processes on the host, 2000 of 2000, `loop_count` 2000 read from the simulated register. RTOS is the FreeRTOS POSIX simulator, FPGA is Verilator. On `zcu102`: cross-compile only (E05) |
| 8 | Threads and a timer service provided by the framework | MET | tests/runtime (contexts, periodic timers, skip and coalesce) pass on POSIX and on the FreeRTOS simulator; reference waveform uses four contexts and timers (E01) |
| 9 | Zero dynamic memory: static pools in C | MET, with a limit | tests/runtime pool tests; runtime objects reference no allocator; E07: a `malloc` in a strict handler gives 4000 violations and fails the run. Limit: M4 |
| 10 | PMR for STL containers in C++ | PARTIAL | E23: a `.cpp` skeleton is generated, builds and runs. PMR itself is a comment in the skeleton and one test fixture; nothing is provided by the framework (M5) |
| 11 | Agentic layer optional, on/off | MET | E20: with no provider the assistant answers deterministically and says it is off; `wf` commands do not import the agent package (test I ran) |
| 12 | Agent analyses doubtful things and verifies code structure | MET | E17: 22 rules; seeded `malloc`, `usleep`, stored message pointer, unchecked send all reported with file and line |
| 13 | Agent corrects | PARTIAL | E18: model edits as proposals with diff, approval, backup, audit. No correction is produced without an LLM; code patches need a caller-supplied diff (M7) |
| 14 | Meaningful LLM integration when a key is available | NOT VERIFIABLE HERE | Only the mock provider ran (E20). The hosted providers were never called by anyone, by the project's own statement and by this review |
| 15 | Known components as tools and MCP tools | MET | Catalogue search returns the reference components (test I ran); the mock-driven draft built a model from library ids (E20); MCP stdio round-trip test passes; `wf agent manifest` reports "manifest matches" |
| 16 | Up-to-date security of the agent layer | PARTIAL | Verified: tools pinned by manifest, apply impossible without `--allow-apply` and `--approve`, stale and tampered proposals refused, injection test with the mock. Not done (deferred in the SRS): isolated tool runner, tamper-evident audit, no self-approval |
| 17 | Budget-friendly and robust | PARTIAL | Step, token, time and tool-result budgets are enforced in tests I ran. No live cost figure exists; with the mock the assistant reported about 10,000 input tokens per step (m13) |
| 18 | SCA first | PARTIAL | E11: SPD, SCD, PRF, SAD, DCD, IDL, C++ base interfaces and adapters are generated for every component. Not validated, not used by the running waveform (B1) |
| 19 | IRSA second | NOT MET | Nothing in the repository; planned for gate 6 (WF-SCA-09) |
| 20 | Multiple addable boards | MET | E21: `wf pack new myboard --family zynqmp` then `wf pack test myboard --retarget zcu102` passes; four packs load |
| 21 | Zynq UltraScale+ first | PARTIAL | E05: A53 process cross-built, R5 sources compile-checked, PL skipped. Packs `zcu102` and `zcu111` are labelled illustrative; no address came from a vendor export |
| 22 | Demo minimum: complete code structures, files, SCA interfaces, how-to-use guide and tests, at minimum for Linux | MET | E01: generated tree with `gen/sca`, `gen/docs/README.md`, component tests; all pass at 16:19, 16:39 and 16:48. Not at 16:31 and 16:53 (B2) |
| 23 | Showcase a code structure for an "SCA compliant" SDR | PARTIAL | The structure exists (row 18). The word "compliant" has no support (B1) |
| 24 | Design document | MET | `docs/design.md` exists; inaccuracies listed in m7 |
| 25 | Colourful block design diagrams | MET | E28: `design-diagrams.html` renders nine colour SVG diagrams without error (`diagrams-html-top.png`); diagram 05 lists the 15 functions that are in the generated `MacScheduler.h` |
| 26 | What changed from v0.1 | MET | `00-Changes-from-v0.1.md` and diagram 08 exist and render. I did not compare them line by line with the v0.1 package |
| 27 | Full reviewable document package, like the v0.1 zip | PARTIAL | The zip exists and its own check passes, but it is stale and contradicts `docs/status.md` (M3) |

Counts: MET 14, PARTIAL 10, NOT MET 2, NOT VERIFIABLE HERE 1.

## 3. Findings

### Blockers

**B1. "SCA compliant" cannot be said, and the running waveform does not use SCA at all.**
The owner's wording for the showcase is "an SCA compliant SDR".
- Reproduce: `scripts/demo.sh host_linux OUT`, then look at `OUT/gen/sca` and run
  `nm -C OUT/build/wf_apu_main | grep -c -i "wf_sca\|CF::"`.
- Evidence (E11, re-checked 16:46): the count is 0. `wf build` compiles
  `build/sca/libwf_sca_adapters.a` (since commit `030f94f`) but no executable links it; the
  life cycle is driven by WaveForge's own `wf_app`.
- What an SCA reviewer will challenge in `gen/sca`:
  1. No descriptor has a `DOCTYPE`; none was validated against the official DTDs (4 tests are
     skipped for that reason; the files were not reachable from here either).
  2. Every SPD says `type="sca_non_compliant"` and `aepcompliance="aep_non_compliant"`.
  3. There is no core framework: the DCD points at a placeholder
     `EXTERNAL_core_framework_DeviceManager.spd.xml`; nothing can install or launch the SAD.
  4. All three SPDs name the same executable `wf_apu_main`; a reviewer will ask how three
     components are launched and addressed from one file.
  5. `CF_base.idl` and `include/CF/CF.hpp` were written from knowledge of the specification, not
     taken from the official IDL; the C++ is not the CORBA mapping and raises no exceptions; `connectUsesPorts` returns `STATICALLY_CONNECTED`.
  6. Messages travel in WaveForge's own 24-byte frame, not through a standard transfer mechanism.
  7. The four descriptors new in SCA 4.1 (PDD, ADD, DMD, DPD) are not generated.
  8. `Resource.cpp` writes `component_->state` directly although `wf.h` says the manager owns it
     (contract request C-3, open).
  9. `verification/sca-matrix.csv`: 112 requirement rows, all UNDETERMINED and NOT_RUN.
- The project's own documents are honest about this (`gen/sca/README.md` lists 11 uncertainties;
  the wording tests pass). The risk is the spoken word tomorrow.
- Truthful wording: "WaveForge generates an SCA 4.1-shaped structure for every component: domain
  profile descriptors, IDL for each interface, and C++ adapters with the SCA base interfaces over
  our own runtime. It is SCA-targeting. It has not been validated against the official DTDs and
  IDL, it does not include a core framework or a CORBA transport, and it is not a compliance
  claim." Do not say compliant, conformant, certified, or "runs under SCA".
- At 16:45 a plan appeared (`docs/plan/tracker.md`, `docs/contract-requests/sca-completion.md`)
  to add a core-framework facade, a CORBA backend, run-time connect and more overnight. None of
  it existed when I looked (13 of 13 SCA items OPEN). Whatever comes of it is outside this review
  and still would not justify "compliant" without the official files.

**B2. There is no frozen, verified state to present from.**
- Evidence, all measured by me on the shared tree:

  | Time | State | Result |
  |---|---|---|
  | 16:18 | `5c0036d` era | full suite 744 passed, 6 skipped, 0 failed |
  | 16:19 | same | `scripts/demo.sh` exit 0 |
  | 16:31 | uncommitted schema change by someone else | `scripts/demo.sh` **exit 2** at step 1: `E-SCHEMA-02` on the `zcu102` pack |
  | 16:39 | `4fa8028` + uncommitted agent and studio changes | demo exit 0; full suite **764 passed, 2 failed**, 6 skipped (`tests/agent/test_agent_cli.py::test_propose_show_and_apply_need_explicit_approval`: `NameError: name 'pytest'`; `tests/sca/test_sca_reports.py::test_wf_generate_writes_the_sca_tree[REF_MODEL-True]`) |
  | 16:42 | `719965f` | `wf studio NEW/model.json` prints "the Studio offers the template gallery" but the committed `studio/dist` (built 15:50) shows "The model file could not be opened" (`studio-E-01-new-model-start.png`) |
  | 16:47 | `613749d` + uncommitted runtime change | agent + sca + studio + core: 413 passed, **1 failed**: `tests/sca/test_sca_code.py::test_adapter_drives_a_fake_component_through_the_sca_interfaces` no longer compiles (`missing initializer for member 'wf_property_desc::kinds'`), caused by new fields in `runtime/include/wf/wf.h` |
  | 16:48 | same | demo exit 0 |
  | 16:52 to 16:55 | `73a3dd1` + uncommitted edit of `host/wf/generators/sca/cpp_text.py` | `wf generate` crashes for every model with `standard: sca`: `AttributeError: module 'wf.generators.sca.cpp_text' has no attribute 'RESOURCE_HPP'`; `scripts/demo.sh` **exit 1**; the studio shows "Generate failed: internal error: AttributeError" (`studio-F-linux_chain-btn-generate.png`). Still so at my last run, 16:56 |

- Consequence: the demo worked at three of six runs in 40 minutes, and each failure had a
  different cause. `docs/status.md` (16:05) describes none of these states.
- Suggested fix: stop feature work at a fixed hour; tag a commit; on a clean checkout of that tag
  run `python3 -m pytest tests -q`, `scripts/demo.sh`, the studio walk-through; rebuild
  `studio/dist` and the baseline zip from the same tag; present from that checkout only. Keep the
  16:19 state (`5c0036d`) as the fallback: it is the last state where I saw everything pass.

### Major

**M1. A waveform drawn live "fails" on Run, and library components do nothing.**
- Reproduce (E13, E15, E24): in the studio add a new component or drag library components,
  connect, Generate, Build, Run. Or on the command line: minimal model, `wf generate`,
  `wf build`, `wf run OUT`.
- Evidence: Run shows "Running…" for 60 s and then a red "failed"
  (`studio-D-skeleton-run-waiting.png`, `studio-D-skeleton-run-result.png`); the command line
  prints `FAILED (timed out)` with "processes ok". Nothing explains that a run ends only when a
  component calls `request_stop` or when `--duration-ms` is given. With `--duration-ms 500` the
  same project passes with 0 messages.
- Library components (`library/components/*.json`, seven files) are definitions only. Dragging
  `TrafficGenerator` and `StatsSink` gives empty skeletons: `pdus_sent=0`, every new connection
  shows 0 messages (`studio-B-08-btn-run.png`).
- The same holds for the new templates: "Linux-only processing chain" created from the gallery at
  16:52, generated with the native backend, built and run for 800 ms gives `pdus_sent=0` and 0
  messages on both connections, although its source is configured with `total_pdus=2000`.
- Suggested fix: for tomorrow, run only the reference waveform; when showing drag and drop, stop
  at Generate and open the skeleton. Later: default duration in the studio Run dialog, a message
  on timeout, and reference logic shipped with library components.

**M2. Starting from an empty folder did not work for most of the review and is not verified end to end.**
- Reproduce: `wf studio my_waveform/model.json` in an empty directory (user guide, section 2).
- Evidence: at `5c0036d`: "model file not found", exit 2, and there is no `wf new` or `wf init`.
  At `719965f` (16:42): the server starts and announces a template gallery, the browser shows
  "The model file could not be opened … Fix the file in a text editor" because `studio/dist` was
  not rebuilt (E16). The plan tracker marked this item (DEMO-04) DONE at 16:45.
  At 16:52 `studio/dist` was rebuilt (uncommitted): the page now offers four templates
  (`studio-E-02-new-model-start-1652.png`) and "Create model" writes `model.json` and opens the
  canvas (`studio-F-linux_chain-01-created.png`). I could not complete Generate, Build, Run from
  there because of the generator crash in B2; with the native backend alone on the command line
  the template builds and runs but sends nothing (M1).
- Suggested fix: after the freeze, walk the whole path in a browser, then update the guide.

**M3. The document package and its zip are stale and contradict the status page.**
- Evidence (E29): `baseline/WaveForge_Engineering_Baseline_v0.2.zip` and
  `baseline/WaveForge-v0.2/STATUS.md` are from 15:50. STATUS.md lists the studio, agent layer,
  RTOS, FPGA and generated tests as "being implemented"; the package README says "compiler core
  with 33 passing tests". `contracts/model.schema.json` and `board-pack.schema.json` in the
  package differ from the live schemas (28 and 22 changed lines after the security commit).
  `verification/rtm.csv` has NOT_RUN in all 121 rows although I could mark 81 PASS.
  `verification/check_package.py` passes anyway: it checks structure, not results.
- Suggested fix: regenerate the zip from the frozen tag; copy the current `docs/status.md`;
  replace `rtm.csv` after reviewing `assets/04/rtm-reviewed.csv`.

**M4. "Zero dynamic memory" is shown for wrapped allocator calls only.**
- Reproduce (E08): in a copy of the example add
  `FILE *f = fopen("/dev/null","r"); if (f) { fgetc(f); fclose(f); }` to
  `MacScheduler_on_from_app` (profile NO_HEAP), then `wf generate` and `wf test OUT --strict`.
- Evidence: 2000 calls, each allocating inside glibc, and the report says
  `heap violations 0 … RESULT: PASS`. The guard uses `--wrap`, which only rewrites references in
  the objects being linked. `07-Runtime-memory.md` states this limit; the run report does not.
  (`wf agent check` does flag the same line as A-CODE-04, I/O in a handler.)
- Second point: without `--strict` the report prints "heap guard off, heap violations 0". The
  studio builds without `--strict` by default, so an audience reads "0 violations" from a run
  that measured nothing (`studio-A-host_linux-btn-run.png`).
- Third point: STATIC_ONLY is enforced exactly like NO_HEAP, after the freeze point.
- Suggested wording: "The runtime allocates nothing after start-up: fixed pools, queues and
  stacks. A link-time guard counts every allocator call made by our code and the user's code in
  strict contexts; the reference run shows zero. Calls made inside shared libraries are outside
  the guard." Suggested fix: print "not measured" instead of 0 when the guard is off.

**M5. PMR for STL containers is not delivered, while the studio offers "C++ (pmr)".**
- Evidence (E23): choosing language `cpp` produces `<C>_<impl>.cpp` with `extern "C"` hooks and
  a comment that suggests `std::pmr`. The component API is C. There is no framework memory
  resource, no `set_default_resource(null_memory_resource())`, no exhaustion test (WF-MEM-06 "not
  yet written"). One test fixture (`tests/native/fixtures/relay/.../Relay_linux_cpp.cpp`) uses a
  monotonic buffer with a null upstream, and analyser rule A-CODE-02 flags non-pmr containers.
  `docs/status.md` says "C++ components and polymorphic memory resources are deferred"; the
  dialog label says "C++ (pmr)" (`studio-C-02-dialog-cpp-pmr.png`).
- Suggested wording: "C++ user code is accepted and built today; framework-provided PMR pools
  for STL containers are the next step." Rename the label to "C++" until then.

**M6. Bare metal does not exist.** E09: the schema has three target kinds. The owner's list names
four (FPGA, Linux, bare metal, RTOS). Stated honestly in the SRS and tracker; say so before asked.

**M7. The agent "corrects" only through proposals that need an LLM or a caller, and the LLM path
has never run live.**
- Evidence: the deterministic layer suggests fixes in text; `propose_user_patch` needs a diff
  supplied by the caller (E17, E18). With the mock provider the assistant made a proposal in 3
  steps and was refused `apply_proposal` and `build`, as designed (E20). The Anthropic and
  OpenAI-compatible providers were exercised only against a fake transport in tests; default
  model id, headers and beta flags are therefore unproven against a real endpoint.
- Side effect found (E18): `wf agent apply` rewrote the 124-line hand-formatted `model.json` as
  526 lines with keys sorted alphabetically (638 diff lines for a one-value change). The agent
  README promises "original key order".
- Suggested wording: "The agent layer checks architecture and code with 22 deterministic rules
  and prepares changes as proposals that a person approves. With an API key an assistant can
  drive the same tools; that path is tested with a mock provider and has not been run against a
  live model yet." Suggested fix: one supervised live run with a key before any live claim; keep
  the file layout on apply.

**M8. Nothing runs on the Zynq; RTOS and FPGA evidence is simulation only.**
- Evidence (E05): `wf build` for `zcu102` reports the A53 process built, the R5 part "compile
  check only … nothing linked or run", the PL skipped. `wf run` refuses with exit 3. There is no
  FreeRTOS Cortex-R5 port, no `rpmsg` transport in the runtime or generator (the pack offers it
  for control and event links; target builds get transport stubs), no generated CPU-side register
  access, DMA or UIO code, and `vivado/create_project.tcl` has never been executed. All memory
  bases in the target packs are null.
- `docs/status.md` says this plainly. `docs/design.md` section 8 describes the Zynq column in the
  present tense (m7).
- Suggested wording: "On the host we simulate all three domains. For the ZCU102 we generate and
  cross-compile; nothing has run on a board."

**M9. No licence anywhere.** No `LICENSE`, `COPYING` or `NOTICE` in the repository, no licence
field in `pyproject.toml`, no header in generated files. FreeRTOS is fetched from GitHub by
`third_party/fetch_freertos.sh` into a git-ignored directory; `host_split` and `host_full` need
that fetch to have happened before the demo (no network in the room means no RTOS demo on a fresh
checkout). Suggested fix: decide the licence, add the file, state the licence of generated code,
and check `third_party/freertos` is present on the demo machine.

**M10. The test counts are real, but part of the evidence is thinner than the numbers suggest.**
- Pack acceptance: 26 of 27 tests in `tests/packs/test_acceptance.py` use fake backends or a
  stubbed CLI; the real end-to-end case is skipped unless `WF_PACK_E2E=1` (with it: 27 passed,
  E22).
- LLM providers: request and response shapes against a fake transport only.
- Many tests call `pytest.skip` when a tool is missing (verilator, cross compilers, qemu,
  cppcheck, lxml, the FreeRTOS checkout). Here all tools were present, so I saw 6 skips; on
  another machine the suite can go green while testing far less.
- There is no CI configuration; `lxml` is used but not declared in `pyproject.toml`
  (contract request C-1, open).
- Untested behaviour, my estimate: target execution 100 %; live LLM 100 %; SCA against official
  material 100 %; studio user paths beyond the one browser smoke test (new model, C++ dialog,
  add deployment, move-to-domain) mostly; multi-board hardware import on real exports 100 %.

### Minor

| Id | Finding | Reproduce / evidence | Suggested fix or wording |
|---|---|---|---|
| m1 | Run is enabled for `zcu102` and ends in a red "failed, exit code 3" | E12, `studio-A-zcu102-btn-run.png` | Disable Run for target boards, or do not click it |
| m2 | Late messages do appear under load | E03: `host_split` strict run, "deadline misses 12"; studio runs showed 8 to 56 on `c_mac_phy`. `docs/status.md` says "no … late messages". Other reviewers were loading the 4 cores, so this is timing, and the report labels it informational | Say "host timing is informational"; drop "no late messages" from the status page |
| m3 | Moving an instance to another domain leaves illegal bindings | E14: move to `rpu` gives two `E-LINK-01` until "auto-bind" is clicked | Auto-bind on move, or say it while clicking |
| m4 | Studio cosmetics | Domain select in the placement table is cut to one letter at 1440 px; "Add deployment" creates the id `deployment`; adding a component whose id already exists once produced a silent `NewComponent` (seen once, on a second pass over the same server) | Fix after the demo |
| m5 | Relative `--user-dir` is stored as given and later resolved against the current directory | E30: `wf generate n100/model.json --out n100/out --user-dir n100/user`, then `cd n100 && wf build out` fails: "…/n100/n100/user does not exist; pass --user-dir"; `wf run` prints the same hint but has no such option | Store it relative to the output directory |
| m6 | Exit code 1 (test failure or run timeout) is missing from the user guide table; `wf generate` on a `standard: native` model prints "with backends ['native', 'sca', …]" though no SCA file is written | E07, E10 | Document; print only backends that wrote files |
| m7 | `docs/design.md` inaccuracies | "warns on RPMsg data" but the delivered pack gives error `E-LINK-01`; "Packs delivered: host_sim and zcu102" omits two packs; "no host paths" but `wf-manifest.json` holds the absolute `user_dir`; section 8 present tense for the Zynq column; README asks for CMake 3.20, generated files need 3.16 | Edit the five sentences |
| m8 | Contract-request files are out of date | `fpga.md` F-1 still says `--set` on an FPGA instance is rejected; `wf run OUT --set phy.gain=3` works (E27). `sca.md` C-2 item 3 was resolved by `030f94f` | Mark resolved items |
| m9 | A control connection bound to `axi_lite` is carried as AXI4-Stream | E27: warning `W-LINK-02`, builds and runs 2000 of 2000; documents and `gen/README.md` label it `axi_lite` | Say "register mailbox not implemented" in the generated README |
| m10 | Analyser misses a message pointer kept in a function-static variable | E17 | Extend A-CODE-05 |
| m11 | `docs/status.md` numbers are stale | "34 passed" for core is 46 now; "740 passed, 2 failed, 5 skipped" matched no run of mine | Regenerate from the frozen tag |
| m12 | Builds are not path-independent | E25: same directory gives the same executable hash, another directory a different one; 18 absolute paths inside the binary | Note it; add `-ffile-prefix-map` later |
| m13 | Assistant cost is unknown | With the mock the assistant reported 30,052 input tokens for 3 steps, about 10,000 per step, as an estimate. The provider code uses raw `urllib`, not the official SDK, and nothing shows prompt caching working | Do not quote a cost; measure on the first live run |

### Notes

| Id | Topic | What I found |
|---|---|---|
| n1 | Model versioning | Any `schema_version` other than `0.2.0` is refused, including `0.1.0` (E09). No migration tool or fixture (WF-MODEL-07 is gate 2) |
| n2 | Continuous integration | None in the repository |
| n3 | Windows and macOS | No statement anywhere. The runtime and tools use POSIX threads, POSIX shared memory, Unix sockets and GNU `--wrap`: Linux only in practice |
| n4 | Debugging user code | Not covered in the user guide. Builds are `RelWithDebInfo`, so `gdb OUT/build/wf_apu_main` works; build log in `OUT/build/wf-build-host.log` |
| n5 | Run-time logging | `wf_log` writes one bounded line under a lock; no levels, no timestamps. Each run keeps `OUT/run/<id>/<process>.stdout`, `.stderr` and `report.json`; `wf run --verbose` stops passing `--quiet` |
| n6 | Sharing components across waveforms | The library holds JSON definitions that are copied into a model. User code lives beside one model; there is no versioned component package |
| n7 | Performance | No number anywhere; "host simulation shows function, not timing". My only measurement: 1000 instances validate in 0.45 s, generate in 1.2 s, build in 5.5 s (E26) |
| n8 | IRSA | Nothing exists; the model has a `standard` field where it could attach |
| n9 | Work started after my measurements | `docs/plan/tracker.md` (16:45) lists 39 OPEN items, 13 of them new SCA work touching the runtime API, schema and generators. None of it is covered here |

## 4. Claims audit

| Where | Claim | Verdict | Basis |
|---|---|---|---|
| status.md | host_linux PASS, 2000 of 2000, 36 tests, 504 checks, heap violations 0 | Holds | E01 |
| status.md | host_split and host_full: 2000 of 2000, heap violations 0 | Holds | E03, E04 |
| status.md | "no full, dropped or late messages" on host_split / host_full | Does not always hold | m2 |
| status.md | FPGA backend 63 passed, lint-clean; Vivado never run | Holds | suite run |
| status.md | zcu102 cross-build, compile check only | Holds | E05 |
| status.md | Runtime 14 of 14 programs, sanitizers, QEMU, R5 compile | Holds | tests/runtime 10 pytest wrappers passed |
| status.md | SCA + docs 181 passed, 4 skipped | Held at 16:18; 1 failure at 16:39 and a different one at 16:47 | B2 |
| status.md | Studio 41 passed, agent 149 passed, packs 184 passed 1 skipped | Held at 16:18 (studio 51 by 16:39) | suite runs |
| status.md | core 34 passed; whole repository 740 / 2 / 5 | Stale | m11 |
| status.md | "Not done and not claimed" list | Accurate and complete for hardware, SCA, importers, LLM, RTOS, C++ | sections above |
| README.md | Requires CMake 3.20+ | Generated code asks for 3.16 | m7 |
| design.md | Compiler warns on RPMsg data links | Error with the delivered pack | m7 |
| design.md | Generated tree holds no host paths | `gen/` holds none; the manifest does | m7 |
| design.md | Memory profile semantics | Consistent with 07-Runtime-memory.md and the diagram; STATIC_ONLY equals NO_HEAP in enforcement | M4 |
| user-guide.md | `wf studio my_waveform/model.json` "from an empty folder" | Failed at 16:20 and 16:42; opens a template gallery from 16:52; not completed end to end | M2 |
| user-guide.md | Exit codes 0, 2, 3, 4, 5 | 1 also occurs | m6 |
| user-guide.md | The commands validate, plan, generate, build, run, test, deployments, packs, pack list/show/new/test, agent check/ask/call/apply/draft/manifest exist and work | Holds on the reference model | E01 to E22 |
| baseline STATUS.md, README | Studio, agent, RTOS, FPGA "being implemented"; "33 passing tests" | Stale, understates | M3 |
| baseline 09-SCA-conformance.md | "Not a compliance claim"; negative SPD attributes on purpose | Accurate, matches the generated files | E11 |
| baseline 07-Runtime-memory.md | Heap guard limits (shared libraries, `operator new`) | Accurate; confirmed by E08 | M4 |
| agent README | Apply keeps "original key order" | False | M7 |
| studio label | "C++ (pmr)" | Over-suggests | M5 |
| plan tracker | DEMO-04 studio templates DONE (16:45) | The built UI did not contain it at 16:42; it did at 16:52 | M2 |

## 5. Contract requests

| Request | State when checked | Consequence |
|---|---|---|
| sca C-1: declare `lxml` | Open | Tests skip without it; descriptors are then not parsed in tests on a clean machine |
| sca C-2: build adapters from `gen/CMakeLists.txt` | Item 3 resolved by `030f94f`; library built, not linked into any executable | B1 |
| sca C-3: per-component life-cycle functions | Open at 16:46 (adapter writes `component_->state`); a runtime API for it is specified in `sca-completion.md` | Adapter and manager can disagree on state |
| sca C-4: version and author in the model | Open | SPD has no version; author is a generator note |
| sca C-5: FPGA proxy placement in the IR | Not verified by me | WF-SCA-04 PARTIAL |
| native K-1: line writer | Resolved (`wf_write_line` exists and is tested) | none |
| fpga F-1: `--set` on an FPGA instance | Resolved in code, document still says rejected | m8 |
| fpga F-2: model the backend cannot build | Worked around: `wf validate` accepts, `wf generate` stops with `E-GEN-01` and exit 2 | A user learns late; acceptable for the demo |
| fpga F-3: AXI4-Lite as a message link | Worked around with `W-LINK-02` | m9 |
| packs P-1 to P-4 | Workarounds in place (side-car hardware file and others); not re-verified one by one | none seen in `wf pack test` |
| sca-completion.md (new, 16:40) | All sections "to be written"; nothing implemented when checked | B1, B2, n9 |

## 6. Consistency between diagrams, documents and the generated tree

Agree: diagram 05 and the generated `MacScheduler.h` (15 functions); diagrams 03 and 06 mark
target hardware as not run and the transport as non-standard; memory-profile text in design.md,
07-Runtime-memory.md and the diagram; the generated tree layout in the user guide and in
`gen/README.md`; rule ids in documents and in tool output (`E-LINK-01`, `E-PORT-04`, `I-QUAL-01`).

Disagree: the items in m7; baseline package against the live repository (M3); C++ "deferred" in
status.md against a C++ option in the studio (M5); status counts against the suite (m11); the
tracker against the built studio (M2); `fpga.md` against the code (m8).

## 7. Test-suite results

Command: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tests -q -rA -p no:cacheprovider
--basetemp=<scratch>` from the repository root. `git status` was unchanged by the runs.

| Run | Tree | Passed | Failed | Skipped | Time |
|---|---|---|---|---|---|
| 1, 16:18 | `5c0036d` era | 744 | 0 | 6 | 248 s |
| 2, 16:39 | `4fa8028` + uncommitted changes, changing during the run | 764 | 2 | 6 | 286 s |
| 3, 16:47 (agent, sca, studio, core only) | `613749d` + uncommitted runtime change | 413 | 1 | 4 | 68 s |

Per package, run 1 / run 2: agent 149 / 148 + 1 failed; core 34 / 46; docs 48 / 48; fpga 63 / 63;
native 82 + 1 skipped / same; packs 184 + 1 skipped / same; runtime 10 / 10 (pytest wrappers
around 14 C test programs, 8 POSIX and 6 FreeRTOS simulator, plus ASan/UBSan, TSan, AArch64 under
QEMU and a Cortex-R5 compile); sca 133 + 4 skipped / 132 + 1 failed + 4 skipped; studio 41 / 51.

Each package also ran alone at about 16:25 with the same pass counts as run 1, except core (35:
one test had been added) and studio (one failure, then a hang, on a test another agent was
editing at that moment; I stopped my own pytest process). No order dependence seen between the full run and the separate runs.

Skips (the same 6 every time): 1 native (the missing-simulator path cannot be shown when the
simulator is present), 1 packs (`WF_PACK_E2E` not set), 4 sca (official DTDs not available).

Failures: see B2. All three are caused by edits in progress, not by the code as it stood at 16:18.

Tests that cannot fail: I found no always-true assertion. Mocks and fakes: M10.

Other commands asked for: `wf pack test host_sim` PASS (validate, plan, generate, build, run for
three host deployments, about 26 s; it notes nine declared transports it did not exercise);
`wf pack test zcu102` PASS for the steps that exist, run "not available". Agent job tools: without
`--allow-apply` the tool `build` is "unknown_tool"; with it `generate`, `build` and `run` call the
real commands (run: 2000 of 2000).

Traceability: `assets/04/rtm-reviewed.csv` holds the 121 rows with my status, evidence and a note.
PASS 81, PARTIAL 28, NOT_RUN 9, BLOCKED 3, FAIL 0. For priority P0 at gate 1: 51 PASS, 12 PARTIAL.

## 8. Verified and holds

- The showcase script, end to end, on Linux, three times (it failed twice, B2), and once with no network.
- One model, four deployments, the same user files; user code is never overwritten; an edited
  generated file is refused; deleting the output and regenerating leaves user files identical.
- Generation is deterministic (two trees byte-identical); diagnostics are deterministic.
- Schema and rules refuse: duplicate keys, unknown fields, unknown version, unbounded types,
  missing bounds, missing link class, unknown policy, unknown target kind, unknown references.
  A failed generate writes nothing.
- Generated C compiles with `-Wall -Wextra -Wpedantic -Werror`.
- Runtime: life cycle with rollback, four overflow policies on three transport kinds, loans,
  timers, peer loss, stale epoch, bad frames, pool misuse, under sanitizers.
- Heap guard: a real `malloc` in a strict handler fails the run with exit 1.
- FPGA shell: registers and stream testbenches pass in Verilator; the three-process host run
  reads `loop_count` 2000 back from the simulated register.
- Board packs are data: a new board was added and the reference deployment retargeted with SDK
  commands only; target packs stay "illustrative" and contain no invented address.
- Studio on the reference model: Generate, Build, Run for the three host deployments; Generate
  and Build for `zcu102` with the illustrative banner; illegal transports disabled with the
  reason; diagnostics update while editing; no console error in any flow.
- Agent layer: off by default, no network without a provider, tools pinned, apply needs
  `--allow-apply` and `--approve`, stale and tampered proposals refused, every call audited, MCP
  round trip, mock-driven injection attempt refused.
- SCA output: well-formed, consistent with the model, compiles without exceptions and RTTI,
  contains no compliance wording; `standard: native` writes no SCA file.
- The nine diagrams render in colour and agree with the generated API.
- The project's own "not done" list is honest.

## 9. Evidence index

All under `/tmp/claude-0/s/343991668916/scratchpad/review4/` unless a repository path is given.

| Id | What I ran | Result |
|---|---|---|
| E01 | `scripts/demo.sh host_linux <dir>` at 16:19, 16:31, 16:39, 16:48, 16:53, 16:56 | exit 0, 2, 0, 0, 1, 1 (B2) |
| E02 | `unshare -n bash scripts/demo.sh host_linux <dir>` | exit 0, RESULT: PASS |
| E03 | `wf generate/test --strict` for `host_split` | PASS, 2 executables, 2000 of 2000, deadline misses 12 |
| E04 | same for `host_full` | PASS, 3 executables, `loop_count` 2000, about 11 s |
| E05 | `wf build` and `wf run` for `zcu102` | A53 built, R5 compile check, PL skipped; run exit 3 |
| E06 | edit a generated file; delete `out/` and regenerate | conflict, exit 4; user tree hash identical |
| E07 | `malloc`/`free` in a NO_HEAP hook, strict | 4000 violations, RESULT FAIL, exit 1 |
| E08 | `fopen`/`fclose` in a NO_HEAP handler, strict | heap violations 0, RESULT PASS |
| E09 | ten invalid model variants, twice | all refused with a rule id; identical output; no output tree |
| E10 | `standard: {"name": "native"}` | no `gen/sca`; strict test passes |
| E11 | read `gen/sca`; compile the four C++ files; `nm` on the executable and the adapter library | see B1 |
| E12 | studio, reference model, four deployments (Playwright) | `studio-A-*.png` |
| E13 | studio, new component + library components | `studio-B-*.png` |
| E14 | studio, types, RTOS and C++ implementation, move to `rpu`, `zcu102` | `studio-C-*.png` |
| E15 | studio, skeleton project, Run | `studio-D-*.png` |
| E16 | `wf studio` on a path that does not exist, 16:42 and 16:52; create from template, Generate, Build, Run | `studio-E-01-new-model-start.png`, `studio-E-02-new-model-start-1652.png`, `studio-F-linux_chain-*.png` |
| E17 | `wf agent check` on seeded user code | A-CODE-01, -04, -05, -06 found; static-local case missed |
| E18 | `wf agent call … set_connection_qos`, `wf agent apply` with and without `--approve` | refused, then applied; backup and audit written; file reformatted |
| E19 | agent job tools with and without `--allow-apply` | unknown_tool, then real generate/build/run |
| E20 | `wf agent ask`, `explain`, `draft` with provider off and with the mock | deterministic answers; mock: 3 steps, proposal made, apply and build refused |
| E21 | `wf pack test host_sim`, `zcu102`, `zcu111 --retarget zcu102`; `wf pack new myboard` + test | all pass for the steps that exist |
| E22 | `WF_PACK_E2E=1 python3 -m pytest tests/packs/test_acceptance.py` | 27 passed |
| E23 | component with `language: cpp`, generate, build, run | builds and runs; PMR is a comment |
| E24 | minimal skeleton model, `wf run` with and without `--duration-ms` | 60 s then FAILED (timed out); with 500 ms PASS |
| E25 | two copies, generate and strict build, compare hashes | `gen/` identical; executable differs by path |
| E26 | 100 and 1000 instance chain | validate 0.2 / 0.45 s, generate 0.3 / 1.2 s, 1000-instance build 5.5 s, runs |
| E27 | `wf run host_full --set phy.gain=3`; data and control links on `axi_lite`; model the FPGA backend refuses | gain=3; E-LINK-01 / W-LINK-02; E-GEN-01 exit 2 |
| E28 | open `design-diagrams.html` in Chromium | nine SVGs, no error |
| E29 | compare baseline package files with live files; run `check_package.py` | see M3 |
| E30 | relative `--user-dir`, build from another directory | see m5 |
