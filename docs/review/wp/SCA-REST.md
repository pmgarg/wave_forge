# SCA-REST: remaining non-hardware SCA 4.1 gaps

Status: all seven items are implemented, host-only. This is SCA 4.1-aligned design work and has not
been assessed. The requirement ids come from the official SCA 4.1 text (third_party/sca41-official,
which is git-ignored). No text from it is copied here. Object references are in-process
`wfref:<Kind>:<name>` strings (`wf_sca::ObjectReferences`), not CORBA IORs.

## Rows and ids

| Item | Gap row | Ids | State |
|---|---|---|---|
| 1 SAD/DCD event-channel connections | 56 | SCA88, SCA89 | FULL |
| 2 COMPOSITE_DEVICE_IOR / DEVICE_ID exec params | 26 | SCA442, SCA458, SCA299, SCA238 (board release by shutdown: SCA152) | FULL |
| 3 board aggregate + executable devices registered | 26 | SCA442 | FULL (shown in `DeviceManager::registeredDevices()`) |
| 4 DCD deployondevice, filesystemnames | 74 | - | FULL for Linux DCDs; RTOS DCDs have no filesystemnames (no OS file system) |
| 5 softpkgref dependency | 65 | - | PARTIAL / not applicable: the code is linked statically and there is no shared library, so there is no softpkgref. Each SPD has a comment that says so |
| 6 several channels per deployment | 77, 78, 82 | SCA92, SCA93, SCA94, SCA95, SCA96 | FULL |
| 7 platform component factory | 28 | SCA416, SCA449, SCA438, SCA439, SCA527, SCA567 | FULL for devices and services; not done: factoryparam properties (none are defined, so the factory refuses them), and child devices created through the factory |

## 1. Event-channel connections (row 56)

- **Model.** A connection can carry `event_channel`, only together with `class: "event"`. Otherwise the error is E-PORT-05.
- **Descriptors** (`sca/event_connections.py`). The connection becomes two `connectinterface` halves with `domainfinder type="eventchannel"`:
  - `<id>.supplier` goes in the descriptor that places the producer;
  - `<id>.consumer` goes in the descriptor that places the consumer.
- **Facade** (`EventConnections.hpp/.cpp`):
  - `create()` connects the halves after the port connections. If a channel does not exist yet, it is created (SCA89). A producer becomes a PushSupplier and a consumer a PushConsumer (SCA88).
  - If this fails, `create()` refuses with CREATE_APPLICATION_ERROR and rolls back.
  - Teardown disconnects the halves first.
  - Halves that belong to another process (host_split) have `local=false`.

## 2-4. Platform deployment by the DeviceManager (rows 26, 74)

- **ExecParams** (`cpp_execparams_text.py`, generating `ExecParams.hpp/.cpp`). It provides `ObjectReferences`, `ExecParams` and `DeviceRegistrar`.
  - `applyExecParams` applies the parameters in this order: DEVICE_ID → initialize → COMPOSITE_DEVICE_IOR (join the board aggregate) → COMPONENT_REGISTRY_IOR (register).
  - Malformed, unknown, duplicate or unresolvable parameters are refused.
  - All storage is static and fixed in size.
- **PlatformDeployment** (`framework/platform_deploy.py`):
  - `deployPlatformDevices(manager)` deploys the board aggregate and the executable devices with these exec params. `registeredDevices()` then lists them.
  - The board is released by its DeviceManager's `shutdown()` (SCA152).
  - `registerDevice` refuses a device whose DCD `deployondevice` names a device that is not registered.
- **Descriptors:**
  - Every non-FPGA componentplacement in a DCD gets `deployondevice`, set to the executable device of the same DCD, in DTD order.
  - Linux DCDs get `filesystemnames` with mountname `/<board>_<domain>`.
- **BoardDevice:** `addDevice` now refuses with INVALID_OBJECT_REFERENCE after the board has been released.

## 5. softpkgref (row 65)

There is nothing to reference because all code is static. The reason is written as a comment in each SPD, after the dependencies. A test checks that the comment is there and that no `softpkgref` is emitted.

## 6. Channels (SCA92-96)

- **Model.** `deployment.sca_channels` is a list of 1..8 entries of `{name, description, devices}`. The checks are:
  - E-CHAN-01: duplicate channel name;
  - E-CHAN-02: a member is not a device/service instance;
  - E-CHAN-03: no channel holds every device that the application uses.
- **Without the field** nothing changes: there is one channel, `ch_<deployment>`.
- **Descriptors.** The PDD has one channel element per channel, and the ADD has one `channelref` per channel, in ADD order.
- **Facade:**
  - `k_channel_hosts` marks the channels that can host the application;
  - `ApplicationFactory::addChannel()` returns the first channel that can host it;
  - `create()` without DEPLOYMENT_CHANNEL uses that channel (ADD precedence, SCA95/SCA96);
  - a DEPLOYMENT_CHANNEL that names only channels that cannot host the application is refused.

## 7. Platform component factory (row 28)

- **Descriptors.** Each DCD whose devices/services are deployed by the facade process gets:
  - `platformcomponentfactorydeployment="true"`;
  - a componentfile for `framework/PlatformComponentFactory.spd.xml`;
  - a placement `<domain>_platform_component_factory`;
  - on every device/service instantiation, a `componentfactoryref` that points to that placement.
