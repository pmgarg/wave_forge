# SCA-LAST: the last four SCA items, and the coordinator's fixes

Status: the four items are implemented, host-only, with automated tests and visible `sca_demo` /
`sca_split_demo` steps. This is SCA 4.1-aligned design work on the generated facade; it has not been
assessed. Requirement ids come from the official SCA 4.1 text (third_party/sca41-official, git-ignored);
no text from it is copied here. Zero heap after the freeze point is kept (heap guard: 0 violations).

## Rows and ids

| Item | Gap row | Ids | State |
|---|---|---|---|
| 1 `wf.users` returned by `query` | 64 | CapacityManagement allocation properties read through PropertySet query; D-1 PRF allocation kind | FULL: `query` of the named ids and of all properties returns `wf.users` (total) and `wf.users.allocated`; `configure` refuses both (INVALID_CONFIGURATION) |
| 2 `sca_split_demo` registration through the DCD | 74 | 3.1.3.3 (DomainManager registerComponent), D-1 1.11.1.6 | FULL: the DomainManager is bound as the initial reference the DCDs name; both DeviceManagers (this process, over the control link) register through it |
| 3 stack size and priority as deployment options | 63, 42, 3.1.3.4.1.6 | SCA75, SCA226, SCA287, SCA288 FULL; SCA224 NA | Applied before the threads start (create, createComponent qualifiers); checked by `execute` before it refuses. SCA224 does not apply: the framework components are part of the image and have no SPD stacksize or priority. Values cannot change once a thread runs (WF_STATE): documented limit of a static image |
| 4 struct / sequence factoryparams, u64 / i64 | 28 | D-1 componentfactoryproperties (structref, simplesequenceref), SCA438 / SCA439 qualifiers | FULL for struct and simple sequence; `u64`/`i64`/`i8` also accepted with the PRF's `ulong`/`long`/`short` type. PARTIAL overall: `structsequenceref` is not written (the model has no struct sequence) |

## What changed

1. **wf.users query.** Runtime `wf_app_capacity_used`; the device adapters answer `wf.users` and
   `wf.users.allocated` (PRF: kinds allocation + query; `wf.users.allocated` a readonly simple).
2. **Split demo.** `sca_split_demo` binds the DomainManager (`InitialReferences.bind`) and each
   DeviceManager calls `fw::registerWithDomainManager`, which resolves its DCD's `domainmanager`.
3. **Exec options.** Runtime: `wf_context_set_exec`, `wf_app_set_exec_options`,
   `wf_app_exec_options`, `wf_context_name`, `requested_stack_bytes`; limits priority 0 .. 99, stack
   1024 .. 16777216 bytes; a priority change moves the highest context to the value and keeps the
   others' distances; stacks scale to the largest; all or none; static stack storage cannot grow
   (WF_TOO_SMALL). Facade: `framework/src/ExecOptions.cpp` (table read from the generated SPDs),
   `ApplicationFactory::create` applies it before `initialize` (CREATE_APPLICATION_ERROR when the
   model cannot honour it), the DeviceManager passes STACK_SIZE / PRIORITY qualifiers, the factory
   checks them, `execute` returns INVALID_OPTIONS (items flagged) before EXECUTE_FAIL. Native run
   report: `stack_bytes` per context.
4. **Composite factoryparams.** DCD `structref` (one `simpleref` per member `<prop>.<member>`) and
   `simplesequenceref`; qualifiers STRUCT / SEQUENCE whose data is a `CF::Properties` of STRING
   items in static storage; the factory checks type, members, element count, max_count and the
   image's value. Values the generator cannot write keep a DCD comment with the reason.

## Coordinator fixes (second round)

| # | Fix |
|---|---|
| 1 | `sca_demo_scalast.inc`: no `-Wformat-truncation` (a checked `append` helper; `describe` checks `snprintf`) |
| 2 | SCA75 step no longer contains "start"; `test_fw_runtime_connections` passes |
| 3 | omniORB shutdown errors: `releasePortObjects()` deactivates and releases every provides port object while the ORB runs (server and domain server); default, per-component, negative and domain scenarios print no "omniORB" line; tests assert it |
| 4 | omniidl forward-declaration warning: `gen/sca/idl/CF_file.idl` defines CF::File / CF::FileSystem (text of the framework IDL, which then includes it); `CF_device.idl` includes it |
| 5 | `sca_corba_client`: step column 60 wide (longer names keep two spaces); the connection form of InvalidPort gives its errorCode once; one step renamed to fit ("... an unknown port at once (none made)") |
| 6 | `sca_demo` / `sca_split_demo`: a title longer than the column keeps two spaces before the verdict; this package's steps have short titles with the values on indented lines below (SCA75, SCA226, wf.users, SCA287/288, composite factoryparams, split registration). The "-> OK" inside other packages' titles is unchanged: about 40 assertions of other packages match it |

