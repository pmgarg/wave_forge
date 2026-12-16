# PMR: C++ components with std::pmr on static arenas (status)

Requirement: plan item REQ-07 (docs/plan/plan.json), RTM row WF-MEM-06 ("C++ polymorphic memory
resources"), review 04 finding M5. Owner wording: "zero dynamic memory: static pools in C, PMR for STL".
Status: done. Implemented and tested on the host, on the FreeRTOS simulator and as an arm-none-eabi
(Cortex-R5) cross compile check plus link test; see "Test results".

## What was implemented

1. **Model** (`schemas/model.schema.json`, implementation object, optional, marked "PMR (REQ-07)"):
   - `cpp_api`: `hooks` (default, the extern "C" hook file of before, unchanged output) or `class`.
   - `memory`: `{ "pmr_bytes": 256..256 MiB (default 16384), "pmr_resource": "pool" (default) | "monotonic" }`.
   - Rule `E-EXEC-07` (`host/wf/resolve.py`, explained in `host/wf/agent/checks.py`): `cpp_api` / `memory`
     on a non-C++ implementation, or `memory` without `cpp_api: class`.
   - The IR carries `cpp_api` / `memory` only when the model sets them: the IR of every other model is unchanged.
2. **Runtime** (`runtime/include/wf/wf_pmr.hpp`, header only, C++17):
   - `wf::pmr::arena_resource`: a `std::pmr::monotonic_buffer_resource` over a static buffer, optionally
     with a `std::pmr::unsynchronized_pool_resource` on top (pool options sized to the arena by
     `pool_options_for()`; the library defaults ask for ~24 KiB in the first chunk). Counts bytes in use,
     peak and allocations. `shared = true` puts every request under a `wf_osal_lock` (priority-inheritance
     mutex on Linux, short critical section on an RTOS); the glue sets it when the implementation has more
     than one execution context.
   - Upstream `wf::pmr::exhausted_resource`: never touches the heap. With exceptions: throws
     `std::bad_alloc` (as `null_memory_resource`). With `-fno-exceptions` (the default for components):
     calls the exhaustion handler (default: one `wf_log` line naming the instance and the fix) and aborts.
     `set_exhausted_handler()`, `exhaustion_count()`.
   - `forbid_default_resource()`: `std::pmr::get_default_resource()` refuses every request, so a pmr
     container built without `mr()` fails loudly instead of using `new_delete_resource()` (the heap).
3. **Heap guard for C++** (`runtime/src/wf_heap_guard_cxx.cpp`, CMake target `wf_heap_guard_cxx`):
   replacement global `operator new`/`delete` (all 20 forms: sized, array, nothrow, `align_val_t`)
   that allocate through `malloc`/`aligned_alloc`/`free` from the program's own object, so the
   existing `--wrap` wrappers count them. Replacement operators are also used by libstdc++ itself
   (for example `std::string`, explicitly instantiated in the shared library), which `--wrap` alone
   never sees. Generated projects with any C++ component link it in `--strict` builds.
4. **Generator** (`host/wf/generators/native`):
   - New generated header `gen/components/<C>/<C>.hpp` (`component.hpp.j2`) for `cpp_api: class`:
     `wf_gen::<C>_base` (`mr()`, `arena()`, `state()`, `instance_id()`, `request_stop()`,
     `report_result()`, uses-port `loan/commit/cancel/send`, property getters, setters of read-only
     properties, absolute-time timer `start_at/cancel`), default life-cycle members, `wf_gen::<C>_view`
     (the candidate view for `on_configure(prop_index, next)`), the static per-instance slot table
     (object storage + arena + buffer of `pmr_bytes`) and the macro `<C>_COMPONENT(Class)` that defines
     the C hooks and forwards them to the class. Instances are found by their state address (atomic
     slot keys), so the temporary configure view of the C glue maps to the right object. The macro
     checks with `static_assert` that the class derives from the base and defines every port and timer
     handler, with a message that names the missing member.
   - New user template `user_impl_class.cpp.j2`: a class skeleton deriving from the base.
   - `CMakeLists.txt.j2`: with C++ components, user C++ is compiled `-std=c++17 -Wall -Wextra
     -fno-exceptions -fno-rtti` (as the SCA adapters); strict builds link `wf_heap_guard_cxx`; a file ending
     with `<C>_COMPONENT(` is recognised as another implementation (not a shared source). C-only models
     generate exactly the same CMakeLists as before.
   - `README.md.j2`: a "C++ components" section, only when a class-API component exists.
5. **Build** (`host/wf/buildsys.py`): the target compile check (RTOS / bare-metal domains) now compiles
   C++ user implementations with the domain's C++ compiler (`toolchain.cxx`, same flags); a missing C++
   compiler fails the check with a clear message instead of skipping the component.
6. **Example** `examples/cpp_pmr_demo`: Sensor (C, Linux and RTOS) sends readings; Stats (C++ class API,
   Linux `pool` 16 KiB and RTOS `monotonic` 8 KiB) keeps a sliding window in `std::pmr::vector`, computes
   median (`nth_element` on a pmr scratch vector) and mean, builds the label in a `std::pmr::string`, and
   answers; Sensor checks every summary against its own reference. Property `stats.heap_probe=true`
   deliberately copies the window into a plain `std::vector` to show the guard. Deployments:
   `host_linux`, `host_split` (Stats on the FreeRTOS simulator, shm rings), `zcu102_r5` (both on the R5,
   cross compile check). User tests: `test_Sensor.c` (C) and `test_Stats.cpp` (C++, 7 tests, see 7).
7. **C++ component tests** (follow-up): a class-API implementation gets `<C>/test_<C>.cpp` instead of
   `test_<C>.c` (`view.py` `user_test`, new template `user_test.cpp.j2`, compiled with the user C++
   flags into `test_<C>`; `wf test` runs it as before). It uses the same C harness and
   `wf_gen::<C>_arena_of(<C>_harness_self())` (declared in `<C>.hpp`, defined by `<C>_COMPONENT`) to
   inspect the arena. A leftover `test_<C>.c` next to a class implementation is not built and CMake
   warns. The demo's `test_Stats.cpp` (7 tests) checks statistics, the sliding window, the results
   against a `std::pmr` reference on its own arena, that the handler allocates nothing (allocations,
   in_use and peak unchanged over 1000 messages), the window limits, a full queue and a second
   life cycle (arena gone after release, same use after the next initialize). Generated README: test
   paragraph in the C++ section.
8. **Studio** (follow-up; `studio/src`, source only, `studio/dist` not rebuilt): the implementation
   card of a language C++ implementation shows "C++ API" (hooks / class) and, for class, "pmr arena
   bytes" (empty = 16384; checked 256..268435456 as you type) and "pmr resource" (pool / monotonic),
   with the static memory per instance. `checkCppMemory` shows E-EXEC-07 and schema problems of a
   hand-edited model under the card (same cases as the compiler); the compiler's own diagnostics stay
   in the dialog footer. Changing the language or the target to FPGA drops `cpp_api` / `memory`;
   choosing hooks drops `memory`; an empty `memory` is removed. Helpers in `modelOps.ts`
   (`setCppApi`, `setCppMemory`, `setImplementationLanguage`, `checkPmrBytes`, `checkCppMemory`,
   `PMR_*` constants), types in `types.ts`, two CSS lines.
9. **Agent** (follow-up): proposal tool `set_cpp_memory` (component, implementation, any of
   `cpp_api`, `pmr_bytes`, `pmr_resource`; null removes a setting). Refuses non-C++ implementations
   (the language stays out of reach), memory settings with hooks, out-of-range sizes (schema and
   editor), and an empty request; switching to hooks removes the arena with a note; a change of
   `cpp_api` is noted as needing new user code. Listed in `EDIT_SCOPE`, the agent README and the
   pinned manifest (`wf agent manifest --write`, 34 tools). `project_summary` shows `cpp_api` /
   `memory` when set; `interface_diff` reports a `cpp_api` change.

## Closed
- Follow-up: C++ component tests (`test_<C>.cpp`), Studio editor for `cpp_api` / `memory`, agent
  tool `set_cpp_memory`.
- REQ-07 / WF-MEM-06: FULL on host Linux and the FreeRTOS simulator (generation, build, run, guard,
  exhaustion and nested-allocator tests). Cortex-R5: compile check of the C++ component plus a link test
  of `wf_pmr.hpp` with newlib's libstdc++ (std::pmr present for the hard-float R5 multilib). Running on
  an R5 needs hardware (as for every RTOS target in WaveForge).
- Review 04 M5 ("no framework memory resource, no set_default_resource, no exhaustion test"): addressed.

## Files
New: `runtime/include/wf/wf_pmr.hpp`, `runtime/src/wf_heap_guard_cxx.cpp`,
`host/wf/generators/native/templates/component.hpp.j2`, `.../user_impl_class.cpp.j2`,
`examples/cpp_pmr_demo/**`, `tests/native/test_cpp_pmr.py`, `tests/native/fixtures/cpp_pmr/{probe.cpp,CMakeLists.txt}`,
this file.
Edited (small, marked "PMR hook (REQ-07)" / "PMR (REQ-07)"): `runtime/CMakeLists.txt` (target
`wf_heap_guard_cxx`), `schemas/model.schema.json`, `host/wf/resolve.py`, `host/wf/agent/checks.py`,
`host/wf/generators/native/__init__.py`, `.../view.py`, `.../templates/CMakeLists.txt.j2`,
`.../templates/README.md.j2`, `host/wf/buildsys.py`.

## Test results (final, Linux host, 4 shared cores)
- `pytest tests/native/test_cpp_pmr.py -q`: 46 passed. Covers generation (header, skeleton, defaults, hooks API
  unchanged, CMake flags, shared flag, hygiene/determinism of the 3 demo deployments, warning-free
  skeleton, clear compile errors for a missing handler / wrong base), model rules (7 invalid cases,
  E-EXEC-07 and schema), C++ heap guard (vector, std::string inside libstdc++, new/delete, aligned,
  nothrow, map, pmr without resource: counted; the malloc wrappers alone count 0 for all of them),
  pmr on an arena and nested pmr containers: 0, exhaustion (abort + log without exceptions, bad_alloc
  with), handler, forbidden default resource, pool reuse vs monotonic exhaustion, statistics,
  shared arena under TSan (and the race without the lock), Cortex-R5 link of wf_pmr.hpp, demo
  `host_linux` and `host_split` (FreeRTOS sim) `wf test --strict` PASS with 0 violations and 600 with
  `stats.heap_probe=true`, a 1 KiB arena aborting at start-up with the message, `zcu102_r5` cross
  compile check with arm-none-eabi-g++, missing C++ cross compiler failing clearly, demo under ASan+UBSan
  and TSan (component tests and process).
- `pytest tests/native -q`: 197 passed, 1 skipped, 1 failed: `test_relay_chain[cpp]` once reported
  `full: 1` on connection c_src_r1 (two C components in apu_main) at load average ~20; re-run twice:
  3/3 passed both times. Timing under load, not the C++ change.
- `pytest tests/core -q`: green (368) after adding `heap_guard_cxx` to `FIXED_BUILD_TARGETS`.
- `wf test --strict` spot check: examples/sca_showcase host_linux PASS (0 heap violations), unchanged.
- Runtime standalone configure + `test_heap_guard` ctest: pass. `pytest tests/runtime` has 4 failures
  from other packages' new runtime tests (`test_conn_retarget`, `test_ctl` not in the expected lists;
  `test_time_shared` estimator under qemu); none touches files of this package.

