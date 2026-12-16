# WP-A: Factories and registries (application side): status

Spec: `docs/review/06-sca41-gap-analysis.md`, section 4 "WP-A", with facility-table rows 15, 32, 33, 37,
44, 72 and 82, plus quick wins 6, 9 and 10 of section 5. Everything below is SCA 4.1-aligned design work
in the static in-process facade. Nothing was assessed.

## What was implemented

1. **Static application component factory** (`ApplicationComponentFactory`, new
   `framework/templates/ComponentFactory.{hpp,cpp}.tmpl`, generated as
   `gen/sca/framework/include/wf_sca/ComponentFactory.hpp` and `src/ComponentFactory.cpp`).
   - There is one factory per software process that hosts application components. Each has
     static storage, a fixed-capacity table and no heap.
   - It realises `CF::ComponentFactory`, `CF::LifeCycle` and `CF::ComponentIdentifier`.
   - `createComponent(id, qualifiers)` hands out the pre-built component once. Its ComponentType has
     identifier = id, the SPD, `MANAGEABLE_APPLICATION_COMPONENT` and the `wf_component`.
   - It returns `CREATE_COMPONENT_FAILURE` in these cases: a second create of the same id; an id that
     no `componentfactoryref` gives to this factory; a device or service; a qualifier; a factory that
     is not initialised; or a component that is no longer NEW in the runtime.
   - `releaseObject` stops and releases every component it handed out, in reverse order.
   - The factory table and the PDD channel are generated into `framework_tables.cpp`
     (`componentFactoryTables()`). `WF_SCA_FW_MAX_FACTORIES` comes from the model.
2. **`ApplicationFactory::create()` hooks** (marked `WP-A hook` in `Framework.cpp.tmpl`):
   - Step 3: each application component with a factory is obtained through `createComponent` before
     `LifeCycle::initialize`.
   - Teardown (`releaseObject` and create rollback): every factory's `releaseObject` runs first, so
     the factory releases what it created (SCA574).
   - Step 1: `deploymentDependencies` `DEPLOYMENT_CHANNEL` is recognised. It may be a SEQUENCE of
     `const char *` alternatives, tried in order, or a single STRING. The first alternative that is the
     PDD channel is used. If none matches, the result is `CREATE_APPLICATION_REQUEST_ERROR` and nothing
     changes. Without the property, the ADD's channel applies (SCA93-SCA95).
   - On success, the returned `ComponentType.specializedInfo` holds `COMPONENTS_ID` ("COMPONENTS")
     with the deployed components (SCA576). `componentsOf()` reads it back.
     `CF::ComponentType` got the member `Properties specializedInfo = {nullptr, 0, 0}`. It has a
     default initialiser, so every existing 4-value initialiser still compiles without warnings.
3. **DomainInstallation made hook-ready** (row 37). After a successful `installApplication` or
   `uninstallApplication`, the facade calls `notifyInstallation(installed, id, profile)`. An observer is
   set with `setInstallationObserver(fn, ctx)`. Events or log records can attach there (WP-B).
4. **SAD `componentfactoryref`** (rows 15, 44, 72; `host/wf/generators/sca/descriptors.py`,
   `_component_factories`).
   - The SAD has a `componentfile` for `framework/ComponentFactory.spd.xml` (id
     `spd.framework.ComponentFactory`).
   - It has one factory `componentplacement` per process (id `<process>_component_factory`, with
     `processcollocation`), in the `hostcollocation` of that process's domain.
   - Every application `componentinstantiation` of that process ends with
     `<componentfactoryref refid=...>`.
   - The SAD is valid against the official `softwareassembly.4.1.dtd`.
5. **DCD `devicemgr_deployment_data`** is `"true"` when the facade is generated, because
   `DeviceManager::deployedComponents` realises it (row 32).
