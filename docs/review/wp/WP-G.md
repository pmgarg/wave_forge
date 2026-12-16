# WP-G: framework facilities and the core framework over CORBA, and the DomainInstallation follow-up

Status: implemented and tested (see "Tests"). SCA 4.1-aligned; nothing here is assessed.
Inputs: WP-A (row 37 observer hook), WP-B (events and log API), WP-E (file services), the
optional CORBA backend `host/wf/generators/sca_corba/` (omniORB 4.3.2).

## 1. DomainInstallation records and events (follow-up of WP-A and WP-B)

- `DomainManager::installApplication` / `uninstallApplication` (facade, `Framework.cpp.tmpl`, two
  lines marked `WP-G hook` right after the WP-A `notifyInstallation` hook) call the new
  `wf_sca::events::applicationInstallation(domainId, installed, factory)`
  (`Events.hpp.tmpl` / `Events.cpp.tmpl`, marked `WP-G hook`):
  - one ADMINISTRATIVE_EVENT record of the domain manager: `installApplication: application factory <id> (<SAD>)`
    or `uninstallApplication: ...` (SCA114, SCA123);
  - one ComponentChangeEventType ADDED / REMOVED on ODM_Channel, producer = the domain manager,
    domainComponent = the ApplicationFactoryComponent's ComponentType (SCA116, SCA125).
- `DomainManager::refuse` (marked `WP-G hook`): a refused install or uninstall writes one
  FAILURE_ALARM record (SCA115, SCA124); an unknown or empty file name gives the text
  `installApplication::invalid file is <name>` (SCA119), an invalid profile
  `installApplication::invalid Profile is <name>` (SCA121) (new `events::applicationInstallationFailed`).
- `sca_demo`: two new steps (function `wpg_installation` at the end of `sca_demo_events.inc.tmpl`,
  two calls in `sca_demo.cpp.tmpl` marked `WP-G hook`):
  `installApplication: ODM_Channel ComponentChangeEventType ADDED <id>, 1 ADMINISTRATIVE_EVENT record, refused install: 1 FAILURE_ALARM`
  (the step makes one refused `installApplication("wpg_no_such_waveform.sad.xml")` itself) and
  `uninstallApplication: ODM_Channel ComponentChangeEventType REMOVED <id>, 1 ADMINISTRATIVE_EVENT record`.
  Both run with 0 heap violations, also in the `--fail-initialize modem` run.

## 2. Framework facilities served over CORBA

When the sca backend writes the framework facade (`gen/sca/framework/idl/{CF_framework,CF_StandardEvent,CosEventComm}.idl`
and `framework/src/{FileServices,framework_files}.cpp`), `Plan.has_framework` is true and
`idl_features.hpp` has `WF_CORBA_HAS_FRAMEWORK 1`. Then:

- **IDL**: the three framework IDL files are compiled into the stubs (omniidl gets
  `-I gen/sca/framework/idl`). `CF_framework.idl` defines `CF::FileSystem`, so `idl/WFPlaceholders.idl`
  is still written (the JacORB project names it) but not compiled into the C++ programs.
