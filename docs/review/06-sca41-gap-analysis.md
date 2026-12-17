# 06: SCA 4.1 gap analysis against the official release

Date: 16 December 2026. Written by a research agent from the official SCA 4.1 final release (JTNC,
20 August 2015) that the owner supplied in `third_party/sca41-official/pdf/` (git-ignored). Spec
sections and requirement ids (SCAnnn) are cited. Short quotations only. The requirement-to-UoF
mapping comes from Appendix F Attachment 1.

WaveForge output is **SCA 4.1-aligned**. Nothing in this document is a statement of conformance.
"Covered" below means only that WaveForge has generated code or descriptors that realise the
facility, and that a file, test or generated artifact shows it. It does not mean that any SCA
requirement was assessed.

How the evidence was gathered:

- `examples/sca_showcase` was regenerated for `host_linux`, and `examples/ref_waveform` for
  `zcu102`, at 19:25 UTC with `python3 -m wf generate ...`.
- Every "covered" claim was checked by grepping the generator (`host/wf/generators/sca*`), the
  runtime (`runtime/`) or the generated tree. The generated READMEs were not taken at their word.
- The descriptor elements that were emitted were compared with the full element list of the
  official Appendix D-1 DTDs.
- `pytest tests/sca tests/sca_framework` ran: 80 passed, then 1 failure on the first line of the
  XML header (`standalone="no"`). That failure comes from generator edits another agent is making
  right now to the DOCTYPE and DTD handling. It is not a finding of this review.

## 1. Summary for the owner

**What WaveForge covers well**

- *Base application interfaces* (main spec 3.1.3.2.1). ComponentIdentifier, LifeCycle,
  ControllableInterface and PropertySet are real. They are generated per component
  (`<C>_Resource`) over the runtime application manager `wf_app`, run in `sca_demo` (45 steps)
  and are served over CORBA (omniORB, plus a JacORB interop test). PortAccessor and
  TestableInterface are real, with static limits.
- *Base device interfaces* (3.1.3.4.1). DeviceAttributes, AdministratableInterface and
  CapacityManagement are real (`<C>_Device`, `wf_app_*_state`, `wf_app_allocate_capacity`).
  Capacity is refused when the device is disabled or locked (SCA511/SCA516; `runtime/src/wf_app.c`
  around line 741).
- *Framework control, in-process and static.* The static facade (`gen/sca/framework/`) realises
  ApplicationFactory, ApplicationManager, DomainManager, DomainInstallation, ComponentRegistry,
  FullComponentRegistry, ReleasableManager and DeploymentAttributes. These are table operations
  with no heap after the freeze point. `create()` rolls back on failure (`sca_demo
  --fail-initialize`).
- *Domain profile.* All nine descriptor types are generated: SPD, SCD, PRF, SAD, DCD, DPD, DMD,
  PDD and ADD (`gen/sca/*.xml`). The SAD uses `hostcollocation`, `processcollocation`,
  `deviceusedbythiscomponentref`, `assemblycontroller` and `deploymentprefs`. The SPD writes
  `os` and `processor` per implementation (for example FreeRTOS / armv7-r for the zcu102 R5).
  The ADD and PDD describe the one pre-planned channel, which matches WaveForge's static
  generation.
- *A static deployment fits the SCA Lightweight Profile.* Appendix F.8 describes the Lightweight
  Profile as "suited for radio platforms where the hardware modules have a static
  configuration". It contains only the AEP Provider and Deployment UoFs. This is the profile
  WaveForge should target.

**Most important missing facilities, for a Zynq UltraScale+ product**

1. *No control plane across CPU domains.* The facade manages one process. The R5 image is driven
   only by its own `wf_app`. No DeviceManager runs on each node and registers with one
   DomainManager (SCA216), and there is no APU↔R5 control path (`rpmsg` exists only in the schema
   enum).
2. *No software object for the PL (FPGA) device.* The DCD places an FPGA proxy (`zcu102_rpu.dcd.xml`),
   but no `<C>_Device` exists over the generated register map (review 05 S-03). The PS-PL target
   transports (`axi_dma`, `reserved_ddr_ipi`) are generated stubs (`gen/target_stubs/`).
3. *No events or log service.* There is no CosEventComm push model, no IDM_Channel or ODM_Channel
   (SCA3, SCA454) and no StandardEvent types (3.1.2.2.3). There is no Lightweight Log Service
   (SCA453), no PRODUCER_LOG_LEVEL (SCA420-423) and none of the required log records (for example
   SCA99, SCA100).
4. *The deployment algorithm is static only.* There is no allocation-property matching
   (SCA68/71), and the common properties `os_name`, `processor_name` and `supported_load_types`
   (D-1 Attachment 1) are absent. There is no `dependency`, `coreaffinity`, `stacksize`,
   `priority` or `DEPLOYMENT_CHANNEL` (SCA93), and `executionAffinityAssignments` is refused
   (SCA575).
5. *Missing factories and aggregates.* There is no ComponentFactory, no
   ApplicationComponentFactoryComponent, no `componentfactoryref` and no
   PlatformComponentFactory. AggregateDevice is absent (the board with its APU, R5 and PL
   children is the natural aggregate).
6. *File services are missing* (File, FileSystem, FileManager, 3.1.3.5): every operation returns
   NOT_SUPPORTED.
7. *Transfer profiles.* The CORBA backend is full omniORB on Linux. Nothing checks that the
   generated IDL and servants stay inside the CORBA/e LW or ULw profiles, or the IDL PIM profiles
   (E-1). No RT-CORBA features are used (E-2 Attachment 2).
8. *AEP.* The AEP check (`host/wf/agent/aep_profiles.json`) is "indicative" and has no ULwAEP. The
   POSIX OSAL uses functions that are NRQ (not required) in the LwAEP, for example
   `pthread_cond_timedwait`, `nanosleep`, `shm_open` and `mmap`. No SIGQUIT handler is installed
   (SCA167, SCA314).

**Recommended order:**

1. Quick wins (section 5).
2. Events and logging (WP-B), because it makes every other facility observable.
3. Device interfaces and the PL device (WP-C).
4. Deployment data and domain profile (WP-D).
5. Factories, registries and file services (WP-A and WP-E).
6. The multi-node control plane over RPMsg (WP-F, after the parallel packages; it needs the R5
   port and, for a final check, hardware).

Counts in the facility table of section 2 (93 rows):

| Covered | Partial | Missing | N/A (static) |
|---|---|---|---|
| 19 | 35 | 32 | 7 |

## 2. Facility table

Status values: **C** covered, **P** partial, **M** missing, **NA** not applicable to a static
deployment. Effort values S, M and L are for one agent. Priority values:

- P1: needed for a Zynq UltraScale+ SDR product (APU Linux, R5 RTOS, PL).
- P2: valuable.
- P3: later.

Paths beginning with `gen/` are in the generated tree of `examples/sca_showcase` host_linux
unless the row says zcu102.

### 2.1 Operating environment and AEP (main spec 3.1.1; Appendix B)