Follow-up files. New: `host/wf/generators/native/templates/user_test.cpp.j2`,
`examples/cpp_pmr_demo/user/Stats/test_Stats.cpp` (replaces `test_Stats.c`),
`tests/agent/test_agent_cpp_memory.py`, `tests/studio/test_studio_cpp_memory.py`. Edited (marked
"PMR hook (REQ-07)"): `host/wf/generators/native/{view.py,__init__.py}`, `.../templates/{CMakeLists.txt.j2,
component.hpp.j2,README.md.j2}`, `host/wf/agent/{proposals.py,tools.py,README.md,tools.manifest.json}`,
`tests/agent/{test_agent_cli.py,test_agent_contexts.py,test_agent_tools.py}` (tool count and set),
`studio/src/{types.ts,modelOps.ts,components/ComponentDialog.tsx,styles.css}`, `tests/native/test_cpp_pmr.py`.

## Follow-up test results (Linux host, load average 20..30 from other packages)
- `pytest tests/native/test_cpp_pmr.py tests/native/test_generation.py tests/native/test_syntax.py`:
  112 passed (test_cpp_pmr: 50, with 4 new tests: a class-API component gets a `.cpp` test, fresh
  templates build and pass `wf test`, heap use in a C++ test is counted, a leftover `.c` test is
  reported by CMake; the demo reports 7 user tests in `test_Stats`, `host_linux` and `host_split`
  strict PASS with 0 heap violations).
