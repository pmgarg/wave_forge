# WP-C: Device interfaces and the PL device (status)

Spec: `docs/review/06-sca41-gap-analysis.md`, section 4, WP-C; facility rows 22, 25, 26, 29, 79;
quick wins #1 (AEP data) and #7 (common properties in the executable-device PRF).
Status: implemented and tested (20:10 UTC). SCA 4.1-aligned; nothing here is assessed.

## What was implemented

- IDL and lightweight C++ mapping (`CF_device.idl`, `CF/CFDevice.hpp`): `CF::AggregateDevice`
  (`devices`, `addDevice`, `removeDevice`), `CF::AggregateDeviceAttributes` (`compositeDevice`),
  `CF::ObjectSequence`; `DeviceComponent` now inherits `AggregateDeviceAttributes` (SCA292-SCA297).
- Platform devices (new `gen/sca/include/wf_sca/PlatformDevice.hpp`, `src/PlatformDevice.cpp`,
  static storage, no heap, no exceptions, no RTTI):
  - `wf_sca::AggregateDevice`: fixed table of 16 children; duplicate id ignored, null object
    INVALID_OBJECT_REFERENCE, full table INSUFFICIENT_CAPACITY (SCA313).
  - `wf_sca::PlatformDevice` (DeviceComponent interfaces), `wf_sca::BoardDevice` (the board-level
    aggregate, realises `CF::AggregateDevice`), `wf_sca::ExecutableDevice` (one per CPU domain).
  - `joinComposite()` stands for COMPOSITE_DEVICE_IOR / DEVICE_ID: the child adds itself to its
    parent (SCA458, SCA299). `releaseObject`: LOCKED (SCA237), children released first (SCA238),
    removed from the parent (SCA239), unregistered through a registry callback (SCA241).
  - State events through the WP-B hook: every real admin/operational change of a platform device
    goes to a process-wide observer; the demo forwards it to `wf_event_publish_state()` (IDM_Channel).
  - ExecutableDevice: D-1 Attachment 1 properties `os_name`, `processor_name`,
    `supported_load_types` (query; matching `allocateCapacity` by string equality). `load` ->
    LOAD_FAIL / CF_ENOTSUP, `execute` -> EXECUTE_FAIL / CF_ENOTSUP (static image, by design).
- Per deployment: `gen/sca/platform/<board>_platform.hpp/.cpp` (board aggregate + one executable
  device per CPU domain, joined at `initialize()`).
- FPGA device adapter `<C>_Device` (`gen/sca/platform/<C>_fpga_device.hpp/.cpp`) over `<C>_regs.h`
  and a `wf_reg_io`: `configure()` writes the read-write registers (exact CF type; OK / PARTIAL /
  INVALID_CONFIGURATION), `query()` reads them back, `start/stop` drive CONTROL.ENABLE, `runTest(0)`
  checks the ID register, `releaseObject` disables the core then releases (closes S-03 in simulation).
- Device adapters of the runtime (`wf_sca::Device`, `<C>_Device`, `GenericDevice`): `releaseObject`
  -> `releaseDevice()`: LOCKED (event published by `wf_app_set_admin_state`), removed from the
  parent, resource released, then the registry callback (SCA237, SCA241).
- Descriptors: the root DCD places the board aggregate (`platform/BoardDevice.spd.xml`); each CPU
  domain DCD places its executable device with `compositepartofdevice refid=<board>` and simplerefs
  for os_name / processor_name; FPGA instances get `compositepartofdevice` too. New
  `platform/ExecutableDevice.prf.xml` (quick win #7) referenced by the facade's ExecutableDevice SPD;
  the PDD lists the platform devices. All valid against the official DTDs.
- `sca_demo` steps (`platform/sca_demo_platform.inc`, hooks marked `WP-C hook`): board `devices`,
  ExecutableDevice query and load/execute NOT_SUPPORTED, a device's own `releaseObject` (LOCKED +
  unregistered), the board's `releaseObject` (children released, all LOCKED) and the IDM_Channel
  StateChangeEventTypes of the platform devices.
- Quick win #1: `host/wf/agent/aep_profiles.json` now holds the Appendix B (B.6, Tables 1-27)
  function names with the MAN entries of each column: `sca_aep` (296 functions), `lw_aep` (131) and
  the new `ulw_aep` (40, selectable with `--aep DOMAIN=ulw_aep`). Footnoted restrictions are summarised
  per profile under `conditions` in my own words; no table prose copied. The "indicative" label is
  gone (`aep.LABEL`, rule A-CODE-10 text, `wf agent aep` help, findings tagged `[Appendix B]`).

## Requirements and rows

| Row / item | Ids | Status |
|---|---|---|
| 22 AggregateDevice(Attributes) | SCA266, SCA267, SCA292-SCA297, SCA313 | FULL (in-process C++ mapping; DCD `compositepartofdevice`) |
| 25 DeviceComponent behaviour | SCA237, SCA241 (SCA238-SCA240 too) | FULL for device adapters and platform devices; `fw::DeviceManager::unregisterComponent` itself does not set LOCKED |
| 26 Child DeviceComponent | SCA299, SCA458, SCA238 | PARTIAL: static `joinComposite()` stands for the COMPOSITE_DEVICE_IOR / DEVICE_ID exec params |
| 29 FPGA (PL) device object / S-03 | DeviceComponent over the register map | FULL in host simulation (Verilator); not run on hardware |
| 79 common properties, quick win #7 | D-1 Att. 1 os_name, processor_name, supported_load_types | FULL (PRF, DCD simplerefs; SPD dependencies by WP-D) |
| Quick win #1 | AEP / LwAEP / ULwAEP lists | FULL for the data and the checker |