| # | Facility | Spec / UoF / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 1 | File and path name limits | 3.1.1, SCA1 | NA | Generated code opens no files | Only relevant once file services exist (WP-E) | S | P3 |
| 2 | AEP Provider: OS functions mandatory in a profile | 3.1.1, B.6; AEP Provider; SCA451, SCA473, SCA537, SCA465-SCA493 | P | `runtime/platform/posix/wf_osal_posix.c`, `runtime/platform/freertos/` | The runtime is the OE, but the OE functions are not checked against Tables 1-21. The OSAL calls NRQ functions: `pthread_cond_timedwait`, `pthread_condattr_*`, `pthread_join`, `pthread_setschedparam`, `nanosleep` (all NRQ in the LwAEP), and `shm_open`, `mmap`, `ftruncate`, `getenv`, `getpid` (NRQ in every profile). `pthread_setaffinity_np` is not POSIX | M | P2 |
| 3 | AEP Compliant: application uses only allowed functions | B.3, SCA173, SCA506 | P | Generated and user component code calls only `wf_*`, `memcpy`/`memset`/`strcmp` and C11 atomics (grep of `gen/components`, `examples/sca_showcase/user`). Agent rule A-CODE-10 (`host/wf/agent/aep.py`) | `aep_profiles.json` is labelled indicative; it has `sca_aep` and `lw_aep` and **no ULwAEP**. The SPDs always say `aep_non_compliant` | S | P1 |
| 4 | SIGQUIT handler in component and service processes | SCA167, SCA314 | M | The POSIX OSAL installs handlers for SIGINT and SIGTERM only | Add SIGQUIT as an orderly stop on POSIX | S | P2 |
| 5 | Networking extension | B.6.4, SCA493, SCA470 | NA | `unix_socket` and the CORBA server are OE-side | None for application code | - | P3 |

### 2.2 Base application interfaces and components (3.1.3.1, 3.1.3.2)

| # | Facility | Spec / UoF / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 6 | ComponentIdentifier | 3.1.3.2.1.1; Interrogable; SCA6, SCA426 | C | `gen/sca/include/wf_sca/Resource.hpp`; `sca_demo` identifier step | Identifier = instantiation id (S-13, accepted) | - | - |
| 7 | PortAccessor | 3.1.3.2.1.2; Connectable; SCA7, SCA519, SCA8, SCA10-SCA14, SCA547 | P | `gen/sca/src/Resource.cpp` (`connectUsesPorts`, `disconnectPorts`, `getProvidesPorts`) | Only the model's connections; `portReference` is nil, so ports are not objects (S-08, static) | M | P2 |
| 8 | LifeCycle | 3.1.3.2.1.3; LifeCycle, Releasable; SCA15-SCA18, SCA432, SCA518 | C | `Resource.cpp` `releaseObject` disconnects ports (around line 515) | - | - | - |
| 9 | TestableInterface | 3.1.3.2.1.4; Testable; SCA19-SCA25, SCA428, SCA546 | P | PRF `<test id="0">` and `<test id="1">`; `wf_app_component_run_test` | Built-in tests only. No user-defined tests with `inputvalue` or `resultvalue` from the model | S | P2 |
| 10 | PropertySet | 3.1.3.2.1.5; Configurable; SCA26-SCA31, SCA429, SCA545 | C | Typed configure and query, including struct and sequence; `InvalidConfiguration` and `PartialConfiguration` | Only scalar properties through the facade's ApplicationManager | S | P2 |
| 11 | ControllableInterface | 3.1.3.2.1.6; Controllable; SCA32-SCA37, SCA433 | C | Per-component stop gate (S-01 FIXED); `tests/native/test_component_stop.py` | - | - | - |
| 12 | BaseComponent: one domain profile, ports, inheritance | 3.1.3.1.2.1; SCA427, SCA430, SCA548 | C | SPD, SCD and PRF per component; IDL `ScaShowcase.components.idl` | IDL uses the WaveForge type `CF::ResourceComponent`, which is not an SCA 4.1 type (S-04) | S | P2 |
| 13 | ApplicationComponent / ManageableApplicationComponent / ApplicationControllerComponent | 3.1.3.2.2.1-3; SCA169, SCA173, SCA457, SCA551, SCA168, SCA455, SCA456, SCA175, SCA176 | P | Every application component is `MANAGEABLE_APPLICATION_COMPONENT` (`framework_tables.cpp`) | There is no non-manageable kind. The Component Identifier execute parameter is NA (nothing is executed) | S | P3 |
| 14 | Component Registration by the component | SCA82; Component Registration | P | The facade registers components (`DeviceManager::registerComponent`) | Components do not register themselves; there is no COMPONENT_REGISTRY_IOR. Acceptable for a static deployment | S | P3 |
| 15 | ApplicationComponentFactoryComponent | 3.1.3.2.2.4; SCA415, SCA521, SCA522 | M | None | No factory component; no SAD `componentfactoryref` (S-03) | M | P2 |
| 16 | AssemblyComponent | 3.1.3.2.2.5; SCA155, SCA156 | C | SAD with `assemblycontroller` `ctl` | - | - | - |
| 17 | Log Producer at component level | 3.1.3.1.2.1.3; Log Producer; SCA420, SCA421, SCA423 | M | `wf_log` has no levels (`runtime/include/wf/wf.h` line 466) | No PRODUCER_LOG_LEVEL property and no level filter | S | P1 |
| 18 | Event Producer and Event Consumer at component level | 3.1.3.1.2.1.3; SCA424, SCA425, SCA444 | M | None | No PushSupplier or PushConsumer role | M | P2 |

### 2.3 Base device interfaces and components (3.1.3.4, 3.1.3.5.2)

| # | Facility | Spec / UoF / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 19 | DeviceAttributes | 3.1.3.4.1.3; SCA263, SCA534 | C | `gen/sca/src/Device.cpp`, `wf_app_operational_state` | - | - | - |
| 20 | AdministratableInterface | 3.1.3.4.1.1; Manageable; SCA243, SCA244 | C | LOCKED, UNLOCKED and SHUTTING_DOWN (`wf.h` line 574) | No state-change event (row 52) | - | - |
| 21 | CapacityManagement | 3.1.3.4.1.2; Allocatable; SCA248, SCA250-SCA261, SCA511, SCA516 | C | `wf_app_allocate_capacity` refuses when disabled or locked; the adapter rolls back multi-property requests | At most 16 allocation properties per component; amounts only (no structured capacity) | S | P2 |
| 22 | AggregateDeviceAttributes and AggregateDevice | 3.1.3.4.1.4, 3.1.3.4.1.7; Aggregatable; SCA266, SCA267, SCA292-SCA297, SCA313 | M | Not in `gen/sca/idl/CF_device.idl` | Missing interfaces, the parent and child relation, and the DCD `compositepartofdevice` | M | P2 |
| 23 | LoadableInterface (load, unload) | 3.1.3.4.1.5; Loadable; SCA268-SCA276, SCA306-SCA309 | NA | Returns `LoadFail` / `CF_ENOTSUP` (`Device.cpp`) | Static image. A PL bitstream or partial-reconfiguration loader would be a real LoadableDevice later | L | P3 |
| 24 | ExecutableInterface (execute, terminate) | 3.1.3.4.1.6; Executable; SCA277-SCA291, SCA310-SCA312 | NA | Returns `ExecuteFail` | Static image. On Linux, `remoteproc` start and stop of the R5 firmware could realise it later | L | P3 |
| 25 | DeviceComponent behaviour | 3.1.3.4.2.1; SCA237-SCA241, SCA526 | P | Device adapter plus `DeviceManager::unregisterComponent` | Not checked that `releaseObject` sets LOCKED (SCA237) and unregisters from its manager (SCA241) | S | P2 |
| 26 | Child DeviceComponent (COMPOSITE_DEVICE_IOR) | SCA299, SCA458, SCA238 | M | - | Depends on row 22 | M | P3 |
| 27 | BasePlatformComponent, ServiceComponent and ManageableServiceComponent | 3.1.3.5.2.4, 3.1.3.5.2.6, 3.1.3.5.2.7; SCA298, SCA565, SCA566, SCA314, SCA317, SCA460, SCA568, SCA530, SCA569 | P | `<C>_Service` adapter and service SPDs | Only through the facade; no SIGQUIT (row 4) | S | P2 |
| 28 | PlatformComponentFactoryComponent | 3.1.3.5.2.5; PlatformComponentFactory Deployment; SCA416, SCA527, SCA567 | M | DCD says `platformcomponentfactorydeployment="false"` | Not generated | M | P3 |
| 29 | Software object for an FPGA (PL) device | 2.2.3; DeviceComponent | P | zcu102: the DCD places `phy` as an FPGA proxy; `gen/fpga/include/PhyLoopback_regs.h` | No `<C>_Device` adapter over the register map, so configure and query do not reach the registers through CF (S-03) | M | P1 |