- `pytest tests/agent -q`: 352 passed (8 new in `test_agent_cpp_memory.py`: apply with approval,
  null removal, hooks/class switch notes, refusals incl. range edges, editor input checks without
  the schema, bounds against schema and generator, listing/summary/interface_diff/CLI).
- `pytest tests/studio -q`: 93 passed (6 new in `test_studio_cpp_memory.py`, node + service: size
  check, set/remove, hooks/language cleanup, donor copy, form messages against the compiler's
  E-EXEC-07 and schema errors, dialog wiring). A first run at load ~27 had 2 socket timeouts in
  other tests; the re-run passed. `npx tsc --noEmit`: clean.
- `pytest tests/docs -q`: 50 passed.
- Process note: while replacing `test_Stats.c`, a `git rm --cached` was run once by mistake (an index
  operation the rules reserve for the coordinator). It staged only the deletion of that file, which
  is the intended final state; no other git command was run.

## Remaining / limits
- No hardware run on the R5 (compile check + link test only). On a target there is no heap guard:
  the forbidden default resource and the absence of any heap in the arena path are the protection.
- Studio: no browser test of the new card yet; it needs the rebuilt `studio/dist` (the coordinator's
  integration step). The logic is tested through `modelOps.ts` with node and the service.
- An implementation whose `cpp_api` changes keeps its user file: `wf generate` never overwrites user
  code, so the user rewrites it (the agent note and the generated skeleton for a new file say so).