- **Facade** (`PlatformComponentFactory.hpp/.cpp`, namespace `wf_sca::framework::pcf`):
  - The DeviceManager executes the factory with COMPONENT_IDENTIFIER and COMPONENT_REGISTRY_IOR (SCA449). The factory registers itself.
  - `createComponent` builds devices and services only (SCA416).
  - It requires the DEVICE_ID qualifier (SCA438) and, for services, SERVICE_NAME `<usagename>\<type>` (SCA439).
  - It refuses a second create, an unknown id, an undefined qualifier, and composite references.
  - Released factories and the components they created are cleaned up on unregister and shutdown (SCA527, SCA567).

## Files changed

**New**
- `host/wf/generators/sca/event_connections.py`
- `host/wf/generators/sca/cpp_execparams_text.py`
- `host/wf/generators/sca/framework/{event_conns,platform_deploy,channels,platform_factory}.py`
- Tests:
  - `tests/sca_framework/test_fw_{event_connections,platform_deployment,channels,platform_factory}.py`
  - `tests/sca_framework/{event_conn_check,exec_params_check}.cpp`

**Hooks** (each marked `SCA-REST hook`)
- `schemas/model.schema.json`
- `host/wf/resolve.py`
- `sca/descriptors.py`
- `sca/platform_devices.py`
- `sca/cpp_platform_text.py`
- Under `sca/framework/`: `model.py`, `descriptors.py`, `code.py`, `__init__.py`, `readme.py`
- Templates:
  - `ComponentFactory.{hpp,cpp}.tmpl`
  - `Framework.{hpp,cpp}.tmpl`
  - `sca_demo.cpp.tmpl`
  - `sca_demo_factories.inc.tmpl`
  - `sca_main.cpp.tmpl`
- `docs/user-guide.md`

**Tests adjusted**
- `fw_support.py`: new artifacts.
- `test_fw_demo.py`: event, exec-params and factory steps.
- `test_fw_descriptors.py`: the factory placement is not on a channel.
- `test_fw_platform_devices.py`: applyExecParams.
- `tests/sca/test_sca_descriptors.py`: `platformcomponentfactorydeployment` must be true iff the DCD has the factory componentfile.

## Test commands and results

| Command | Result |
|---|---|
| `pytest tests/sca tests/sca_framework -q` | 904 passed, 4 failed |
| Re-run of 3 of the 4 failures: 2 `test_fw_demo` cases (since fixed), 1 `test_sca_reports` case (an edit made during the run) | green |
| Still failing: `tests/sca/test_sca_integration.py::test_adapters_walk_the_real_showcase_components_on_linux` | fails at `sca_adapter_walk.cpp:312` (PortAccessor ERROR_UNKNOWN_CONNECTION); FIX-SCA's area, not touched here |
| `pytest tests/core tests/compiler tests/docs -q` | 523 passed |
| `pytest tests/sca_corba -q` | 61 passed |
| Targeted test modules (`test_fw_platform_deployment`, `test_fw_channels`, `test_fw_platform_factory`, `test_fw_event_connections`) | all passed; their build tests cover a variant with two channels and a pmr variant with a service |
| sca_demo, showcase host_linux | status ok, 0 failed, heap_violations 0 |
| sca_demo, ref host_linux | status ok, 0 failed, heap_violations 0 |
| sca_main | all steps ok, heap_violations 0 |
| `wf test --strict` on `examples/sca_showcase` host_linux | PASS |

## What remains

- **Object references** are in-process strings, not IORs. A real ORB would need WP-G's servants.
- **Platform component factory:**
  - factoryparam properties are not modelled (the factory refuses them);
  - the factory does not create child devices of a board.
- **softpkgref** is not applicable as long as everything is statically linked.
- **sca_split_demo** does not call `deployPlatformDevices`. The other process's halves of an event connection are only listed.
- **Adapter-walk test.** The failing PortAccessor test above is left to FIX-SCA.
- **`docs/review/06-sca41-gap-analysis.md`** was not edited. The coordinator should update rows 26, 28, 56, 65, 74, 77, 78 and 82 from the table above.

## User-guide text (in docs/user-guide.md, SCA-REST hook)

- **Event channels.** Give an event connection `"event_channel": "<name>"`. The SAD/DCD then hold two halves joined through a `domainfinder type="eventchannel"`, and `create()` connects them, creating the channel if it does not exist.
- **Channels.** `deployment.sca_channels` lists named PDD channels and the devices on each. `create()` without DEPLOYMENT_CHANNEL uses the first channel in ADD order that holds every device the application uses. The errors E-CHAN-01..03 report a duplicate name, a member that is not a device/service, and a list where no channel can host the application.
- **Platform deployment.** `DeviceManager::deployPlatformDevices()` starts the board aggregate and the executable devices with DEVICE_ID, COMPOSITE_DEVICE_IOR and COMPONENT_REGISTRY_IOR. They then appear in `registeredDevices()`, and the board is released by `shutdown()`.
- **DCDs.** Each DCD names its executable device in `deployondevice`. Linux DCDs also carry `filesystemnames`.
- **Platform component factory.** A DCD with `platformcomponentfactorydeployment="true"` has its devices and services built by the platform component factory. The factory needs DEVICE_ID (and SERVICE_NAME for services) and refuses application components.