## OSAL against the profiles (Appendix B NRQ or unlisted calls)

Scanned with `aep.scan_calls` (the OSAL is operating-environment code, so this is information, not
a finding): `runtime/platform/posix/wf_osal_posix.c` outside the AEP: `getenv`, `sysconf`,
`pthread_condattr_setclock`; not in any table: `pthread_setaffinity_np`, `pthread_getaffinity_np`,
`pthread_setname_np`, `CPU_*`. Outside the LwAEP additionally `nanosleep`, `pthread_cond_timedwait`,
`pthread_condattr_init/destroy`, `pthread_join`, `pthread_get/setschedparam`,
`pthread_mutex_destroy`, signal functions. `wf_osal_freertos.c` (host simulation of FreeRTOS):
outside the LwAEP `nanosleep`, `raise`, `sigaction`, `sigfillset`, `signal`. `wf_main_posix.c`: none.

## Files

New: `host/wf/generators/sca/platform_devices.py`, `host/wf/generators/sca/cpp_platform_text.py`,
`tests/fpga/test_fpga_sca_device.py`, `tests/fpga/sca_device/tb_sca_device.cpp`,
`tests/sca_framework/test_fw_platform_devices.py`, this file.
Changed (small, marked `WP-C`): `host/wf/generators/sca/cpp_text.py` (IDL + CFDevice.hpp),
`cpp_runtime_text.py` (Device release), `code.py` (`<C>_Device::releaseObject`, CMake and plan
hooks), `descriptors.py` (DCD and placement hooks), `framework/descriptors.py` (PRF ref, PDD),
`framework/templates/sca_demo.cpp.tmpl` (4 hooks); `host/wf/agent/aep_profiles.json`, `aep.py`,
`checks.py`, `host/wf/commands/agent.py`, `docs/guide/user-guide-illustrated.md` (sample line);
tests `tests/agent/test_agent_aep.py`, `tests/sca/test_sca_descriptors.py`,
`tests/sca_framework/test_fw_descriptors.py`, `tests/sca_framework/test_fw_demo.py` (SEQUENCE: the
device `releaseObject` step replaces `unregisterDevice` for a single-device manager; board release
and its state events added in order).

## Tests (run 20:00-20:10 UTC)

- `pytest tests/fpga/test_fpga_sca_device.py tests/sca/test_sca_code.py tests/sca/test_sca_descriptors.py -q`: 206 passed
  (includes the Verilator run on host_full: 29/29 checks, configure writes / query reads over AXI4-Lite).
- `pytest tests/sca_framework/test_fw_demo.py tests/sca_framework/test_fw_platform_devices.py tests/sca/test_sca_reports.py -q`: 118 passed.
- `pytest tests/agent -q`: 286 passed (`tests/agent/test_agent_aep.py`: 15 passed).
- `pytest tests/sca tests/sca_framework -q` (20:06): 649 passed, 11 failed, 22 errors, all from
  work in progress of other packages at that moment (`processAssembly` / `AdapterControl.hpp` /
  `sca_demo_lifecycle.inc` build errors and the expected-file lists); none in WP-C files. The same
  demo tests passed in the targeted run above.

## What remains

- The board aggregate is not registered in the facade's DeviceManager tables; it lives in the
  per-deployment platform object.
- COMPOSITE_DEVICE_IOR / DEVICE_ID are not exec params (static linking); `joinComposite()` stands for them.
- Executable devices exist in C++ for every CPU domain of the board, in DCDs only for the domains
  that have a DCD.
- The FPGA device on a target needs a `wf_reg_io` over `/dev/mem` or UIO and hardware; only the
  Verilator path is tested. `supported_load_types` is empty and load/execute stay NOT_SUPPORTED.
- The AEP check cannot see whether a LwAEP/ULwAEP component provides an AEP function itself
  (Appendix B allows that); select the AEP for such a domain with `--aep`.

## User-guide text

The SCA backend now models the board as a device aggregate. `gen/sca/platform/<board>_platform.hpp`
holds a board-level `BoardDevice` whose children are one `ExecutableDevice` per CPU domain (with
the properties `os_name`, `processor_name` and `supported_load_types`) and, for every FPGA instance,
a `<C>_Device` adapter over the generated register map (`<C>_regs.h`): `configure()` writes the
registers, `query()` reads them back. The DCDs show the relation with `compositepartofdevice`.
Calling `releaseObject()` on a device locks it, releases its children, removes it from its parent
and unregisters it; the state changes appear on IDM_Channel. Programs cannot be loaded or executed
on a static image, so `load`/`execute` report NOT_SUPPORTED. `wf agent check` rule A-CODE-10 checks
calls against the SCA 4.1 Appendix B function lists: AEP for Linux domains, Lightweight AEP for
RTOS domains, and the Ultra-Lightweight AEP with `--aep DOMAIN=ulw_aep`; `wf agent aep` prints them.