### 2.4 Framework control (3.1.3.3)

| # | Facility | Spec / UoF / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 30 | ApplicationManager interface | 3.1.3.3.1.1; SCA41-SCA59 | P | `gen/sca/framework/src/Framework.cpp` `Application`; `gen/sca/src/ApplicationManager.cpp` | Scalar properties only; one instance per process run | M | P2 |
| 31 | ApplicationManagerComponent | 3.1.3.3.2.1; SCA158-SCA165, SCA543 | P | Delegation to the assembly controller | No log or event on release; not CORBA-served by the facade | M | P2 |
| 32 | DeploymentAttributes | 3.1.3.3.1.2; AppDeploymentData / DeviceMgrDeploymentData; SCA64 | C | `DeviceManager::deployedComponents`, `Application::deployedComponents` (`Framework.hpp` lines 266 and 344) | The DCD says `devicemgr_deployment_data="false"` although the DeviceManager realises it: inconsistent | S | P2 |
| 33 | ApplicationFactory interface | 3.1.3.3.1.3; Deployment; SCA65, SCA69-SCA108, SCA570, SCA575, SCA576 | P | `ApplicationFactory::create` checks deviceAssignments and initConfiguration, allocates, initialises, configures, connects and rolls back | `executionAffinityAssignments` is refused (SCA575). No `DEPLOYMENT_CHANNEL` (SCA93). No COMPONENTS_ID in specializedInfo (SCA576) | M | P1 |
| 34 | ApplicationFactoryComponent behaviour | 3.1.3.3.2.2; SCA68, SCA71-SCA101, SCA542 | P | As row 33 | No matching of allocation properties (SCA68/71). No log records (SCA99, SCA100). No ComponentChangeEvent (SCA101) | M | P1 |
| 35 | DomainManager interface | 3.1.3.3.1.4; SCA109-SCA112, SCA435 | P | `managers`, `applications`, `applicationFactories`, `domainManagerProfile` | `fileMgr` returns a stub (rows 47-49) | S | P2 |
| 36 | DomainManagerComponent | 3.1.3.3.2.3; SCA144-SCA210, SCA214, SCA532, SCA559, SCA560 | P | The identifier equals the DMD id (`framework_tables.cpp` line 69), which is SCA177 | No services in the DMD (SCA178); no log or event records | M | P2 |
| 37 | DomainInstallation | 3.1.3.3.1.5; Application Installable; SCA113-SCA127, SCA571, SCA436 | P | Table operation; another file name gives `INVALID_FILE_NAME` | Only the compiled-in SAD. No install or uninstall events | S | P3 |
| 38 | ComponentRegistry | 3.1.3.3.1.6; Management Registration; SCA131-SCA133 | C | `DeviceManager` / `DomainManager::registerComponent` (fixed-capacity tables) | In-process only | - | P1 (remote: row 43) |
| 39 | FullComponentRegistry | 3.1.3.3.1.7; Management Un-Registration; SCA134, SCA135 | C | `unregisterComponent` | In-process only | - | - |
| 40 | EventChannelRegistry | 3.1.3.3.1.8; Event Channel; SCA136-SCA142 | M | Returns `NOT_SUPPORTED` (`framework/README.md`) | Needs WP-B | M | P2 |
| 41 | ReleasableManager | 3.1.3.3.1.9; Management Releasable; SCA151-SCA153, SCA437 | C | `DeviceManager::shutdown` | - | - | - |
| 42 | DeviceManagerComponent | 3.1.3.3.2.4; SCA215-SCA236, SCA438, SCA439, SCA442, SCA449, SCA450, SCA538, SCA561, SCA562, SCA572, SCA573, SCA577 | P | `DeviceManager::registerDevice` per DCD placement | Creates no FileSystem (SCA217). Does not use SPD `stacksize` or `priority` (SCA224, SCA226). MANAGER_INFO_ID and ALLOCATION_PROPS_ID specializedInfo not verified (SCA572, SCA577) | M | P2 |
| 43 | Multi-node domain: a DeviceManager per CPU domain registering with one DomainManager | SCA216; Deployment, Management Registration | M | The facade handles one process; other instances have `local = false` (zcu102 `framework/README.md`) | No APU↔R5 control plane and no proxy for R5 components on Linux | L | P1 |
| 44 | ComponentFactory / BaseFactoryComponent | 3.1.3.1.1.1, 3.1.3.1.2.2; SCA386-SCA389, SCA413, SCA414, SCA540, SCA541, SCA549, SCA574 | M | Declared in `CFFramework.hpp`; no class realises it | See row 15 | M | P2 |
| 45 | Nested deployment (`assemblyinstantiation`) | 3.1.3.3.2.2; Nested Deployment; SCA70 | M | DMD says `nested_deployment="false"` | Not generated | L | P3 |
| 46 | Application Backwards Compatible (SCA 2.2.2, naming service) | F.7.1; SCA544, SCA552-SCA558 | NA | DMD says `app_backwards_compatible="false"` | Not needed | - | - |

### 2.5 Framework services (3.1.3.5)

| # | Facility | Spec / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 47 | File | 3.1.3.5.1.1; SCA320-SCA337, SCA443 | M | IDL in `CF_framework.idl` only | No implementation | M | P2 |
| 48 | FileSystem | 3.1.3.5.1.2; SCA338-SCA375, SCA445-SCA448 | M | IDL only; `WFPlaceholders.idl` defines an empty FileSystem for CORBA | No implementation (Linux root directory, or a static read-only table on the RTOS) | M | P2 |
| 49 | FileManager | 3.1.3.5.1.3; SCA376-SCA384, SCA441, SCA461 | M | `fileMgr()` stub returns NOT_SUPPORTED | No mount table | M | P2 |
| 50 | File, FileSystem and FileManager components | 3.1.3.5.2.1-3; SCA397-SCA409 | M | - | As above | S | P2 |
| 51 | ManageableApplicationComponent file access through CF File | SCA166 | NA | Components do no file I/O | - | - | - |

### 2.6 Events and logging (3.1.2.1, 3.1.2.2)

