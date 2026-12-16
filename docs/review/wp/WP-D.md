# WP-D: Domain profile and deployment data (status)

Status: implemented; tests green for WP-D (last update 19:59 UTC).
Spec: docs/review/06-sca41-gap-analysis.md section 4, WP-D; rows 34, 63-65, 67, 71, 74, 76, 80,
81, 83, 84; quick wins #3, #4, #8; review 05 S-06 and S-15.

## What was implemented

- **One source for the deployment data.** New `host/wf/generators/sca/deployment_data.py`: execution
  data from the model contexts, the D-1 Attachment 1 matching properties of a CPU domain (`os_name`,
  `processor_name`, ids only), and the capacity rows (application instance, device, allocation
  property, amount). The SPD/SAD writers and the facade's tables both use it.
- **SPD** (rows 63-65, quick win #4): `code/stacksize` and `code/priority` (largest stack and highest
  priority of the component's execution contexts; a comment lists every context).
  `implementation/dependency` with `propertyref` to `os_name` / `processor_name` (the same facts as
  `os` / `processor`, as allocation properties of action eq). `usesdevice` now names the device's own
  integer allocation properties with the amount (e.g. `tx_channels` = 1) instead of `wf.instance`.
  No `softpkgref`: every component is linked into its process image and an FPGA bitstream has no SPD
  (a comment says so).
- **S-06 (where possible):** `wf.instance` stays only for a device with no integer allocation
  property (e.g. the reference `PhyLoopback`); services never carry it. The showcase radio has none.
- **SAD** (rows 71, 84, quick win #4): `coreaffinity` per componentinstantiation (union of the
  contexts' affinity; nothing when no context is pinned) and `deploymentdependencies` with the
  instance's capacity amounts. The DCD componentinstantiation gets `coreaffinity` too.
- **SCD vocabulary** (row 67, quick win #3, S-15): already set by the official-DTD work
  (MANAGEABLE_APPLICATION_COMPONENT / DEVICE_COMPONENT / MANAGEABLE_SERVICE_COMPONENT), kept as decided;
  new test `test_scd_componenttype_vocabulary` covers every model and deployment.
- **DCD for every CPU domain** (row 74): `View.dcd_domains` is every non-FPGA domain that hosts a
  component. zcu102 now generates `zcu102_apu.dcd.xml`; ref `host_split`/`host_full` and showcase
  `host_split` get an `rpu` DCD. The facade gets one device manager per DCD.
- **DMD UoF flags** (row 76, quick win #8): `app_installable="false"` (only the compiled-in profile can
  be installed); `channel_extension` is true only when the facade's `create()` handles
  DEPLOYMENT_CHANNEL (WP-A did this, so it is true). `devicemgr_deployment_data` was fixed by WP-A
  (not touched here).
- **create() checks** (rows 34, 80, 81; SCA68, SCA69, SCA71, SCA575): new
  `framework/include/wf_sca/DeploymentPlan.hpp` + `src/DeploymentPlan.cpp` (templates) and generated
  `src/deployment_plan_tables.cpp`; one marked `// WP-D hook` in `create()` before anything is
  allocated:
  1. matching: each application component's `os_name`/`processor_name` against the executable device
     of its domain (SCA68);
  2. `deviceAssignments`: the assigned device must be one the component's allocation properties name;
  3. capacity: a device whose capacity is smaller than the amount asked (profile amounts, overridden
     by `deploymentDependencies` `<property>` / `<device>.<property>`, SCA69) is refused with
     `CREATE_APPLICATION_ERROR` and a reason with the numbers, e.g. "device radio is too small:
     tx_channels capacity 2, the application asks 3 (SCA71); nothing was allocated";
  4. `executionAffinityAssignments`: accepted when equal to the model (process and core set), else
     `CREATE_APPLICATION_REQUEST_ERROR` (SCA575). The old blanket refusal is gone.
- **sca_demo** (new `framework/demo/sca_demo_plan.inc`, two marked hooks in `sca_demo.cpp.tmpl`): steps
  "create(deploymentDependencies radio.tx_channels=3) -> CREATE_APPLICATION_ERROR: capacity 2 too
  small", an affinity request on another core refused, the model's affinity accepted, a device
  assignment without a matching property refused (ref: app -> phy) and the model's assignment accepted.
  Each refusal is checked to have created and allocated nothing. The demo ends with
  `SCA_DEMO_RESULT {"status": "ok" ...}`.
- **Deployment plan verifier** (row 83): generated `framework/tests/plan_dump.cpp` (target
  `wf_sca_plan_dump`, prints the compiled-in tables as JSON) and
  `framework/tests/verify_deployment_plan.py` (standard library only) which checks the tables against
  the DMD, DCDs, SAD, SPDs, PDD and ADD. ctest registration is opt-in (`-DWF_SCA_PLAN_CTEST=ON`,
  test `sca_deployment_plan_verifier`), like the demo's, so `wf test` counts are unchanged.

## Requirement ids / gap rows

| Row / id | Status | Note |
|---|---|---|
| 63 SPD stacksize, priority (SCA75 data) | FULL | equal to the model context (max over contexts when several) |
| 64 SPD usesdevice real propertyrefs | FULL for devices with an integer allocation property; PARTIAL otherwise (wf.instance kept) |
| 65 SPD dependency | PARTIAL | propertyref (os_name, processor_name) yes; softpkgref not applicable (static image) |
| 67 SCD componenttype (SCA495), S-15 | FULL | decided by the DTD work; tested here |
| 71 SAD coreaffinity, deploymentdependencies (SCA69) | FULL | |
| 84 execution affinity (SCA575) | FULL for the static model | honoured when equal to the model, else refused; a different affinity is not applied |
| 34 / 80 SCA68 matching | PARTIAL | matching against the generated executable-device values; no run-time device discovery |
| 81 / SCA71 capacity from usesdevice | FULL | amounts from usesdevice/deploymentdependencies, too-small device refused with reason |
| 74 DCD for every CPU domain | PARTIAL | zcu102_apu.dcd.xml added; `domainmanager/@type="in_process"` unchanged (S-06 rest) |
| 76 DMD UoF | FULL | app_installable false; channel_extension follows DEPLOYMENT_CHANNEL support |
| 83 deployment plan verifier | FULL | generated program + script, opt-in ctest |
| S-06 | PARTIAL | wf.instance replaced by real allocation properties where the device has one |

## Files changed

New: `host/wf/generators/sca/deployment_data.py`, `host/wf/generators/sca/framework/plan.py`,
`host/wf/generators/sca/framework/templates/{DeploymentPlan.hpp.tmpl, DeploymentPlan.cpp.tmpl,
plan_dump.cpp.tmpl, verify_deployment_plan.py.tmpl, sca_demo_plan.inc.tmpl}`,
`tests/sca/test_sca_deployment_data.py`, `tests/sca_framework/test_fw_plan.py`.

Edited (localized, marked WP-D): `host/wf/generators/sca/descriptors.py` (SPD code/dependency/usesdevice,
PRF/DCD wf.instance rule, `_deployment_data` for coreaffinity/deploymentdependencies),
`host/wf/generators/sca/common.py` (`dcd_domains`), `host/wf/generators/sca/reports.py` (README item 3),
`host/wf/generators/sca/framework/descriptors.py` (DMD flags), `framework/__init__.py` (emit plan
files), `framework/code.py` (CMake sources, plan dump target), `framework/readme.py`,
`framework/templates/Framework.cpp.tmpl` (include + one hook in `create()`, old affinity refusal
removed), `framework/templates/sca_demo.cpp.tmpl` (include + one call), tests:
`tests/sca/test_sca_descriptors.py` (wf.instance and DCD-set expectations),
`tests/sca_framework/test_fw_descriptors.py` (DMD flags), `tests/sca_framework/test_fw_generation.py`
(opt-in ctest check), `tests/sca_framework/test_fw_demo.py` (3 WP-D tests appended),
`tests/sca_framework/fw_support.py` (expected file lists).

## Tests run (official DTDs in third_party/sca41-official/dtd were used)

- `pytest tests/sca/test_sca_deployment_data.py -q`: 42 passed.
- `pytest tests/sca_framework/test_fw_plan.py -q`: 27 passed (dump compiled with g++, verifier ok on all 6
  library cases, 6 tampered-descriptor cases rejected; plan sources compile with g++ and clang++
  -Wpedantic -Werror).
- `pytest tests/sca_framework/test_fw_demo.py -k "capacity_is_too_small or without_a_matching or plan_verifier"`:
  4 passed (strict builds of ref and showcase host_linux; verifier run on the built `wf_sca_plan_dump`).
- `pytest tests/sca_framework --deselect tests/sca_framework/test_fw_demo.py -q`: 312 passed.
- `pytest tests/sca -q`: 299 passed, 8 failed, all `test_sca_reports.py::test_every_document_states_its_status`
  on `platform/wf_sca_platform.hpp` (a WP-C file, not touched here).
- `pytest tests/sca_corba -q -k "not interop and not build"`: 35 passed.
- `pytest tests/sca_framework/test_fw_demo.py -q`: the WP-D tests pass and every WP-D demo step is OK
  (ref demo: 74 steps, `SCA_DEMO_RESULT {"status": "ok"...}`). 6 other tests failed at 19:55 UTC for
  reasons outside WP-D: the ordered step list still expects `DeviceManager.unregisterDevice` (the
  platform-device work now releases devices through `releaseObject`), and a -Wformat-truncation warning
  in `sca_demo_files.inc` (file services work).

## What remains

- `domainmanager/@type="in_process"` (rest of S-06): D-1.11.1.6 expects a registration mechanism
  (localfile with an IOR, ior_string, resolve_initial_reference); the in-process facade has none.
  `deployondevice` / `filesystemnames` in the DCD are not written. docs/review/responses.md S-06 can move
  to PARTIAL (wf.instance replaced where the device has an allocation property).
- SCA68 matching is against generated values; a dynamic core framework would discover devices.
- An executionAffinityAssignment different from the model is refused, not applied (static threads are
  created by the generated assembly before the freeze point).
- No model field for per-component capacity amounts: one unit per connected instance (documented).
- No softpkgref dependency (no separately loaded package exists in a static image).

## User-guide text (for docs/user-guide.md)

> **Deployment data in the domain profile.** The SCA backend writes the model's execution data into the
> descriptors: each SPD `code` carries `stacksize` and `priority` (the largest stack and the highest
> priority of the component's execution contexts), each SAD `componentinstantiation` carries
> `coreaffinity` (the cores its contexts are pinned to) and `deploymentdependencies` (the capacity it asks
> of the devices it is connected to). An application component's `usesdevice` names the device's own
> integer allocation property, for example `tx_channels`, with one unit per connected instance; the
> implementation's `dependency` elements state `os_name` and `processor_name`. Every CPU domain that
> hosts a component has a DCD. The facade's `ApplicationFactory::create()` checks a request against these
> data before it allocates anything: it refuses a device whose capacity is too small (the reason gives the
> capacity and the amount), a device assignment that matches none of the component's allocation
> properties, and an `executionAffinityAssignments` that differs from the model. The generated
> `framework/tests/verify_deployment_plan.py` checks that the tables compiled into the program equal the
> SAD, DCDs, PDD, ADD and software packages (`cmake -DWF_SCA_PLAN_CTEST=ON`, then
> `ctest -R sca_deployment_plan_verifier`).