## Files

Runtime: `runtime/include/wf/wf.h`, `runtime/src/wf_app.c`, `wf_context.c`, `wf_internal.h`,
`runtime/tests/test_sca.c`. Native: `generators/native/templates/assembly.c.j2`, `wf_support.c.j2`.
SCA backend: `generators/sca/cpp_runtime_text.py`, `cpp_text.py`, `cpp_platform_text.py`,
`descriptors.py`, `deployment_data.py`, `code.py`, `reports.py`; framework: `framework/exec_options.py`
(new), `framework/platform_factory.py`, `framework/__init__.py`, `framework/code.py`, templates
`Framework.cpp.tmpl`, `sca_demo.cpp.tmpl`, `sca_split_demo.cpp.tmpl`. CORBA: `sca_corba/templates/
client.cpp.tmpl`, `servants.cpp.tmpl`, `servants.hpp.tmpl`, `server.cpp.tmpl`, `domain.cpp.tmpl`.
Tests: `tests/sca/test_sca_descriptors.py`, `test_sca_deployment_data.py`; `tests/sca_framework/
fw_support.py`, `test_fw_exec_options.py` (new), `test_fw_demo.py`, `test_fw_split.py`,
`test_fw_platform_factory.py`, `test_fw_generation.py`; `tests/sca_corba/test_sca_corba_orb.py`,
`test_sca_corba_domain.py`. Docs: `docs/review/06-sca41-gap-analysis.md` (section 6),
`docs/known-issues.md` (section 2a), this file. Shared-file edits are marked "SCA-LAST".

## Tests and runs

Run on 17 December 2026 on the working tree (other packages' changes included), one directory at a
time: `python3 -m pytest tests/<dir> -q -p no:cacheprovider`.

| Suite | Result |
|---|---|
| `tests/sca` | 387 passed (1 min 23 s) |
| `tests/sca_framework` | 643 passed (4 min 35 s) |
| `tests/sca_corba` | 64 passed (1 min 39 s) |
| `tests/runtime` | 11 passed (3 min 43 s; ctest includes `test_sca` and `test_sca_freertos`, 760 checks each) |

The first full run of this round (`pytest tests/sca tests/sca_framework tests/sca_corba tests/runtime`)
had 16 failures, all from this package and all fixed: the new `CF_file.idl` lacked the draft status
line (8), the framework IDL test looked for `open(` only in `CF_framework.idl` (6), and the exec
options test started contexts without a static stack, which the FreeRTOS simulator port needs (2).

Demo runs (strict builds):

- `sca_demo`, sca_showcase host_linux: 125 steps, all OK, heap violations 0.
- `sca_demo`, ref_waveform host_linux: 125 steps, all OK, heap violations 0; step "phy.query(wf.users,
  wf.users.allocated): total 1, allocated 1".
- `sca_split_demo`, ref_waveform host_split, with `wf_rpu_main --control`: 38 steps, status ok, heap
  violations 0, both DeviceManagers registered through the DCD's domainmanager; remote WF_RESULT ok.
- CORBA, ref_waveform host_linux: `sca_corba_client` default, `--scenario per-component`,
  `--scenario negative` and the domain server's `--scenario domain` RESULT ok, no "omniORB" line in
  the server logs; the omniidl build prints no warning.

## What remains

- `structsequenceref` factoryparams (no model counterpart).
- Changing stack size or priority of a running thread: refused by design (static image).
- `execute` still ends with EXECUTE_FAIL after the options check: a static image starts no process.
- Other packages' `sca_demo` titles that end in "-> OK" before the OK column (see fix 6).

## User-guide text

The SPD of a component carries the `stacksize` and `priority` of its execution contexts. When an
application is created, `ApplicationFactory::create` passes them as execute options to the
component's contexts before any thread starts: the highest-priority context gets the SPD's priority
and the others keep their distance to it; the largest stack gets the SPD's size and the others scale.
Values outside the model's limits (priority 0 to 99, stack 1024 to 16777216 bytes) make `create`
fail with CREATE_APPLICATION_ERROR. Devices and services get the same values as STACK_SIZE and
PRIORITY qualifiers of the DeviceManager's `createComponent`. Once the threads run, the values cannot
change. `ExecutableDevice::execute` checks STACK_SIZE and PRIORITY first (INVALID_OPTIONS) and then
refuses with EXECUTE_FAIL, because a static image has no program to start. A device's built-in
capacity `wf.users` and its allocated part `wf.users.allocated` can be read with `query`. Struct and
sequence factory parameters are written to the DCD as `structref` and `simplesequenceref` and checked
by the platform component factory member by member and element by element.