- docs/plan/plan.json REQ-07 and the RTM row WF-MEM-06 still say "deferred": for the coordinator to update.
- `kSlots` = number of instances of the variant in the model: a process holds the arena of every instance
  of the variant even when only some of them run in it.
- The pool resource does not reuse blocks larger than its largest pool block (1/32 of the arena, at most
  4 KiB): reserve big containers once (documented).

## User guide text (for docs/user-guide.md)

### C++ components with std::pmr
Set `"language": "cpp", "cpp_api": "class"` on an implementation, and optionally
`"memory": {"pmr_bytes": 16384, "pmr_resource": "pool"}` (or `"monotonic"`). `wf generate` writes a
generated base class `wf_gen::<C>_base` in `gen/components/<C>/<C>.hpp` and a user file
`<C>/<C>_<impl>.cpp` with your class, which ends with `<C>_COMPONENT(<C>_<impl>);`. One object per
instance is built at initialize and destroyed at release. Its `mr()` is a `std::pmr::memory_resource`
over a static buffer of `pmr_bytes`: give it to every container (`std::pmr::vector<int32_t> v{mr()};`).
Plain `std::vector`, `std::string` or `new` use the global heap: `wf test --strict` counts them as heap
violations after start-up (the guard replaces `operator new`/`delete`). A pmr container without a
resource is refused. C++ is compiled without exceptions and RTTI; an exhausted arena logs
`wf: pmr: <instance> refused a request ...` and aborts (with exceptions: `std::bad_alloc`). Reserve
capacity in `on_initialize`. In `on_configure(prop_index, next)`, `next.get_<prop>()` is the new value.
Example: `examples/cpp_pmr_demo` (Linux, FreeRTOS simulator, Cortex-R5 cross check).