| # | Facility | Spec / UoF / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 52 | StandardEvent types: StateChangeCategoryType, StateChangeType, StateChangeEventType, ComponentChangeType, ComponentChangeEventType | 3.1.2.2.2-3.1.2.2.3; Appendix C | M | The runtime holds the states (`wf.h` lines 573-575) but emits no event | Types, IDL and emission on every admin, operational or usage change | S | P1 |
| 53 | Event service (CosEventComm PushConsumer and PushSupplier) | 3.1.2.2.1; Event Channel; SCA454 | M | None | Static in-process channel; CORBA binding optional | M | P2 |
| 54 | Standard channels IDM_Channel and ODM_Channel | 3.1.2.2.1; SCA3 | M | `sca_demo` calls `registerWithEventChannel(..."IDM_Channel")`, which returns NOT_SUPPORTED | Two static channels | S | P2 |
| 55 | Domain events (ComponentChangeEvent on create, install, register) | SCA101 and the DomainManager requirements in 3.1.3.3.2.3 | M | - | Emit from the facade | S | P2 |
| 56 | Event connections in the SAD (`domainfinder type="eventchannel"`) | SCA88, SCA89 | M | The model's `event` connection class is written as a `control` port (`gen/sca/README.md` item 5) | Map model events to event-channel connections | M | P3 |
| 57 | Log service (OMG Lightweight Log) | 3.1.2.1; Log Capable; SCA453 | M | `wf_log` is a bounded console line | Static ring-buffer log with the LogProducer and LogConsumer operations; DCD and DMD `log_capable` flags | M | P1 |
| 58 | Required log records (ADMINISTRATIVE_EVENT, FAILURE_ALARM, ...) | SCA99, SCA100, SCA178 and others in the DomainManager and DeviceManager components | M | - | Emit from the facade | S | P2 |
| 59 | PRODUCER_LOG_LEVEL | SCA420, SCA421, SCA423 | M | See row 17 | Property in every PRF; filter in the runtime | S | P1 |

### 2.7 Domain profile (3.1.3.6; Appendices D and D-1)

The official D-1 DTDs define 128 element names. The two generated trees use 85 of them. The 43 not
emitted include `dependency`, `softpkgref`, `implref`, `stacksize`, `priority`, `runtime`,
`coreaffinity`, `deploymentdependencies`, `componentfactoryref`, `externalports`,
`assemblyinstantiation`, `devicethatloadedthiscomponentref`, `compositepartofdevice`,
`deployondevice`, `filesystemnames`, `services`, `structsequence` and `enumerations`. Validation
against the official DTDs is being done by another agent and is not repeated here.

| # | Facility | Spec / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 60 | XML header and DOCTYPE; DTD conformance | D-1.1; SCA501, SCA502, SCA463 | P | All generated XML has the declaration on line 1 and the DOCTYPE on line 2 (checked on both trees) | Official-DTD validation in progress (another agent) | S | P1 |
| 61 | SPD | D-1.6; SCA503 | P | `gen/sca/*.spd.xml` | `author` is a generator note; `type="sca_non_compliant"` | S | P2 |
| 62 | SPD `implementation` selection by `os` and `processor` | D-1.6; D-1 Att1 D-1.6, D-1.7 | P | zcu102 `MacScheduler.spd.xml`: `os` FreeRTOS, `processor` armv7-r | One implementation per component per deployment. No device-side `os_name` / `processor_name` allocation properties to match against | M | P1 |
| 63 | SPD `code` `stacksize` and `priority` | D-1.6 code; SCA75, SCA224 | M | Not emitted, although the model has `stack_bytes`, `priority` and `affinity` (`schemas/model.schema.json`) | Emit from the execution-context data | S | P1 |
| 64 | SPD `usesdevice` | D-1.6 | P | `usesdevice` with the descriptor-only property `wf.instance` (S-06) | Real allocation propertyrefs (for example `tx_channels`) | S | P2 |
| 65 | SPD `dependency` (`softpkgref`, `propertyref`) | D-1.6 | M | Not emitted | Shared-library or bitstream dependency; os/processor dependency | S | P2 |
| 66 | PRF | D-1.8; SCA494 | P | simple, simplesequence, struct, test, units, range, action | No `structsequence` or `enumerations`. No 64-bit simple type: the official DTD `simple/@type` has none, so this is a spec limit | S | P3 |
| 67 | SCD `componenttype` vocabulary | D-1.9.1.2; SCA495 | P | Writes `resource`, `device`, `service` | D-1.9.1.2 lists `APPLICATION_COMPONENT`, `DEVICE_COMPONENT`, `SERVICE_COMPONENT`, `EXECUTABLE_DEVICE_COMPONENT`, ... (S-15 can now be closed) | S | P1 |
| 68 | SCD ports and interfaces | D-1.9 | C | `supportsinterface` × 6 (application) and 9 (device); ports with `porttype` | Model events written as `control` | - | - |
| 69 | SAD core | D-1.10; SCA496 | C | `componentfiles`, `partitioning`, `hostcollocation`, `processcollocation`, `assemblycontroller`, `connections`, `deploymentprefs` | - | - | - |
| 70 | SAD `deviceusedbythiscomponentref` and `domainfinder` | D-1.10 | C | `ScaShowcase.sad.xml` connections `c_tx`, `c_rx`, `c_radio` | - | - | - |
| 71 | SAD `coreaffinity`, `deploymentdependencies` | D-1.10.1.3.1.2; SCA69, SCA575 | M | Not emitted | Emit from model affinity | S | P1 |
| 72 | SAD `componentfactoryref` | D-1.10 | M | Not emitted (S-03) | Needs WP-A | S | P2 |
| 73 | SAD `externalports` / external properties | D-1.10 | M | Not emitted | Expose model-level ports | S | P3 |
| 74 | DCD | D-1.11; SCA497 | P | `host_sim_apu.dcd.xml`, `zcu102_rpu.dcd.xml` | No DCD for a CPU domain that hosts only applications (zcu102 `apu`, S-03). No `deployondevice`, `compositepartofdevice` or `filesystemnames`. `domainmanager/@type="in_process"` (S-06) | M | P1 |
| 75 | DPD | D-1.7; SCA504 | C | `host_sim.dpd.xml` / `zcu102.dpd.xml`: board `hwdeviceregistration` with APU, RPU and PL children | Manufacturer "not stated in the board pack" | - | - |
| 76 | DMD | D-1.12; SCA498 | P | `ScaShowcase.dmd.xml` with every UoF attribute | Some attributes overstate: `channel_extension="true"`, `app_installable="true"` describe table operations. No `services` (SCA178) | S | P2 |
| 77 | PDD | D-1.13; SCA499 | C | `host_sim_host_linux.pdd.xml`: one channel, devicelist | One channel per deployment (by design) | - | - |
| 78 | ADD | D-1.14; SCA500 | C | `ScaShowcase.add.xml`: one `deploymentoption`, `channelref` | - | - | - |
| 79 | Common properties (`os_name`, `processor_name`, `supported_load_types`) | D-1 Attachment 1 | M | No DCE id `80BF17F0`, `9B445600` or `15f831a0` anywhere in the generator | Put them in the executable-device PRF of each CPU domain and in the SPD dependency | S | P1 |

### 2.8 Application deployment

| # | Facility | Spec / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 80 | Deployment algorithm (match, allocate, load, execute, connect, configure) | 3.1.3.3.2.2; SCA68, SCA71-SCA76, SCA81, SCA84, SCA85, SCA90 | P | Decided at generation time; `create()` allocates, initialises, configures and connects | Load and execute are NA (static). Matching (SCA68) is absent | M | P1 |
| 81 | Capacity allocation from allocation properties | SCA71, SCA72 | P | One unit per connected application component; `deploymentDependencies` overrides (`framework/README.md`) | Amount should come from the application's `usesdevice` propertyrefs | S | P1 |
| 82 | Deployment options and channels: ADD, PDD, `DEPLOYMENT_CHANNEL` | SCA92, SCA93; Channel Extension | P | ADD and PDD generated | `DEPLOYMENT_CHANNEL` not recognised (no match in the templates) | S | P2 |
| 83 | Pre-planned static deployment (ADD + PDD + SAD as the plan) | D.1.2; F.8 Lightweight | P | The generator fixes the deployment; ADD, PDD and DCD agree with `wf-ir.json` | Add a generated check that the compiled-in tables equal the XML (a "deployment plan verifier") and state it in the README | S | P1 |
| 84 | Execution affinity | SCA575; SAD `coreaffinity`, `processcollocation` | P | `processcollocation` is written; affinity is applied by the runtime (`pthread_setaffinity_np`) | Not in the SAD; `executionAffinityAssignments` is refused | S | P1 |