- **Server** (`src/framework.cpp`, `include/wf_corba/framework.hpp`, new templates; hooks marked
  `WP-G` in `server.hpp.tmpl` / `server.cpp.tmpl`): two more objects in the reference file and the
  naming context, `fileManager` and `eventChannelRegistry`.
  - `CF::FileManager` (and `CF::FileSystem`, `CF::File`) over the facade's `DomainFileServices`
    (WP-E `MountFileManager` with the read-only `StaticFileSystem` of the domain profile at
    `/domain`, compiled into the server with `CF=WFCF`, library `wf_corba_file_services`). Every
    operation is delegated; statuses become the IDL exceptions (InvalidFileName, FileException,
    File::IOException, InvalidFilePointer, UnknownFileSystemProperties, NonExistentMount, ...).
    `open`/`create` activate a `CF::File` servant that `close` deactivates. `getMounts` returns
    `/domain` with a `CF::FileSystem` object; `mount` accepts only that object (a remote file system
    cannot be called from the static facade: `InvalidFileSystem`). Extended in 4.4.
  - `CF::EventChannelRegistry` over the runtime channels (`wf_event_connect_consumer` /
    `wf_event_disconnect_consumer`): nil object -> `InvalidObjectReference` (SCA137), unknown
    channel -> `InvalidEventChannelName` (SCA138, SCA141), same id again -> `AlreadyConnected`
    (SCA139), not connected -> `NotConnected` (SCA142). The registering object must narrow to
    `CosEventComm::PushConsumer`; each StateChangeEventType / ComponentChangeEventType of the
    channel is pushed to it as an `any` holding the StandardEvent struct.
  - Heap: the runtime calls the consumer callback in the producer's thread (possibly a strict
    execution context). The callback only copies the `wf_std_event` into a fixed ring of 64
    entries under a mutex (no heap, no CORBA call; a pytest checks the callback body). A
    dispatcher thread of the CORBA layer builds the `any` and calls `push` (it allocates, like the
    ORB threads). `heap_violations` of the server stays 0. The server log ends with
    `event channels: <n> event(s) pushed to remote consumers, <n> failed, <n> dropped`.
  - `WFLog::LogConsumer` (object `logConsumer`, new `idl/WFLog.idl`, WaveForge-specific): the query
    side of the runtime's log ring: `get_max_size`, `get_current_size`, `get_n_records`,
    `get_record_id_from_time`, `retrieve_records`, `retrieve_records_by_level`,
    `retrieve_records_by_producer_id` (inout currentId / howMany). Names follow the OMG Lightweight Log
    Service LogStatus / LogConsumer, but it is a subset in its own module (not `CosLwLog`), labelled so
    in the IDL and the README. The server writes one ADMINISTRATIVE_EVENT record after `initialize`
    and one after a successful release.
  - A registered consumer gets a 2 s client call timeout (`omniORB::setClientCallTimeout`): a consumer
    that stops answering cannot hold the dispatcher or the end of the server (checked by hand: client
    killed while registered -> 1 failed push, the server ends on SIGTERM at once, heap_violations 0).
  - ODM_Channel in the server: `initialize` of the application object publishes a
    ComponentChangeEventType ADDED of the application (APPLICATION_MANAGER_COMPONENT, producer = the
    application identifier), a successful release publishes REMOVED (as `create`/`releaseObject` do
    in the facade, SCA101). IDM_Channel: the state changes the device adapters already publish (WP-B).
- **Client** (`client/sca_corba_client_framework.inc`, hooks in `client.cpp.tmpl`, scenario `full`):
  the client activates its own POA and two `PushConsumer` servants, then:
  `resolve framework objects`, `FileManager.getMounts` (/domain), `FileManager.list /domain/*.sad.xml`,
  `FileManager.list /domain/*`, `FileManager.open+read the SAD` (size, read in 4 KiB pieces, close),
  `FileManager.query SIZE`, refused `open /domain/../x` (InvalidFileName) and `remove` (FileException,
  read-only), `resolve framework objects` also narrows `logConsumer`, `registerWithEventChannel` on ODM_Channel and IDM_Channel, refused register again /
  NO_Channel / nil, after `initialize` the `ODM_Channel event` (ComponentChangeEventType ADDED of
  the application), `LogConsumer.retrieve_records_by_producer_id` (the server's ADMINISTRATIVE_EVENT
  record of `initialize`), after the device steps the `IDM_Channel event` (adminState LOCKED/UNLOCKED of
  the first device: StateChangeEventType ADMINISTRATIVE_STATE_EVENT -> LOCKED), and before
  `releaseObject` the unregistration (again -> NotConnected). It still ends `RESULT ok`.
