# SCA-FINAL: S-06 remainder, S-10 remainder (status at the freeze, 17 December 2026)

All work is SCA 4.1-aligned work on the generated facade; none of it is assessed. Shared-file edits are
marked "SCA-FINAL". The work was stopped by the freeze: items 1 and 2 landed and are tested; items 3
and 4 were not started (nothing to back out), see "Known issues / future work".

## Items

| Item | Status | Rows / ids |
|---|---|---|
| 1a. DCD `domainmanager/@type` (S-06) | Done, FULL | row 74 (domainmanager part); D-1 1.11.1.6, main spec 3.1.3.3 |
| 1b. `wf.instance` removed (S-06) | Done, FULL | row 64; SCA71 |
| 2. Appendix C declaration list, AggregateDeviceAttributes (S-10) | Done, FULL | S-10; row 22 (mapping row corrected) |
| 3. SCA226 / STACK_SIZE and PRIORITY execute options | Not started | SCA75, SCA224, SCA226, SCA287, SCA288 |
| 4. Struct and sequence factoryparams, u64 / i64 | Not started | SCA-REST phase 2 remainder |

### 1a. domainmanager: `resolve_initial_reference`

The DCDs write `type="resolve_initial_reference"` and the domain's name (`<model>_<deployment>`, the DMD's
name), a mechanism D-1 1.11.1.6 names. New `framework/domain_registration.py` generates
`framework/include/wf_sca/DomainRegistration.hpp`, `framework/src/DomainRegistration.cpp` (the DCD table,
read from the generated DCDs) and `framework/demo/sca_demo_domain.inc`: `InitialReferences` (fixed table,
no heap), `bindDomainManager`, `registerWithDomainManager` (resolves the DCD's name, calls
`registerComponent`; another type -> NOT_SUPPORTED, unbound name -> INVALID_OBJECT_REFERENCE). `sca_demo`
binds, registers each DeviceManager through its DCD and shows the refusals (new steps); `sca_main` registers
through the DCD. Without the facade the DCD keeps the placeholder name with the same type (was "external").

### 1b. `wf.instance` replaced by a real capacity

Choice: a generated default capacity, backed by the runtime (not descriptor-only). Adding a property to the
reference PhyLoopback would change user RTL (every model property is a core port) and the FPGA register map
and tests, and other models would still need a fallback. The runtime gains the built-in capacity
`WF_USERS_CAPACITY_ID` = `"wf.users"` for a device without an integer allocation property: total = distinct
instances the connection table connects to it; allocate / deallocate / usage / admin states as for any
capacity; new `wf_app_capacity_total`. The PRF declares it (`ulong`, readonly, allocation, action external),
`usesdevice` asks one unit per instance, the facade's create() allocates it and the plan checks use it.
A `componentproperties` that would hold nothing is no longer written (its notes stay as comments).

### 2. Appendix C list

`host/wf/generators/sca/appendix_c.py` writes `gen/sca/appendix_c_coverage.md`: every one of the 213
declarations of the official Appendix C IDL (names only), generated (179, with the file) or not generated
(34, with the reason), and the 3 WaveForge composites. `CF::COMPONENTS_ID` is now declared in
`framework/idl/CF_framework.idl`. AggregateDeviceAttributes was already generated (WP-C); the
`sca_mapping.md` row now says "Supported".

## Files

New: `host/wf/generators/sca/appendix_c.py`, `host/wf/generators/sca/framework/domain_registration.py`,
`tests/sca/test_sca_appendix_c.py`, `tests/sca_framework/test_fw_domain_registration.py`.
Changed (marked SCA-FINAL): `host/wf/generators/sca/__init__.py`, `reports.py` (README items 3, 8, 9,
mapping row), `descriptors.py`, `deployment_data.py`, `framework/__init__.py`, `framework/code.py`,
`framework/idl.py`, `framework/model.py`, `framework/templates/sca_demo.cpp.tmpl`, `sca_main.cpp.tmpl`,
`DeploymentPlan.cpp.tmpl`, `verify_deployment_plan.py.tmpl`, `runtime/include/wf/wf.h`,
`runtime/src/wf_app.c`, `runtime/tests/test_sca.c`, `tests/sca/test_sca_descriptors.py`,
`tests/sca/test_sca_deployment_data.py`, `tests/sca_framework/test_fw_demo.py`,
`tests/sca_corba/test_sca_corba_reference_idl.py`, `tests/sca_corba/test_sca_corba_domain.py`,
`tests/sca_framework/fw_support.py`, `docs/review/06-sca41-gap-analysis.md` (section 6).

## Tests

- `pytest tests/sca tests/sca_framework tests/sca_corba -q -p no:cacheprovider`: 1054 passed, 7 failed
  (expected-file lists and the CORBA domain server's event count, both caused by this package); after
  updating `tests/sca_framework/fw_support.py` (LIBRARY, DEMO) and `tests/sca_corba/test_sca_corba_domain.py`
  (6 events: phy's usage state now changes when create() allocates `wf.users`) the three affected modules
  pass: 123 passed. The official DTD validation tests are part of `tests/sca` and `tests/sca_framework`.
- `sca_demo` on `examples/sca_showcase` host_linux: 120 steps, 0 failed, heap violations 0.
- runtime `test_sca` (ctest target): 692 checks, 0 failures (new `test_users_capacity`).
- `tests/sca/test_sca_appendix_c.py`: 32 passed; `tests/sca_framework/test_fw_demo.py`: 24 passed
  (ref and showcase demos, all steps OK, plan verifier OK).

## Known issues / future work

- Item 3 (not started): SPD stacksize / priority (SCA75, SCA224), createComponent qualifiers (SCA226) and
  ExecutableDevice execute options STACK_SIZE / PRIORITY must set the execution contexts before their
  threads start, or be refused (InvalidOptions SCA287 for values outside the model limits, ExecuteFail
  SCA288 when they cannot be honoured). Needs: a runtime call to change a not-started context's priority
  and stack within its static storage, an instance -> contexts table, the facade hooks, a run-report field,
  tests and demo steps. `appendix_c.py` `_EXECUTED` reason must be revisited then.
- Item 4 (not started): struct and sequence factoryparams in DCD `componentfactoryproperties`
  (structref, simplesequenceref; structsequenceref has no model counterpart) and in the factory's
  checkParam; u64 / i64 beyond the 32-bit PRF types. `tests/sca_framework/test_fw_platform_factory.py`
  expectations will change.
- `sca_split_demo` (WP-F's file) still calls `DomainManager::registerComponent` directly rather than
  through the DCD's domainmanager.
- The built-in `wf.users` capacity is not returned by `query` of the device (it is not in the
  component's property table); it is only an allocation property.

## User guide text

A DCD's `domainmanager` says how a DeviceManager finds its DomainManager. WaveForge writes
`type="resolve_initial_reference"` and the domain's name (the DMD's `name`). In the generated facade the
program binds its DomainManager under that name (`wf_sca::framework::bindDomainManager`), and each
DeviceManager registers with `registerWithDomainManager(manager)`, which resolves the name its DCD gives.
Other mechanisms (`localfile`, `ior_string`) need an ORB and are refused with NOT_SUPPORTED.

An application component's SPD `usesdevice` always names a real capacity of the device. When the device
model declares an integer property with the `allocation` kind (for example `tx_channels`), that property
is used. Otherwise the PRF declares the runtime's built-in capacity `wf.users`: its total is the number of
component instances the assembly connects to the device instance, and each connected application
component instance asks one unit. `gen/sca/appendix_c_coverage.md` lists each declaration of SCA 4.1
Appendix C with its status in the generated code.