### 2.9 Transfer mechanism and IDL (3.1.2; Appendices E, E-1, E-2, E-3)

| # | Facility | Spec / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 85 | CORBA PSM, Full profile, control plane | E-2.6, E-2.7; CORBA Provider and CORBA Compliant; SCA452, SCA505, SCA506, SCA507 | P | `gen/sca_corba` (omniORB 4.3.2), `tests/sca_corba/test_jacorb_interop.py`. Struct values travel as nested `CF::Properties`, as E-2.7.1.1 asks | Component objects only; the facade (DomainManager and the rest) is not served over CORBA | M | P2 |
| 86 | CORBA/e LW and ULw profiles | E-2 Attachment 1 | M | `idl_features.hpp` exists, but no profile gate | No check that the IDL and servants stay inside LW or ULw. No ORB for the R5 | M | P2 |
| 87 | RT-CORBA features (thread pools, SERVER_DECLARED, ORB_init POA parameters) | E-2.7.2, Attachment 2; SCA508, SCA509 | M | - | Not used | M | P3 |
| 88 | Non-CORBA transfer (native transports) | 4.1 ("CORBA, JAVA, MHAL Communications Service, etc."); E-2.8 | P | `local_queue`, `shm_ring`, `unix_socket`, `axi_stream` | Positioning: see section 2.11 | S | P1 |
| 89 | Application IDL PIM profiles (Full, ULw; WINNF-14-S-0016) | E-1 | P | Port IDL generated (`gen/sca/idl/*.idl`), compiled by omniidl | No check against the ULw IDL profile (the normative list is in WINNF-14-S-0016, not in E-1) | S | P2 |
| 90 | Language mappings | E-3 (C, C++, C++11) | P | C++ (CORBA::) in `sca_corba`; the WaveForge C++ mapping uses `<cstdint>` types but is its own mapping (status results, spans) | No IDL-to-C mapping of CF for C components; the C++11 mapping is not followed | M | P3 |

### 2.10 Security and platform

| # | Facility | Spec / ids | St | Evidence | Gap | Eff | Pri |
|---|---|---|---|---|---|---|---|
| 91 | Security requirements in the SCA 4.1 core | Main spec and appendices | NA | `grep -i security` over all 15 official text files: one hit, the word "security domain" in D-1 (PDD channel) | The 4.1 core has no security requirements. Product security is out of scope here (see review 03) | - | - |
| 92 | PS-PL interfaces (AXI-Lite registers, AXI-Stream / AXI-DMA, reserved DDR + IPI) | 2.2.3 platform devices; E-2.6.3 ("Logical Devices are not restricted") | P | `gen/fpga/rtl`, `gen/fpga/include/*_regs.h`, Verilated bridge; `gen/target_stubs/wf_target_transports.c` is a STUB | No real target driver (hardware dependent) | L | P1 |
| 93 | APU↔R5 transport (RPMsg / OpenAMP) | Transfer mechanism for the platform | M | `rpmsg` only in the schema enum; `docs/status.md` "no RPMsg transport" | Needed for row 43 | L | P1 |

MHAL: SCA 4.1 names "MHAL Communications Service" only as one possible realisation technology
(section 4.1). The JTRS MHAL API is not part of the 4.1 core, so it is not counted as a row.
WaveForge's register map plus `axi_stream` plays the same role. An MHAL-style logical-destination
message layer over `axi_stream` would be a later option.

### 2.11 Units of Functionality and profiles (Appendix F)

| UoF (F.6) | WaveForge | Note |
|---|---|---|
| AEP Provider | P | See rows 2-3 |
| AppDeploymentData, DeviceMgrDeploymentData | C, P | The DCD flag is inconsistent (row 32) |
| AppReleasable | C | `Application::releaseObject` |
| Application Backwards Compatible | NA | - |
| Deployment | P | Static; no matching, load or execute |
| Management Registration / Un-Registration / Releasable | P / P / C | In-process only |
| CORBA Provider | P | Linux, omniORB, components only |
| Channel Extension | P | One channel |
| Event Channel, Log Capable, Log Producer | M | WP-B |
| Application Installable | P | Compiled-in SAD |
| Nested Deployment, PlatformComponentFactory Deployment | M | - |
| BaseComponent: LifeCycle, Controllable, Configurable, Interrogable, Releasable | C | Rows 6, 8, 10, 11 |
| BaseComponent: Connectable, Testable, AEP Compliant, CORBA Compliant, Component Registration / Un-Registration | P | - |
| BaseComponent: Event Producer, Event Consumer, Log Producer | M | - |
| Device: Allocatable, Manageable | C | - |
| Device: Aggregatable | M | - |
| Device: Loadable, Executable | NA | Static image |

On profiles (F.8): the **Lightweight Profile** (AEP Provider + Deployment) is the one to aim at.
The facade already goes beyond it (registration, un-registration, releasable), but only in-process.
The Medium Profile adds Management Registration across plug-and-play modules, which needs row 43.

Position of the native transports. The spec says the PIM "may be realized using a variety of
technologies" (section 4.1). E-2 constrains only CORBA platforms, and E-2.6.3/E-2.6.4 leave logical
devices and platform services unrestricted. WaveForge should present its transports as a
WaveForge-specific, non-standard PSM for the data plane. There is no standard SCA PSM for it, so no
SCA statement can be made about it. CORBA (E-2) is offered as the optional standard PSM for control
on Linux.

## 3. The owner's requirements and the SCA facilities they imply

| Owner requirement | SCA facilities implied | State |
|---|---|---|
| Components of type FPGA, Linux, bare metal and RTOS | SPD `implementation` per `os`/`processor` (D-1.6) with D-1 Att1 allocation properties; the AEP for Linux and LwAEP/ULwAEP for the RTOS and bare metal (Appendix B); FPGA as a DeviceComponent (2.2.3) | Linux and RTOS P; FPGA P (no device object, row 29); **bare metal M** (no target kind in the schema; ULwAEP absent) |
| Linux and PS-PL interfaces | Logical devices and transfer mechanism (E-2.6.3, section 4.1); DeviceComponent and CapacityManagement for the PL; LoadableInterface for bitstreams | P: simulation only, target stubs (rows 88, 92, 93) |
| Generated APIs and skeletons | Base application and device interfaces (3.1.3.2, 3.1.3.4); application IDL PIM profiles (E-1); language mappings (E-3); SCD/PRF | C for the interfaces; P for profile checks and mappings (rows 89, 90) |
| Threads and a timer service | SPD `stacksize`/`priority`, SAD `coreaffinity`, SCA575; AEP threads and timers (B.6.1.17, B.6.1.18); RT-CORBA thread pools | Runtime C (`wf_context`, `wf_timer`); descriptors M (rows 63, 71, 84). A timer service is not an SCA facility: it is a WaveForge extension |
| Zero dynamic memory (static pools in C, PMR for STL) | No SCA requirement. The Lightweight Profile and the ULw CORBA/AEP profiles favour it; dynamic deployment (load/execute, naming) conflicts with it, hence the NA rows | C pools (`wf_pool`), heap guard; **PMR P**: only a comment in the user template (`user_impl.c.j2`), no generated `std::pmr` resource (`docs/status.md`) |
| Agentic layer | No SCA counterpart. Useful for alignment work: AEP check A-CODE-10, plus a future IDL-profile check and requirement tagging | P (`host/wf/agent/`) |