- **IDL check**: `tests/sca_corba/test_sca_corba_framework.py` compares, with the existing
  omniidl signature back end, `CF::File`, `CF::FileSystem`, `CF::FileManager`,
  `CF::EventChannelRegistry`, `CF::FileException` and the five StandardEvent types of the
  generated framework IDL with the official Appendix C IDL in `third_party/sca41-official/idl`
  (read in place, nothing copied): no difference (a forward declaration of `CF::FileSystem` in
  `CF_device.idl` is ignored). `CosEventComm.idl` is not in Appendix C; since the follow-up (4.1)
  it carries `#pragma prefix "omg.org"`.

## 4. Follow-up: core framework over CORBA, channel administration, file systems, Java consumer

### 4.1 OMG repository ids of CosEventComm

`host/wf/generators/sca/framework/events.py` (WP-B file, one line): `COS_EVENT_COMM_IDL` has
`#pragma prefix "omg.org"`, so the ids are `IDL:omg.org/CosEventComm/PushConsumer:1.0` etc. Every
user was checked: the C++ stubs (omniidl), the server's `_narrow` / `_is_a`, the client servants
and the JacORB client (DSI `_all_interfaces` uses the OMG id). Test:
`test_sca_corba_framework.py::test_cos_event_comm_has_the_omg_repository_ids` (compiles the IDL
with omniidl and reads the ids from the stubs).

### 4.2 CosEventChannelAdmin (push model) on IDM_Channel and ODM_Channel

- New `idl/CosEventChannelAdmin.idl` (sca_corba, written for WaveForge from the OMG Event Service
  names; push subset: `AlreadyConnected`, `TypeError`, `ProxyPushConsumer`, `ProxyPushSupplier`,
  `ConsumerAdmin`, `SupplierAdmin`, `EventChannel`; `#pragma prefix "omg.org"`).
- `framework.cpp`: two more objects in the reference file / naming context, `IDM_Channel` and
  `ODM_Channel` (`EventChannelServant`). `for_consumers().obtain_push_supplier()` gives a
  `ProxyPushSupplier`; `connect_push_consumer` connects the consumer to the runtime channel through
  the same slots and dispatcher as `EventChannelRegistry` (nil -> `BAD_PARAM`, twice ->
  `AlreadyConnected`, no free slot -> `NO_RESOURCES`); `disconnect_push_supplier` leaves.
  `for_suppliers().obtain_push_consumer()` gives a `ProxyPushConsumer`: `connect_push_supplier`
  (nil allowed) registers a runtime supplier; `push` before it -> `CosEventComm::Disconnected`;
  `push` takes a StateChangeEventType, a ComponentChangeEventType or an `unsigned long` (user
  event) and calls `wf_event_push`; anything else, or an id longer than the runtime's 64 octets,
  -> `BAD_PARAM`. At most 64 proxies (`NO_RESOURCES`); `destroy` -> `NO_PERMISSION` (the channels
  are static, SCA3). When the server stops it calls `disconnect_push_consumer` /
  `disconnect_push_supplier` of the connected peers (2 s call timeout) before the dispatcher ends.
- The runtime callback is unchanged (copy into the fixed ring, no heap; its pytest still passes).

### 4.3 The domain server: DomainManager, DeviceManager, ApplicationFactory, ApplicationManager

`<model>_corba_domain` (new templates `domain.hpp.tmpl`, `domain.cpp.tmpl`, `WFDomain.idl.tmpl`;
generated when the facade has the application manager and one served process has a facade main).
It links the facade (`wf_corba_facade`: the `wf_sca_framework` sources with `CF=WFCF`, without
the file services already in `wf_corba_file_services`) and boots it like
`gen/sca/framework/main/<process>_sca_main.cpp`: `Node.boot`, `attachRemoteProcesses` when the
deployment has RTOS-simulator processes, the DeviceManagers (placement new) with
`createFileSystem(<fs-root>/<label>)`, `registerDevice`, `registerComponent`, then
`installApplication`. Then it serves (each object also in the naming context `<model>.domain`):

