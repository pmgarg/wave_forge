# Contract requests from package C (SCA and documentation backends)

None of these blocks package C: the backends and their tests work with the contract as written.
Each request says what was done in the meantime.

## C-1: `lxml` as a test dependency (RESOLVED: declared under the `test` extra in pyproject.toml)

**What.** `tests/sca` parses the generated descriptors with `lxml` (entity resolution and DTD
loading disabled) and validates them against DTD files. `pyproject.toml` lists only `jsonschema`
and `jinja2`; contracts.md section 2 allows `pytest` on top of that.

**Requested.** Record `lxml` as a development or test dependency.

**Meanwhile.** The generators themselves use the standard library only (no `lxml`, no `jinja2`).
The descriptor tests call `pytest.importorskip("lxml.etree")`, so they skip with a reason when
`lxml` is missing.

## C-2: names of the native backend that SCA adapters build on

**What.** The generated SCA adapters (`gen/sca/components/<Component>/<Component>_sca.hpp`) wrap a
`wf_component`. To get one for a real instance, code needs the application manager object of the
process. The native backend currently emits `extern wf_app wf_assembly_app;` and
`wf_status wf_assembly_wire(void);` in `gen/processes/<process>/assembly.h`, and the CMake targets
`wf_component_<Component>_<impl>` and `wf_gen_common`. None of these names is in contracts.md.

**Requested.**
1. Add `wf_assembly_app` and `wf_assembly_wire` (and the header name `assembly.h`) to section 6 or 7.
2. Add the target names `wf_gen_common` and `wf_component_<Component>_<impl>` to section 5.
3. Let `gen/CMakeLists.txt` add the adapters when they were generated, after the runtime:
   ```cmake
   option(WF_SCA_ADAPTERS "Build the SCA adapter library wf_sca_adapters" ON)
   if(WF_SCA_ADAPTERS AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/sca/CMakeLists.txt")
     add_subdirectory(sca)
   endif()
   ```
   `gen/sca/CMakeLists.txt` returns quietly when `wf_runtime` or a C++ compiler is missing, and it
   only defines the static library `wf_sca_adapters`, so this cannot break a C-only build.

**Meanwhile.** `tests/sca/test_sca_integration.py` builds exactly this combination in a temporary
directory (native output + runtime + adapters + a driver program) and skips with a reason when the
names above are not in the generated output.

## C-3: per-component lifecycle functions in the runtime (IN PROGRESS: `wf_app_component_*`, see sca-completion.md)

**What.** `wf.h` says `wf_component.state` is owned by the application manager, and only offers
whole-assembly lifecycle calls (`wf_app_initialize`, `wf_app_start`, ...). A caller that drives one
component through the SCA interfaces (`CF::LifeCycle`, `CF::ControllableInterface`) has no
runtime function for that.

**Requested.** Additions to `wf.h`, for example `wf_status wf_component_initialize(wf_component *)`,
`_start`, `_stop`, `_release`, that apply the state rules in one place.

**Meanwhile.** `gen/sca/src/Resource.cpp` calls `wf_component_ops` directly and applies the same
transitions to `wf_component.state` itself (NEW to INITIALIZED to RUNNING to STOPPED to RELEASED,
FAILED on an initialize or release error). The generated header and README say to use one driver
per component at a time. If the runtime's rules differ from these, the adapter should be changed
to call the new functions.

## C-4: version and author in the model and the IR

**What.** The SPD `softpkg` element has a `version` attribute and a required `author` element. The
model has neither a model or component version nor an author.

**Requested.** Optional `version` (semver) on the model and on components, optional `author`
(name, company) on the model; both passed through to the IR.

**Meanwhile.** `version` is omitted from the SPD and `author` carries a note that the model records
no author. The generated README lists this.

## C-5: where an FPGA instance is represented on the CPU side

**What.** The SCA backend needs a CPU domain and process to represent each FPGA instance (device
proxy in a DCD, `code` file in the SPD). The IR does not say which one it is, so the backend
derives it: the first CPU domain, in board order, that has a connection with the instance, and the
process at the other end of that connection. The native and FPGA backends make their own decision
about where the CPU-side access code lives.

**Requested.** Put the decision in the IR once, for example `proxy: {domain, process}` on each
instance whose `target_kind` is `fpga`, so that the three backends cannot disagree.

**Meanwhile.** The rule is written in `gen/sca/platform.md` and restated independently in
`tests/sca/test_sca_descriptors.py`.

## C-6: observation for package R (not a contract change)

While package C's integration test was written, `cmake` failed to generate for `runtime/` with
"No SOURCES given to target: wf_platform_freertos_sim_obj": `third_party/freertos` was present and
`runtime/platform/freertos/` had no source files at that moment. This may have been a snapshot of
work in progress. The integration test sets `WF_FREERTOS_DIR` to a path that does not exist so
that it only depends on the POSIX platform.
