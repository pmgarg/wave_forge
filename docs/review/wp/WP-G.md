# WP-G: framework facilities over CORBA, and the DomainInstallation follow-up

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
    cannot be called from the static facade: `InvalidFileSystem`).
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
  - ODM_Channel in the server: `initialize` of the application object publishes a
    ComponentChangeEventType ADDED of the application (APPLICATION_MANAGER_COMPONENT, producer = the
    application identifier), a successful release publishes REMOVED (as `create`/`releaseObject` do
    in the facade, SCA101). IDM_Channel: the state changes the device adapters already publish (WP-B).
- **Client** (`client/sca_corba_client_framework.inc`, hooks in `client.cpp.tmpl`, scenario `full`):
  the client activates its own POA and two `PushConsumer` servants, then:
  `resolve framework objects`, `FileManager.getMounts` (/domain), `FileManager.list /domain/*.sad.xml`,
  `FileManager.list /domain/*`, `FileManager.open+read the SAD` (size, read in 4 KiB pieces, close),
  `FileManager.query SIZE`, refused `open /domain/../x` (InvalidFileName) and `remove` (FileException,
  read-only), `registerWithEventChannel` on ODM_Channel and IDM_Channel, refused register again /
  NO_Channel / nil, after `initialize` the `ODM_Channel event` (ComponentChangeEventType ADDED of
  the application), after the device steps the `IDM_Channel event` (adminState LOCKED/UNLOCKED of
  the first device: StateChangeEventType ADMINISTRATIVE_STATE_EVENT -> LOCKED), and before
  `releaseObject` the unregistration (again -> NotConnected). It still ends `RESULT ok`.
- **IDL check**: `tests/sca_corba/test_sca_corba_framework.py` compares, with the existing
  omniidl signature back end, `CF::File`, `CF::FileSystem`, `CF::FileManager`,
  `CF::EventChannelRegistry`, `CF::FileException` and the five StandardEvent types of the
  generated framework IDL with the official Appendix C IDL in `third_party/sca41-official/idl`
  (read in place, nothing copied): no difference (a forward declaration of `CF::FileSystem` in
  `CF_device.idl` is ignored). `CosEventComm.idl` is not in Appendix C; its repository ids have no
  `omg.org` prefix (WP-B file, left as is), so a third-party OMG event service would not match them.

## Requirement ids / gap rows

| Row | Ids | Result |
|---|---|---|
| 37 DomainInstallation | SCA114, SCA115, SCA116, SCA119, SCA121, SCA123, SCA124, SCA125 | FULL for the events and records (the facade still installs only the compiled-in SAD, SCA113 unchanged) |
| 55 Domain events | SCA116, SCA125 (install/uninstall) | FULL now for create, release, register, unregister, install, uninstall |
| 53 Event service push model | SCA454 | PARTIAL -> push model over CORBA for remote consumers (PushConsumer); no CosEventChannelAdmin, no pull model |
| 40 EventChannelRegistry | SCA136-SCA142 | FULL in-process (WP-B) and now also served over CORBA |
| 48, 49, 47 FileSystem / FileManager / File | SCA320-SCA384 (as WP-E) | served over CORBA for the read-only domain profile; host directories are not exported |
| 85 CORBA PSM, control plane | SCA452 | PARTIAL: components + application (before) and now FileManager and EventChannelRegistry; DomainManager, ApplicationFactory, DeviceManager are still not served |
| 57 Log service query over CORBA | SCA453 | not done (time) |

## Files changed

New:
- `host/wf/generators/sca_corba/templates/framework.hpp.tmpl`, `framework.cpp.tmpl`, `client_framework.inc.tmpl`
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
- `tests/sca_corba/test_sca_corba_generate.py` (optional files, README needles),
  `tests/sca_corba/test_sca_corba_orb.py` (framework steps in the full scenario, IOR file names)

## Tests

(see the final section, updated at the end)

## What remains

- The log service query over CORBA (task 2c): not done.
- JacORB client call (task 3): see below.
- DomainManager / ApplicationFactory / DeviceManager over CORBA (row 85).
- Exporting a DeviceManager's POSIX file system over CORBA; mounting remote file systems.
- CosEventChannelAdmin (event channel objects, pull model).

## User-guide text (for docs/user-guide.md)

Framework facilities over CORBA (SCA 4.1-aligned, optional). When the SCA framework facade is
generated, the CORBA server `<model>_corba_server` also publishes two objects next to
`application` in its reference file (and naming context): `fileManager`, a `CF::FileManager`
whose `/domain` mount holds the descriptors of the deployment (read-only; `list`, `exists`, `open`,
`read`, `query`, `getMounts`), and `eventChannelRegistry`, a `CF::EventChannelRegistry` over the
runtime channels `IDM_Channel` and `ODM_Channel`. Register a `CosEventComm::PushConsumer` with
`registerWithEventChannel(consumer, "<id>", "IDM_Channel")` to receive StateChangeEventType
(for example a device's adminState change) and ComponentChangeEventType (the application after
`initialize`) as an `any`. The waveform threads stay heap-free: the runtime's callback only copies
the event into a fixed ring and a dispatcher thread of the CORBA layer pushes it. `sca_corba_client`
shows each of these as a step. In the static facade, `installApplication` and
`uninstallApplication` now write an ADMINISTRATIVE_EVENT log record and send a
ComponentChangeEventType on `ODM_Channel`; a refused install writes a FAILURE_ALARM record.