## 4. Implementation work packages

Five packages run in parallel; a sixth runs afterwards. Each one touches its own files.

- **Shared files: one editor at a time.** These need a single owner, or one commit per package
  in turn:
  - `host/wf/generators/sca/framework/templates/CFFramework.hpp.tmpl`
  - `host/wf/generators/sca/framework/templates/Framework.cpp.tmpl`
  - `sca_demo.cpp.tmpl`
- **Suggested rule.** Each package adds its own new template or source file. It touches
  `Framework.*.tmpl` and `sca_demo.cpp.tmpl` only through a small, clearly marked hook.
- **Validation.** Every package must keep `pytest tests/sca tests/sca_framework tests/sca_corba`
  green, including the official-DTD validation the other agent is adding.

### WP-A: Factories and registries (application side)

- **Covers:**
  - ComponentFactory and BaseFactoryComponent: 3.1.3.1.1.1 and 3.1.3.1.2.2; SCA386-SCA389,
    SCA413, SCA414, SCA540, SCA541, SCA549, SCA574.
  - ApplicationComponentFactoryComponent: 3.1.3.2.2.4; SCA415, SCA521, SCA522.
  - SAD `componentfactoryref` (rows 15, 44, 72).
  - DomainInstallation install and uninstall events hook-ready (row 37).
  - The DCD `devicemgr_deployment_data` fix (row 32).
  - ApplicationFactory `create()` returning COMPONENTS_ID in specializedInfo (SCA576), and
    `DEPLOYMENT_CHANNEL` (SCA93).
- **Files:**
  - New: `host/wf/generators/sca/framework/templates/ComponentFactory.{hpp,cpp}.tmpl`.
  - `host/wf/generators/sca/framework/code.py` and `model.py`.
  - The SAD writer in `host/wf/generators/sca/descriptors.py` (the `componentfactoryref` block
    only).
  - The DCD attribute in `host/wf/generators/sca/framework/descriptors.py`.
- **Done when:**
  - A static per-process `ComponentFactory::createComponent` hands out pre-built components by id.
    A second create of the same id gives `CreateComponentFailure` (SCA389), and `releaseObject`
    releases everything it created (SCA574).
  - The SAD of the showcase carries a `componentfactoryref` for each application instance.
  - `create()` with `DEPLOYMENT_CHANNEL=["ch_host_linux"]` succeeds, and with another channel
    fails with `CreateApplicationRequestError`.
  - `sca_demo` has new steps for these.
  - New tests in `tests/sca_framework`.
- **Depends on:** nothing.
- **Size:** about 2-2.5 h.

### WP-B: Events and logging

- **Covers:**
  - StandardEvent types (3.1.2.2.2-3.1.2.2.3).
  - The event capability with PushSupplier and PushConsumer, and the static IDM_Channel and
    ODM_Channel (SCA3, SCA454).
  - EventChannelRegistry (SCA136-SCA142).
  - Event Producer and Consumer (SCA424, SCA425, SCA444).
  - Domain and state events (SCA101, and admin/operational/usage changes).
  - A Lightweight Log Service as a static ring (SCA453).
  - PRODUCER_LOG_LEVEL (SCA420, SCA421, SCA423).
  - Required log records (SCA99, SCA100, SCA178).
  - DMD/DCD `event_channel`, `log_capable` and `log_producer` set from reality.
  - Rows 17, 18, 40, 52-59.
- **Files:**
  - New: `runtime/src/wf_event.c` and `runtime/src/wf_logsvc.c` (static storage, bounded, no
    heap), with declarations added at the end of `runtime/include/wf/wf.h`.
  - New: `host/wf/generators/sca/framework/templates/Events.{hpp,cpp}.tmpl`.
  - `CF_StandardEvent.idl` written by `framework/idl.py`.
  - The PRF writer adds `PRODUCER_LOG_LEVEL` (`descriptors.py`, PRF function only).
- **Done when:**
  - `registerWithEventChannel(obj, id, "IDM_Channel")` returns OK.
  - An admin-state change on `radio` delivers one StateChangeEventType to a registered consumer.
  - `create()` puts one ComponentChangeEventType on ODM_Channel and one ADMINISTRATIVE_EVENT
    record in the log.
  - A failed `create()` (`--fail-initialize`) writes FAILURE_ALARM.
  - Records below PRODUCER_LOG_LEVEL are dropped.
  - Heap violations after the freeze stay 0.
  - Tests are in `runtime/tests` and `tests/sca_framework`.
  - The CORBA servants of the channels are optional (stretch).
- **Depends on:** nothing. WP-A, WP-C and WP-E call its hook later.
- **Size:** about 2.5 h; the CORBA binding is a stretch goal.

### WP-C: Device interfaces and the PL device

- **Covers:**
  - AggregateDeviceAttributes and AggregateDevice: 3.1.3.4.1.4 and 3.1.3.4.1.7; SCA266, SCA267,
    SCA292-SCA297, SCA313.
  - A board-level aggregate with its APU, R5 and PL children, and the child-device behaviour
    (SCA238, SCA299, SCA458), with DCD `compositepartofdevice` (rows 22, 26).
  - `<C>_Device` for FPGA instances over `<C>_regs.h`, so that configure and query reach the
    registers (row 29, S-03).
  - DeviceComponent `releaseObject` setting LOCKED and unregistering (SCA237, SCA241; row 25).
  - An ExecutableDevice per CPU domain with the D-1 Att1 `os_name`, `processor_name` and
    `supported_load_types` allocation properties (row 79).
  - Load and execute stay NOT_SUPPORTED.
- **Files:**
  - `host/wf/generators/sca/code.py` and `cpp_*_text.py` (device adapter).
  - `gen/sca/idl/CF_device.idl` text in the generator.
  - New: `host/wf/generators/sca/fpga_device.py` (or similar).
  - The DCD writer (DCD block only).
  - `tests/sca`, `tests/fpga`.
- **Done when:**
  - The showcase and the zcu102 IDL contain `AggregateDevice`.
  - A host_full/zcu102 build has `PhyLoopback_Device` whose `configure` writes the Verilated
    register block and whose `query` reads it back (Verilator test).
  - The parent's `releaseObject` releases its children.
  - The DCD validates against the official DTD.
- **Depends on:** nothing. It emits state events through WP-B's hook if present.
- **Size:** about 2.5 h; the FPGA adapter is the largest part.

### WP-D: Domain profile and deployment data

- **Covers:**
  - SPD `code/stacksize`, `priority`, `dependency` (`softpkgref`/`propertyref`), and real
    `usesdevice` propertyrefs (rows 63-65).
  - SAD `coreaffinity` and `deploymentdependencies` (rows 71, 84).
  - Allocation-property matching in `create()` (SCA68, SCA71) from `usesdevice` and the device
    PRFs (rows 34, 80, 81).
  - Honour `executionAffinityAssignments` when it equals the model, else refuse (SCA575).
  - SCD `componenttype` vocabulary per D-1.9.1.2 (row 67).
  - A DCD for every CPU domain, including the zcu102 `apu` (row 74).
  - DMD UoF attributes that state only what is realised (row 76).
  - Close S-06 by replacing `wf.instance` with a real allocation property where possible.
  - The "deployment plan verifier": a generated test that the compiled-in tables equal the
    SAD, DCD, PDD and ADD (row 83).