6. **sca_demo steps**:
   - New template `sca_demo_factories.inc.tmpl`, included by `sca_demo.cpp`, with marked hooks.
   - `create(DEPLOYMENT_CHANNEL=[ch_not_in_this_platform])` gives REQUEST_ERROR and nothing is created.
   - The real `create()` uses `DEPLOYMENT_CHANNEL=[other, ch_<deployment>]`. Its step reports the
     channel used and the `COMPONENTS` list.
   - A further step checks the other DEPLOYMENT_CHANNEL forms: a single string is accepted, an empty
     sequence is refused, and with no property the ADD channel applies.
   - Steps also show: the factory handed out N of N; a second `createComponent` gives
     CREATE_COMPONENT_FAILURE; `createComponent` of a device gives CREATE_COMPONENT_FAILURE; after
     `releaseObject` the factory's components are released and none are held; a `createComponent`
     after `releaseObject` gives CREATE_COMPONENT_FAILURE (not initialised); the installation
     notifications are 1 install and 1 uninstall.
7. **Quick win 9** (`reports.py`, `sca_mapping.md` checklist):
   - PRF `test` is now Draft. It is emitted, and `enumerations` has its own row.
   - The AEP check is Partial, through `wf agent check` A-CODE-10.
   - `CF::ResourceComponent` is Partial, marked "WaveForge-defined, not an SCA 4.1 type" (S-04).
8. **Quick win 10**: `gen/sca/README.md` has the section "Units of Functionality: alignment
   statement".
   - It lists only the units that are realised: "SCA 4.1-aligned" or "partly SCA 4.1-aligned".
   - A unit that is not in the table is not realised.
   - CORBA Provider appears only when the CORBA backend serves a domain.
9. Framework README: class and operation rows for the factory, DEPLOYMENT_CHANNEL, COMPONENTS_ID and
   the installation observer. The row "ComponentFactory: no class realises it" was removed.
   The ComponentFactory SPD description now names `ApplicationComponentFactory`.

## Requirement ids and gap rows

| Id / row | State | Note |
|---|---|---|
| SCA386, SCA387, SCA388 | FULL (static) | "Create" hands out the linked-in component; `providesPorts` is not populated, which SCA388 allows |
| SCA389 | FULL | Duplicate, unknown, foreign or used component: `CREATE_COMPONENT_FAILURE` |
| SCA413, SCA549 | FULL | ComponentFactory + LifeCycle realised |
| SCA574 | FULL | `releaseObject` releases all it created; used by Application teardown |
| SCA414, SCA521, SCA522 | PARTIAL | The factory has an identifier and LifeCycle; no PRF, ports or PropertySet of its own |
| SCA415 | FULL | Only application components of its process; devices or services are refused |
| SCA540, SCA541 | PARTIAL / NA | Nothing is executed; the identifier is compiled in (the SAD id) |
| SCA93, SCA94, SCA95 | FULL | DEPLOYMENT_CHANNEL recognised; alternatives tried in order |
| SCA96 | PARTIAL | Used in place of the ADD, but there is only one channel per deployment |
| SCA576 | FULL (static) | specializedInfo COMPONENTS_ID with the deployed components; identifier = name |
| Row 15, 44 (factory components) | FULL for application factories | The PlatformComponentFactory (row 28) is not done |
| Row 72 (SAD componentfactoryref) | FULL | Official-DTD valid |
| Row 32 (DCD devicemgr_deployment_data) | FULL | |
| Row 37 (DomainInstallation events) | PARTIAL (hook-ready) | WP-B can emit the events from the observer |
| Row 33 / 82 (DEPLOYMENT_CHANNEL, COMPONENTS_ID) | FULL for those items | `executionAffinityAssignments` is WP-D |
| Quick wins 6, 9, 10 | Done | |

## Files changed

New:
- `host/wf/generators/sca/framework/templates/ComponentFactory.hpp.tmpl`
- `host/wf/generators/sca/framework/templates/ComponentFactory.cpp.tmpl`
- `host/wf/generators/sca/framework/templates/sca_demo_factories.inc.tmpl`
- `tests/sca_framework/test_fw_factories.py`
- `docs/review/wp/WP-A.md`

Note: another change, marked "B1 hook", later routed the factory's stop and release in
`ComponentFactory.cpp.tmpl` through `wf_sca/AdapterControl.hpp`. It was kept as found, and the
tests above pass with it.

Edited (small, marked `WP-A`):
- `host/wf/generators/sca/framework/__init__.py`: three new artifacts.
- `host/wf/generators/sca/framework/code.py`: factory and channel tables, CMake source,
  `WF_SCA_FW_MAX_FACTORIES`.