- `domainManager` (`WFDomain::DomainManagerComponent : CF::DomainManager, CF::DomainInstallation,
  CF::EventChannelRegistry`): `identifier`, `domainManagerProfile`, `managers`, `applications`,
  `applicationFactories`, `fileMgr` (also writes the facade's SCA182 record),
  `installApplication` (`CF::InvalidProfile`, `CF::InvalidFileName`, `ApplicationAlreadyInstalled`,
  `ApplicationInstallationError`), `uninstallApplication` (`InvalidIdentifier`,
  `ApplicationUninstallationError`), the registry operations.
- `deviceManager:<label>` (`WFDomain::DeviceManagerComponent`): `identifier`, `label`,
  `deviceConfigurationProfile`, `deployedComponents`, `fileSys`, `shutdown` (refused with
  `BAD_INV_ORDER` while an application exists, `ReleasableManager::shutdown` has no raises
  clause). The last shutdown ends the server.
- The ApplicationFactory (`WFDomain::ApplicationFactoryComponent`, from `applicationFactories`;
  gone with `OBJECT_NOT_EXIST` after uninstall): `create` converts `initConfiguration` (typed,
  per property; unconvertible -> `InvalidInitConfiguration`), `deviceAssignments`,
  `deploymentDependencies` (string, string sequence, scalar; else `CreateApplicationError`
  `CF_EINVAL`) and `executionAffinityAssignments`, and maps the facade's refusals to
  `InvalidInitConfiguration` (with the invalid items), `CreateApplicationRequestError` (the
  assignments the facade names) and `CreateApplicationError`.
- The ApplicationManager (`WFDomain::ApplicationManagerComponent : CF::ApplicationManager`):
  `start` (the heap freeze on the first one), `stop`, `configure` / `query` (`<inst>.<prop>` or a
  property of the assembly controller, exact type), `runTest`, `connectUsesPorts` /
  `disconnectPorts` / `getProvidesPorts`, `deployedComponents`, `releaseObject` (deactivates the
  object: later calls -> `OBJECT_NOT_EXIST`).
- Serialisation (FIX-SCA S-12): every servant operation takes the server's facade lock
  (`wf_corba::facadeMutex()`, shared with the framework servants); facade calls after the freeze
  run inside a `wf_heap_thread_strict` scope, so an allocation on that path would be counted.
- End: last DeviceManager shut down, or SIGINT/SIGTERM. Requests are discarded, then the server
  stops and releases a remaining application, uninstalls, shuts the managers down, detaches the
  remote processes, halts the node and prints `WF_RESULT` (`"sca": {"entry": "corba domain
  server", "application": ...}`); exit 0 only when nothing failed and `heap_violations` is 0.
- Options: `--ior-file`, `--naming`, `--fs-root DIR` (default `sca_fs`), `--quiet`, `-ORB...`.

### 4.4 POSIX file systems of the DeviceManagers over CORBA

`FileManagerServant` is now generic over any `WFCF::FileManager`: in the domain server it serves
the DomainManager's `MountFileManager` (`/domain` plus `/<label>` of each DeviceManager, the
facade's `PosixFileSystem`, read-write). Each mounted file system gets one `FileSystem` servant
(created when first needed); `getMounts` and `DeviceManager.fileSys` return them; `mount` accepts
any object this server serves (`_is_equivalent`), anything else -> `InvalidFileSystem`. `.`/`..`
in names are refused by the facade (`CF::InvalidFileName`).

### 4.5 Client `--scenario domain`

`client/sca_corba_client_domain.inc` (about 50 steps against the reference waveform): resolve and narrow
the DomainManager, managers, deployedComponents, factories, applications; files (create + write in
`/<label>`, read back through `DeviceManager.fileSys`, mount + unmount `/extra`, four refusals,
remove); ODM_Channel through CosEventChannelAdmin; registry on the DomainManager; four refused
creates (unknown initConfiguration, unknown device, unknown DEPLOYMENT_CHANNEL, structured
deploymentDependency); create with `--set` values as initConfiguration (read back); ODM ADDED;
five refusals on the application (configure, query, connectUsesPorts, DeviceManager.shutdown,
second create); start, wait for `--expect` values (else `--run-ms`), query, stop, refused restart,
releaseObject, ODM REMOVED, `OBJECT_NOT_EXIST` after release, refused create after release;
uninstall / install with four refusals; disconnect, unregister, DeviceManager.shutdown.
`k_domain_properties` lists the scalar properties of the process (writable flag): `--set` takes a
writable one, `--expect` any. The `full`, `per-component`, `negative` scenarios are unchanged
(`application` object path); `full` gained the CosEventChannelAdmin steps on IDM_Channel (4.2).

### 4.6 Java event consumer (JacORB)

`tests/sca_corba/jacorb_client/.../OdmConsumer.java`: a `CosEventComm::PushConsumer` written as a
DSI servant (`DynamicImplementation`), connected to `ODM_Channel` with DII requests
(`for_consumers`, `obtain_push_supplier`, `connect_push_consumer`), so no CosEvent stub is needed
and the client still compiles from any generated tree. It decodes the ComponentChangeEventType
from the `any` with the TypeCode it carries (member and enumerator names). Against the omniORB
server of examples/sca_showcase: `ODM_Channel connect_push_consumer ok`, refused
`connect_push_consumer again` (CosEventChannelAdmin::AlreadyConnected, via the DII exception
list), `ODM_Channel event ok  ComponentChangeEventType ADDED ScaShowcase.apu_main
(APPLICATION_MANAGER_COMPONENT) from ScaShowcase.apu_main`, `disconnect_push_supplier ok  1
event(s) received`; the server logs 1 pushed, 0 failed.

## Requirement ids / gap rows

| Row | Ids | Result |
|---|---|---|
| 37 DomainInstallation | SCA114, SCA115, SCA116, SCA119, SCA121, SCA123, SCA124, SCA125 | FULL for the events and records (the facade still installs only the compiled-in SAD, SCA113 unchanged) |
| 55 Domain events | SCA116, SCA125 (install/uninstall) | FULL now for create, release, register, unregister, install, uninstall |
| 53 Event service push model | SCA454 | PARTIAL -> push model over CORBA for remote consumers and suppliers: EventChannelRegistry and CosEventChannelAdmin push proxies on IDM_Channel / ODM_Channel, OMG repository ids; no pull model, no typed channels, channels static |
| 40 EventChannelRegistry | SCA136-SCA142 | FULL in-process (WP-B) and now also served over CORBA |
| 48, 49, 47 FileSystem / FileManager / File | SCA320-SCA384 (as WP-E) | served over CORBA: the read-only domain profile, and in the domain server each DeviceManager's POSIX directory (read-write) and its `fileSys`; `mount` takes file systems of this server only |
| 85 CORBA PSM, control plane | SCA452 | PARTIAL -> much narrower: components + application (before); FileManager, EventChannelRegistry, event channels; and the domain server serves DomainManager (+ DomainInstallation, EventChannelRegistry), DeviceManager, ApplicationFactory and ApplicationManager over CORBA. Still missing: ComponentRegistry registration from outside the process, more than the one compiled-in domain / application, Loadable/Executable devices over CORBA |
| 57 Log service | SCA453 | PARTIAL (as WP-B) + query over CORBA through a WaveForge interface (`WFLog::LogConsumer`), not CosLwLog |

## Files changed

Follow-up (section 4), new:
- `host/wf/generators/sca_corba/templates/CosEventChannelAdmin.idl.tmpl`, `WFDomain.idl.tmpl`,
  `domain.hpp.tmpl`, `domain.cpp.tmpl`, `client_domain.inc.tmpl`
- `tests/sca_corba/test_sca_corba_domain.py`
- `tests/sca_corba/jacorb_client/src/main/java/wfinterop/OdmConsumer.java`

Follow-up, edited:
- `host/wf/generators/sca/framework/events.py` (WP-B file: `#pragma prefix "omg.org"`, one line)
- `host/wf/generators/sca_corba/__init__.py` (IDL list, `WF_CORBA_HAS_DOMAIN`, `_find_domain`,
  `_domain_cmake` / `_domain_main` / `_domain_client`, artifacts; `_adapter_library` now takes every
  `target_sources` / `target_include_directories` of `wf_sca_adapters`, needed by the platform
  sources another package added)
- `host/wf/generators/sca_corba/readme.py` (domain server section, limits, files)
- `host/wf/generators/sca_corba/templates/framework.hpp.tmpl`, `framework.cpp.tmpl` (facade mutex,
  generic FileManager servant, `useFileManager`, `fileSystem`, channel administration)
- `host/wf/generators/sca_corba/templates/client_framework.inc.tmpl` (channel steps, exception names),
  `client.cpp.tmpl` (hooks: includes, `--scenario domain`, system exception text)
- `tests/sca_corba/test_sca_corba_generate.py`, `test_sca_corba_orb.py`, `test_sca_corba_framework.py`,
  `test_jacorb_interop.py`, `jacorb_client/.../JacorbInteropClient.java`

Original WP-G:

New:
- `host/wf/generators/sca_corba/templates/framework.hpp.tmpl`, `framework.cpp.tmpl`, `client_framework.inc.tmpl`,
  `WFLog.idl.tmpl`
- `tests/sca_corba/test_sca_corba_framework.py`, `tests/sca_framework/test_fw_install_events.py`
- this file

Edited (small, marked `WP-G`):
- `host/wf/generators/sca/framework/templates/Events.hpp.tmpl`, `Events.cpp.tmpl` (two functions)
- `host/wf/generators/sca/framework/templates/Framework.cpp.tmpl` (three hooks)
- `host/wf/generators/sca/framework/templates/sca_demo_events.inc.tmpl` (function `wpg_installation`)
- `host/wf/generators/sca/framework/templates/sca_demo.cpp.tmpl` (two calls)
- `host/wf/generators/sca_corba/__init__.py` (framework detection, IDL list, CMake libraries, artifacts, feature macro)
- `host/wf/generators/sca_corba/readme.py` (limits, threads note, files)
- `host/wf/generators/sca_corba/templates/CMakeLists.txt.tmpl` (include dir, `@FRAMEWORK@`),
  `server.hpp.tmpl`, `server.cpp.tmpl` (activation, ODM events, stop, naming name of non-component entries),
  `client.cpp.tmpl` (includes and four hooks)
- `tests/sca_corba/jacorb_client/pom.xml` (properties `wf.framework.idl`, `wf.extra.idl`; defaults keep the old behaviour),
  `tests/sca_corba/jacorb_client/src/main/java/wfinterop/JacorbInteropClient.java` (step `FileManager.list /domain/*.sad.xml`,
  through reflection so it compiles without the framework stubs), `tests/sca_corba/test_jacorb_interop.py`
- `tests/sca_corba/test_sca_corba_generate.py` (optional files, README needles),
  `tests/sca_corba/test_sca_corba_orb.py` (framework steps in the full scenario, IOR file names)

## 3. JacORB

The JacORB client (Java, second ORB) now also calls `CF::FileManager::list("/domain/*.sad.xml")` on
the omniORB server of examples/sca_showcase: step `FileManager.list /domain/*.sad.xml ok
ScaShowcase.sad.xml (<n> octets)`. The test passes `-Dwf.framework.idl` / `-Dwf.extra.idl` so
JacORB compiles `CF_framework.idl` instead of the placeholder.

## Tests

Follow-up (section 4), run on 2026-12-16 after the last change:

- `pytest tests/sca_corba -q` (21:40-21:48 UTC): **61 passed**. New or extended:
  - `test_sca_corba_domain.py` (17): generation (domain files only with the application manager,
    for all four reference deployments; WFDomain / CosEventChannelAdmin IDL; client property
    table); strict build and run of `refwaveform_corba_domain` + `sca_corba_client --scenario
    domain` (every step ok, 2000 PDUs, initConfiguration read back, WF_RESULT ok,
    heap_violations 0, file system directory empty afterwards, reference file removed); SIGTERM
    with a live application (stop, release, uninstall, shutdown by the server, heap 0); the
    domain scenario against the application server (refused); `--expect` not reached (one failed
    step, the rest still runs, the server ends ok); three bad `--set` values (client refuses, the
    server stays up and ends ok on SIGTERM); unknown option, unusable `--fs-root`, `--naming`
    without a naming service (exit 1, failed step, no reference file); omniNames naming context;
    `host_split` with the RTOS-simulator process `wf_rpu_main --control` (two DeviceManagers,
    `attachRemoteProcesses: ok`, 2000 PDUs, both processes WF_RESULT ok, heap_violations 0).
  - `test_sca_corba_framework.py` (7): CosEventChannelAdmin compiled by omniidl with
    `IDL:omg.org/CosEventChannelAdmin/...` ids, the channel servants, `destroy` refused, the
    callback still allocation-free, no domain server without the facade.
  - `test_sca_corba_orb.py`: the full scenario also checks the 10 CosEventChannelAdmin steps
    (push through the channel, AlreadyConnected, nil consumer, push before connect / of a string /
    after disconnect, destroy); the IOR names include `IDM_Channel`, `ODM_Channel`.
  - `test_jacorb_interop.py`: the Java ODM consumer steps (connect, AlreadyConnected, the ADDED
    event, disconnect; server: 1 pushed, 0 failed).
  - `test_sca_corba_generate.py`: optional files, README needles of the new limits.
- `pytest tests/sca_framework/test_fw_events.py tests/sca_framework/test_fw_install_events.py
  tests/sca/test_sca_code.py tests/sca/test_sca_time_type.py tests/sca/test_sca_identifier_threads.py
  tests/sca/test_sca_descriptors.py -q`: 224 passed, 2 failed:
  `test_sca_descriptors.py::test_prf_declares_the_built_in_tests_of_each_software_component[sca_showcase-*]`
  (PRF built-in tests; descriptor work of another package in progress, no WP-G file involved; an
  earlier run of the same file failed on `platformcomponentfactorydeployment` instead, also not WP-G).
- By hand: the same domain scenario against `host_split` before the test existed; compile of all
  new C++ without warnings (`-Wall -Wextra`).

Original WP-G:

- `pytest tests/sca_corba -q` (20:36 UTC): **40 passed** (generation, omniidl of every IDL file,
  the reference-IDL checks, the strict build of `refwaveform_corba_server` + `sca_corba_client`
  with the full scenario incl. every framework step and `RESULT ok`, heap_violations 0, SIGTERM,
  naming service, showcase, and the JacORB interop run with the FileManager step).
- `pytest tests/sca_corba/test_sca_corba_framework.py -q`: 4 passed (generated files, the callback
  body has no allocation or CORBA call, no framework without the facade, framework IDL == official
  Appendix C IDL for File, FileSystem, FileManager, EventChannelRegistry, FileException, StandardEvent).
- `pytest tests/sca_framework/test_fw_install_events.py tests/sca_framework/test_fw_events.py -q`: 9 passed
  (strict build of the showcase `sca_demo`, install/uninstall steps, `--fail-initialize modem` run).
- `pytest tests/sca_framework/test_fw_install_events.py test_fw_events.py test_fw_demo.py test_fw_factories.py -q`:
  78 passed, 1 failed: `test_fw_factories.py::test_demo_shows_the_factory_steps_in_order`, whose regex
  `createComponent\(\w+\) again` no longer matches `createComponent(ctl:ScaShowcase_1) again`: the
  component identifier changed to `<instance>:<application>` by another package's change (S-12), not by WP-G.
- `pytest tests/sca_framework/test_fw_generation.py -k compiles_without_warnings -q`: 12 passed
  (Events.cpp with the new functions, g++ and clang++ `-Werror`).
- `pytest tests/sca/test_sca_identifier_threads.py -q`: 7 passed (it reads the CORBA templates).
- By hand: `refwaveform_corba_server` + `sca_corba_client` (ref_waveform host_linux, strict): 42 steps,
  `RESULT ok`, server `event channels: 3 event(s) pushed to remote consumers, 0 failed, 0 dropped`,
  `heap_violations: 0`.

## What remains

- Row 85: `CF::ComponentRegistry` (`registerComponent` from another process over CORBA), installing
  another SAD than the compiled one, a second `create` per run, `LoadableInterface` /
  `ExecutableInterface` devices over CORBA. The domain server and the application server are two
  alternatives; the application server is not registered with a domain.
- Mounting a file system of another server (only this server's own file systems can be mounted:
  the static facade calls file systems in-process).
- Event service: no pull model, no typed channels, channels cannot be created or destroyed.
- The log over CORBA is a WaveForge interface; a CosLwLog-compatible LogConsumer/LogProducer/
  LogAdministrator needs the OMG IDL (not in the repository).
- The domain server was run with `host_linux`; `host_split` / `host_full` generate and compile the
  same code (with `attachRemoteProcesses`) but have no automated run.
- Found while testing, not WP-G code: stopping the reference waveform while its traffic is still
  running fails with a runtime `timeout` in both servers (`application.stop` /
  `ApplicationManager.stop`: "ControllableInterface::stop failed (runtime status timeout)", then
  `releaseObject` times out too). Reproduce: `refwaveform_corba_server --ior-file s.ior` and
  `sca_corba_client --ior-file s.ior --run-ms 300`. It comes from the generated components' stop
  gate (`STOP_DRAIN_TIMEOUT_US`, a call stays in progress). The WP-G tests stop after the traffic.

## User-guide text (for docs/user-guide.md)

Core framework over CORBA (SCA 4.1-aligned, optional). With the SCA framework facade, the CORBA
backend also builds `<model>_corba_domain`: the process under the facade, served through the core
framework interfaces. Its reference file (or naming context `<model>.domain`) holds
`domainManager`, one `deviceManager:<label>` per DeviceManager, `fileManager`,
`eventChannelRegistry`, `logConsumer`, `IDM_Channel` and `ODM_Channel`. From the DomainManager a
client reads `managers`, `applicationFactories` and `applications`, calls
`ApplicationFactory.create` (initConfiguration `<instance>.<property>` with the property's type)
and drives the returned ApplicationManager (`start`, `stop`, `configure`, `query`,
`releaseObject`); `installApplication` / `uninstallApplication` work on the one compiled-in
assembly. Each DeviceManager's directory (`--fs-root`, default `sca_fs/<label>`) is mounted at
`/<label>` and is also its `fileSys`. `IDM_Channel` / `ODM_Channel` are
`CosEventChannelAdmin::EventChannel`s (push model). Calls are serialised; the domain server ends
when the last DeviceManager is shut down. `sca_corba_client --scenario domain` shows every step.

Earlier text (framework facilities in the application server):


Framework facilities over CORBA (SCA 4.1-aligned, optional). When the SCA framework facade is
generated, the CORBA server `<model>_corba_server` also publishes two objects next to
`application` in its reference file (and naming context): `fileManager`, a `CF::FileManager`
whose `/domain` mount holds the descriptors of the deployment (read-only; `list`, `exists`, `open`,
`read`, `query`, `getMounts`), and `eventChannelRegistry`, a `CF::EventChannelRegistry` over the
runtime channels `IDM_Channel` and `ODM_Channel`. Register a `CosEventComm::PushConsumer` with
`registerWithEventChannel(consumer, "<id>", "IDM_Channel")` to receive StateChangeEventType
(for example a device's adminState change) and ComponentChangeEventType (the application after
`initialize`) as an `any`. A third object, `logConsumer` (`WFLog::LogConsumer`, WaveForge-specific),
retrieves the records of the runtime's log by id, level or producer id. The waveform threads stay heap-free: the runtime's callback only copies
the event into a fixed ring and a dispatcher thread of the CORBA layer pushes it. `sca_corba_client`
shows each of these as a step. In the static facade, `installApplication` and
`uninstallApplication` now write an ADMINISTRATIVE_EVENT log record and send a
ComponentChangeEventType on `ODM_Channel`; a refused install writes a FAILURE_ALARM record.