- **Files:** `host/wf/generators/sca/descriptors.py` (SPD, SAD, SCD and DCD writers),
  `host/wf/generators/sca/framework/descriptors.py` and `model.py`, the `create()` section of
  `Framework.cpp.tmpl` (marked hook), `tests/sca`, `tests/sca_framework`.
- **Coordination:** coordinate with the agent doing the official-DTD validation. The same
  writers are touched.
- **Done when:**
  - Every generated descriptor validates against the official DTDs.
  - The SPD carries `stacksize` and `priority` equal to the model's context.
  - The SAD carries `coreaffinity`.
  - `create()` refuses a device whose `tx_channels` capacity is too small, with a clear reason.
  - `tests/sca` checks the SCD vocabulary.
  - zcu102 generates `zcu102_apu.dcd.xml`.
- **Depends on:** the DTD agent's commit for the shared writers.
- **Size:** about 2.5 h.

### WP-E: Framework services (File, FileSystem, FileManager)

- **Covers:**
  - File, FileSystem, FileManager and their components: 3.1.3.5.1 and 3.1.3.5.2.1-3;
    SCA320-SCA384, SCA397-SCA409, SCA441, SCA443, SCA445-SCA448, SCA461.
  - DeviceManager creating a FileSystem per OS file system and DomainManager `fileMgr` mounting
    them (SCA217, SCA218; rows 35, 42, 47-50).
  - The SCA1 limits (40-character file names, 1024-character paths).
- **Design:**
  - On Linux, a POSIX-root FileSystem confined to one directory, with a fixed table of open
    files and no heap after the freeze.
  - On the RTOS, a static read-only FileSystem over generated constant blobs (for example the
    descriptors themselves).
- **Files:** new `host/wf/generators/sca/framework/templates/FileServices.{hpp,cpp}.tmpl`, the
  `fileMgr()` hook in `Framework.cpp.tmpl`, `CF_framework.idl` text, and `tests/sca_framework`.
- **Done when:**
  - `fileMgr().list("/")` shows the mounts.
  - open, read, write, close and remove work under the root, and `..` escapes are refused.
  - `InvalidFileName` is raised for more than 40 characters.
  - `sca_demo` reads the SAD through FileManager.
  - Heap violations stay 0.
- **Depends on:** nothing.
- **Size:** about 2 h.

### WP-F: Multi-node control plane, APU↔R5 (after WP-A to WP-E)

- **Covers:**
  - A DeviceManager per CPU domain registering with one DomainManager (SCA216; row 43).
  - A control proxy on Linux for R5 components over an RPMsg-style link (row 93).
  - Medium Profile alignment.
- **Files:** `runtime/transports/` (new rpmsg transport, with a host simulation over `shm_ring`
  first), framework templates, board packs.
- **Done when:** `host_split` drives the RTOS-simulator components through the Linux facade
  (`initialize`, `configure`, `start`, `stop`).
- **Hardware dependency:** the real RPMsg on the ZCU102 can only be verified on hardware.
- **Size:** more than 2.5 h; start with the simulated link.

Not in any package, and why:

- Loadable/Executable on the target (bitstream and remoteproc): hardware dependent.
- CORBA/e ULw on the R5: needs a ULw ORB.
- RT-CORBA: P3.
- Nested deployment: P3.
- SCA 2.2.2 backwards compatibility: not needed.
- The IDL-to-C mapping: P3.

## 5. Quick wins (S effort)

1. **AEP tables.** Replace the indicative `host/wf/agent/aep_profiles.json` with Appendix B
   Tables 1-21 (MAN/NRQ/PRT per AEP, LwAEP and ULwAEP), add ULwAEP, and remove the "indicative"
   label. Also run the check on the OSAL and report the NRQ calls found in this review.
2. **SIGQUIT.** Install a SIGQUIT handler (orderly stop) in `runtime/platform/posix`
   (SCA167, SCA314).
3. **SCD `componenttype`.** Use the D-1.9.1.2 names (`APPLICATION_COMPONENT`,
   `DEVICE_COMPONENT`, `SERVICE_COMPONENT`).
4. **Execution data in descriptors.** Emit SPD `stacksize` and `priority` and SAD `coreaffinity`
   from the model's execution contexts.
5. **PRODUCER_LOG_LEVEL.** Add the property to every PRF and a level filter on `wf_log`.
6. **`DEPLOYMENT_CHANNEL`.** Recognise it in `create()` (SCA93).
7. **Common properties.** Add `os_name`, `processor_name` and `supported_load_types` (D-1 Att1
   ids) to the executable-device PRF.
8. **DCD and DMD flags.** Set `devicemgr_deployment_data` to match the facade, and give the DMD
   UoF flags only the values the facade realises.
9. **Generated `sca_mapping.md`.** Fix its checklist:
   - PRF `test` is listed as "Not supported" although it is emitted;
   - the AEP check is listed as "Not supported" although A-CODE-10 exists;
   - `CF::ResourceComponent` is not an SCA 4.1 type (S-04).
10. **README alignment statement.** Generate a one-table "UoF alignment statement" in
    `gen/sca/README.md` (section 2.11 of this file), worded as alignment, never as conformance.

## 6. Status after implementation (16 December 2026)

The rows below were changed by work package SCA-REST (`docs/review/wp/SCA-REST.md`). The table in
section 2 is left as it was: it is the record of the analysis. "Now" uses the status values of
section 2. Every item is SCA 4.1-aligned work on the generated facade; none of it is assessed.
Object references are in-process strings (`wfref:<kind>:<name>`), not CORBA IORs. Test paths are
below `tests/`, generated paths below `gen/sca/`.