- `host/wf/generators/sca/framework/templates/Framework.cpp.tmpl`: include and six hooks.
- `host/wf/generators/sca/framework/templates/CFFramework.hpp.tmpl`: `ComponentType.specializedInfo`.
- `host/wf/generators/sca/framework/templates/sca_demo.cpp.tmpl`: include and six hook calls.
- `host/wf/generators/sca/framework/descriptors.py`: ComponentFactory SPD description.
- `host/wf/generators/sca/framework/readme.py`: rows.
- `host/wf/generators/sca/descriptors.py`: SAD factories and `componentfactoryref`; DCD flag.
- `host/wf/generators/sca/reports.py`: checklist rows and the UoF section.
- `tests/sca_framework/fw_support.py`: LIBRARY and DEMO file lists.
- `tests/sca_framework/test_fw_generation.py`: `ComponentFactory.cpp` in the warning-free compile test.
- `tests/sca/test_sca_descriptors.py`: placements of the facade's own SPDs are not model instances.

## Tests

- `PYTHONPATH=host python3 -m pytest tests/sca_framework/test_fw_factories.py -q`: 50 passed. This
  covers 6 deployments × 8 generation tests, plus a strict build and run of the showcase `sca_demo`
  and its fault-injected run.
- `pytest tests/sca_framework/test_fw_factories.py tests/sca_framework/test_fw_demo.py -q`: 70 passed
  at 20:06 UTC.
- `pytest tests/sca_framework/test_fw_generation.py -k compiles_without_warnings`: 12 passed. This is
  g++ and clang++ with `-Wall -Wextra -Wpedantic -Werror`, now including `ComponentFactory.cpp`.
- `pytest tests/sca tests/sca_framework -q` at 19:54 UTC: 619 passed, 14 failed. Every failure was
  outside WP-A (other packages mid-edit: new WP-B/WP-D files in `test_expected_files`, ctest
  registration, builds broken while WP-E/WP-B templates were changing). The demo tests passed again
  at 20:06.
- Manual runs: `wf generate` + `wf build --strict` of examples/sca_showcase host_linux and
  examples/ref_waveform host_linux.
  - Every WP-A step is OK on both, with 0 heap violations.
  - ref_waveform `sca_demo` gives `SCA_DEMO_RESULT {"status": "ok", "steps": 84, "failed": 0, ...,
    "heap_guard": true, "heap_violations": 0}`, with no compiler warning in `sca/framework`.
  - `--fail-initialize mac` rolls back through the factory (rollback verified).
- `xmllint --dtdvalid third_party/sca41-official/dtd/softwareassembly.4.1.dtd` on the showcase SAD:
  valid. The DCD is valid too.
- Other failures seen while other packages were mid-edit are not from WP-A:
  - showcase demo step "static deployment: fileMgr ..." (WP-E, fileMgr no longer NOT_SUPPORTED);
  - `test_expected_files` / `test_ctest_registration_is_opt_in` (new WP-B/WP-D files and ctest);
  - DCD board-device tests (WP-C).

## What remains

- A PlatformComponentFactoryComponent (row 28, P3).
- Factory PRF and execute parameters (SCA540, SCA541): nothing is executed in a static image.
- Emitting install and uninstall events or log records from the observer (WP-B).
- CORBA servants for the factory (optional; not done).
- More than one channel per deployment, and SCA96 against several ADD options.

## Text for docs/user-guide.md

Application component factories (SCA 4.1-aligned). When the framework facade is generated, each
software process that hosts application components gets one static `ApplicationComponentFactory`
(`gen/sca/framework/include/wf_sca/ComponentFactory.hpp`). The SAD places it as a component
(`framework/ComponentFactory.spd.xml`), and each application instance names it with
`componentfactoryref`. `ApplicationFactory::create()` obtains every such component through
`createComponent` before initialising it. A second create of the same id, or a device id, gives
`CREATE_COMPONENT_FAILURE`. `releaseObject` of the application releases the components through their
factory. `create()` accepts a `DEPLOYMENT_CHANNEL` deployment dependency: channel alternatives tried
in order, which must name the PDD channel (`ch_<deployment>`), or the result is
`CREATE_APPLICATION_REQUEST_ERROR`. The returned ComponentType carries `COMPONENTS_ID` in
`specializedInfo`; read it with `wf_sca::framework::componentsOf`. `setInstallationObserver` reports
each install and uninstall. `sca_demo` shows each of these as a step.