| Row | Before | Now | Evidence (test or file) |
|---|---|---|---|
| 26 Child DeviceComponent (SCA299, SCA458, SCA238) | M: not generated | C: the DeviceManager starts the board aggregate with COMPONENT_REGISTRY_IOR and DEVICE_ID (SCA442). The executable device, the board's child, is created by the DCD's platform component factory with DEVICE_ID and Composite_DEVICE_IOR (SCA438). It joins the aggregate (SCA458) and sets identifier and compositeDevice (SCA299). Shutdown releases the parent first, which releases its children (SCA238, SCA152). Both are in `registeredDevices` | `sca_framework/test_fw_platform_deployment.py` (`test_tables_follow_the_dcds`, `test_exec_params_failure_and_edge_cases`); `sca_framework/exec_params_check.cpp`; `sca_framework/test_fw_demo.py::test_platform_devices_deployed_with_exec_params`; `framework/src/PlatformDeployment.cpp`, `include/wf_sca/ExecParams.hpp` |
| 28 PlatformComponentFactoryComponent (SCA416, SCA527, SCA567) | M: DCD said `platformcomponentfactorydeployment="false"`, not generated | C: every CPU DCD with the facade places one factory, and `platformcomponentfactorydeployment="true"`. `componentfactoryref` names it on the executable device and on the process's devices and services. The DeviceManager executes it with COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449). createComponent deploys only devices and services (SCA416) and takes DEVICE_ID / Composite_DEVICE_IOR (SCA438) or SERVICE_NAME (SCA439). It also takes the `factoryparam` values of `componentfactoryproperties`, in the D-1.11.1.4.1.5.1 precedence. It checks them against the component's declared factoryparam properties (type, range, max_length, the value the static image holds) and refuses unknown ones. releaseObject releases what it created. SCA-LAST: the SPD's stacksize and priority are passed as STACK_SIZE and PRIORITY qualifiers (SCA226) and checked; struct factoryparam values (`structref`, one `simpleref` per member) and sequence values (`simplesequenceref`) are passed and checked member by member and element by element; `u64`/`i64`/`i8` values also match the PRF types `ulong`/`long`/`short`. Not done: `structsequenceref` (the model has no struct sequence) | `sca_framework/test_fw_platform_factory.py` (generation for every example; build tests: a service, and a showcase copy whose RadioDevice has factoryparam properties, including a DCD value the image does not hold); `framework/src/PlatformComponentFactory.cpp` |
| 56 Event connections in the SAD (SCA88, SCA89) | M: the model's event class was written as a control port | C: a connection with `event_channel` becomes supplier and consumer `connectinterface` halves with `domainfinder type="eventchannel"` in the SAD and DCDs. `create()` connects them to the in-process channel and creates a missing channel (SCA89); teardown disconnects them. The messages still travel on the native transport | `sca_framework/test_fw_event_connections.py`; `framework/src/EventConnections.cpp` |
| 65 SPD `dependency` (`softpkgref`) | M: not emitted | NA: all code is linked statically into one image per process, so there is no shared library or other loadable file to reference. Each SPD says so in a comment | `sca_framework/test_fw_platform_deployment.py::test_spds_say_why_there_is_no_softpkgref` |
| 74 DCD | P: no `deployondevice`, `compositepartofdevice` or `filesystemnames` | C for the elements named: every non-FPGA placement of a model component has `deployondevice` = the executable device of its DCD, in DTD order, and the facade checks it at `registerDevice`. The factory has none: it is part of the device manager's process. Linux DCDs have `filesystemnames` (mount `/<board>_<domain>`). RTOS DCDs have none, because there is no OS file system there. `domainmanager/@type="in_process"` is unchanged | `sca_framework/test_fw_platform_deployment.py` (`test_deployondevice_names_the_executable_device_of_the_same_dcd`, `test_filesystemnames_only_for_linux_domains`, `test_dcds_with_deployondevice_are_valid_against_the_dtd`) |
| 77 PDD | C: one channel per deployment | C: `deployment.sca_channels` declares several channels (errors E-CHAN-01..03). The PDD has one `channel` element per channel; without the field there is one channel, as before | `sca_framework/test_fw_channels.py` (`test_pdd_has_every_channel_with_its_devices`, `test_pdd_and_add_are_valid_against_the_dtds`) |
| 78 ADD | C: one `deploymentoption`, one `channelref` | C: one `channelref` per channel, in precedence order | `sca_framework/test_fw_channels.py::test_add_lists_the_channels_in_precedence_order` |
| 82 Deployment options and channels, `DEPLOYMENT_CHANNEL` (SCA92, SCA93) | P: `DEPLOYMENT_CHANNEL` not recognised | C: `create()` without DEPLOYMENT_CHANNEL uses the first ADD channel that holds every device the application uses (SCA95, SCA96). A DEPLOYMENT_CHANNEL that names only channels that cannot host it is refused | `sca_framework/test_fw_channels.py` (`test_tables_carry_the_channels_and_whether_they_host`, `test_demo_uses_the_first_channel_that_can_host`) |
| 22 AggregateDeviceAttributes and AggregateDevice (SCA-FINAL check) | M: not in `idl/CF_device.idl` | C (implemented by WP-C; the mapping row of `sca_mapping.md` said "Not supported" and now says "Supported"): `idl/CF_device.idl` declares both with the shape of Appendix C; `CF::DeviceComponent` inherits AggregateDeviceAttributes | `sca/test_sca_appendix_c.py`, `sca_corba/test_sca_corba_reference_idl.py` |
| 64 SPD `usesdevice` (SCA-FINAL, S-06) | P: `wf.instance` for a device without an integer allocation property | C: `wf.instance` is written nowhere. A device without an integer allocation property declares the runtime's built-in capacity `wf.users` (PRF `ulong`, readonly, allocation, action external; total = distinct instances connected to the device instance, `WF_USERS_CAPACITY_ID` in `wf/wf.h`), `usesdevice` asks one unit per instance, and `create()` allocates it through `wf_app_allocate_capacity`. SCA-LAST: `query` returns `wf.users` (total) and `wf.users.allocated`, also in query of all properties; `configure` refuses both | `sca/test_sca_deployment_data.py::test_a_device_without_a_capacity_is_named_by_the_built_in_users_capacity`, `sca/test_sca_descriptors.py`, runtime `test_sca` (`test_users_capacity`), `sca_framework/test_fw_demo.py` |
| 74 DCD `domainmanager` (SCA-FINAL, S-06) | P: `type="in_process"` | C: `type="resolve_initial_reference"` with the domain's name (D-1 1.11.1.6). The program binds the DomainManager as an initial reference of that name; each DeviceManager resolves its DCD's name and calls `registerComponent` (3.1.3.3, `framework/include/wf_sca/DomainRegistration.hpp`); `localfile` and `ior_string` are refused with NOT_SUPPORTED. `sca_demo`, `sca_main` and (SCA-LAST) `sca_split_demo` register this way. Without the facade the placeholder name is kept with the same type | `sca_framework/test_fw_domain_registration.py`, `sca_framework/test_fw_demo.py` (SEQUENCE) |
| S-10 Appendix C declarations (SCA-FINAL) | P: no per-declaration list | C: `gen/sca/appendix_c_coverage.md` lists the 213 declarations of the official Appendix C IDL: 179 generated with their file, 34 not generated with the reason, and the 3 WaveForge composites. A test checks the committed list against the IDL found (official, else the third-party copy; skipped when none) and against omniidl | `sca/test_sca_appendix_c.py` |
| 63 SPD `stacksize` and `priority` (SCA75) and 42 DeviceManagerComponent (SCA224, SCA226) (SCA-LAST) | M / P: emitted in the SPD, not used | C: `framework/src/ExecOptions.cpp` holds each SPD's values. `ApplicationFactory::create` passes them as execute options to the component's execution contexts before the threads start (SCA75): priorities keep their distances, stacks scale to the SPD's value, values outside the model's limits (priority 0 .. 99, stack 1024 .. 16777216 bytes) refuse create with CREATE_APPLICATION_ERROR. The DeviceManager passes a device's or service's values as STACK_SIZE / PRIORITY createComponent qualifiers (SCA226), which the factory checks. SCA224 NA: the framework components are in the image and have no SPD stacksize or priority. Once the threads run, the values are refused (`WF_STATE`) | `sca_framework/test_fw_exec_options.py`, runtime `test_sca` (`test_exec_options`), `sca_framework/test_fw_demo.py` (SEQUENCE) |
| 3.1.3.4.1.6 ExecutableInterface execute options (SCA287, SCA288) (SCA-LAST) | P: EXECUTE_FAIL for any call | C: `execute` checks STACK_SIZE and PRIORITY first and returns INVALID_OPTIONS with the invalid items flagged (SCA287); valid options then get EXECUTE_FAIL with CF_ENOTSUP (SCA288), since a static image starts no process | `sca_framework/test_fw_exec_options.py::test_execute_checks_the_options_before_refusing`, `sca_framework/test_fw_demo.py` |

Rows 22, 64, 74 (domainmanager) and S-10 were changed by work package SCA-FINAL (`docs/review/wp/SCA-FINAL.md`).
Rows 28, 64, 74 (domainmanager), the row for rows 63/42 and the execute-options row were changed by work package SCA-LAST (`docs/review/wp/SCA-LAST.md`).

`sca_split_demo` (deployments with an RTOS-simulator process) also deploys the platform devices of
each DeviceManager's DCD before that manager's other devices; in host_split the rpu executable device
joins the board of the apu DCD through its factory (`sca_framework/test_fw_split.py`,
`test_split_demo_drives_the_remote_component`).
