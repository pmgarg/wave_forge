# WP-B: Events and logging

Spec: `docs/review/06-sca41-gap-analysis.md`, section 4, WP-B; facility rows 17, 18, 40, 52-59.
Also quick wins #2 (SIGQUIT handler) and #5 (a level filter on `wf_log`).
Status: implemented and tested (see "Tests"). SCA 4.1-aligned; nothing here is assessed.

## Hook for other packages (stable)

State events (C, any thread, no allocation; declared at the end of `runtime/include/wf/wf.h`):

```c
wf_status wf_event_publish_state(const char *producer_id, const char *source_id,   /* source NULL = producer */
                                 wf_state_category category,   /* WF_SC_ADMINISTRATIVE_STATE_EVENT, ..._OPERATIONAL_..., ..._USAGE_... */
                                 wf_state_change from, wf_state_change to);  /* WF_SC_LOCKED .. WF_SC_BUSY */
wf_status wf_event_publish_component_change(const char *producer_id, wf_component_change change, /* WF_CC_ADDED/REMOVED */
                                            const char *component_id, const char *component_profile,
                                            uint32_t component_type /* CF::ComponentEnumType */, const void *object);
wf_status wf_logsvc_write(const char *producer_id, const char *producer_name, uint16_t level, const char *text);
wf_status wf_logl(uint16_t level, const char *producer_id, const char *fmt, ...);
```

`wf_app_set_admin_state`, `wf_app_set_operational_state`, `wf_app_allocate_capacity` and
`wf_app_deallocate_capacity` already publish a StateChangeEventType on IDM_Channel whenever the
state really changes, so code that goes through these functions needs no extra call (WP-C: a
device adapter that changes state through them gets the events for free).
Helpers: `wf_state_change_of_admin/operational/usage()` map the runtime enums. C++: `wf_sca/Events.hpp`
(`wf_sca::events::EventProducer`, `connectConsumer`, the `StandardEvent` and `CosEventComm` types).

## What was implemented

Runtime (C11, static storage, no heap; new files `runtime/src/wf_event.c`, `runtime/src/wf_logsvc.c`):

- Event channels: a fixed table of 8 named channels; `IDM_Channel` and `ODM_Channel` always exist
  (SCA3). Per channel up to 16 push consumers (callback + context) and 16 push suppliers, and a
  history ring of the last 16 events. `wf_event_push` delivers synchronously in the producer's
  thread, outside the internal lock. Consumer registration follows the EventChannelRegistry
  rules: unknown channel, nil consumer, already connected, not connected (SCA136-SCA142).
- StandardEvent types in C (`wf_std_event`, `wf_state_category`, `wf_state_change`,
  `wf_component_change`) in the order of SCA 4.1 Appendix C.
- State-change events: `wf_app.c` wraps its four state-changing functions (marked `WP-B hook`)
  and publishes one StateChangeEventType per real change (admin, operational, usage).
- Lightweight log service: a static ring of 128 records with the LogProducer (write),
  LogConsumer (retrieve by id / level / producer id), LogStatus and LogAdministrator operations
  (max size, WRAP / HALT, administrative state, clear). Levels are the OMG LogLevel values 1..25.
- PRODUCER_LOG_LEVEL: per producer id a set of enabled levels; a record of a disabled level is
  not stored (`WF_DROPPED`). Default: levels 1..9. A log that refuses never fails the producer (SCA423).
- `wf_logl(level, producer, fmt, ...)`: `wf_log` with a level; it goes through the producer's
  PRODUCER_LOG_LEVEL into the log service and is printed when at or below `wf_log_set_level()`.
- SIGQUIT (POSIX and the FreeRTOS POSIX simulator) is handled like SIGTERM: the first one
  requests an orderly stop, a later one (>= 1 s) ends the process (SCA167, SCA314).

Framework facade (generator `host/wf/generators/sca/framework/`):

- New templates `Events.hpp.tmpl`, `Events.cpp.tmpl`: `StandardEvent` types, `CosEventComm::PushConsumer`
  / `PushSupplier`, `ChannelConsumer`, `EventProducer` (SCA424, SCA425), consumer registration (SCA444),
  the facade's log records, PRODUCER_LOG_LEVEL configure/query.
- `DomainManager::registerWithEventChannel` / `unregisterFromEventChannel` now work over the static
  channels (`registeringObject` is a `CosEventComm::PushConsumer`). New `CF::FrameworkStatus`
  values `ALREADY_CONNECTED`, `NOT_CONNECTED`.
- `ApplicationFactory::create`: ADMINISTRATIVE_EVENT record (SCA99) and ComponentChangeEventType
  ADDED on ODM_Channel (SCA101) on success; FAILURE_ALARM record on every failure (SCA100).
  `Application::releaseObject`: REMOVED event and an ADMINISTRATIVE_EVENT record.
  `DomainManager::registerComponent`: ADMINISTRATIVE_EVENT + ADDED (SCA189, SCA193), FAILURE_ALARM
  on failure (SCA191). `DomainManager::unregisterComponent`: ADMINISTRATIVE_EVENT + REMOVED,
  FAILURE_ALARM on failure (SCA195-SCA197; connections of the component, SCA198, are WP-A/WP-C). Reads of the `managers`, `applications`,
  `applicationFactories` and `fileMgr` attributes write an ADMINISTRATIVE_EVENT record (SCA179-SCA182).
  `DeviceManager::registerComponent`: ADMINISTRATIVE_EVENT.
- `Application::configure` / `query` accept `<instance>.PRODUCER_LOG_LEVEL` (SEQUENCE of ushort, or
  USHORT n = levels 1..n) and route it to the runtime log service.
- Generated component adapters (`host/wf/generators/sca/cpp_runtime_text.py`, `<C>_Resource`,
  `GenericResource`, devices): `configure` / `query` of `PRODUCER_LOG_LEVEL` on a component without
  its own property of that name go to the log service under the component identifier.
- New IDL `framework/idl/CF_StandardEvent.idl` and `framework/idl/CosEventComm.idl`, written for
  WaveForge (names follow SCA 4.1 3.1.2.2 and the OMG push model; no official text). Both compile
  with omniidl. `CF_framework.idl` marks EventChannelRegistry as realised.
- PRF: every component that runs as software has `PRODUCER_LOG_LEVEL` (simplesequence ushort,
  readwrite, kind configure, default 1..9, range 1..25) (SCA420).
- DMD `event_channel` and `log_producer` are `true` when the facade code exists (a Linux process);
  DCD `log_capable` and `log_producer` are `true` under the same condition.
- `sca_demo`: new steps (in `demo/sca_demo_events.inc`, hooks marked `WP-B hook`): registry checks,
  ODM ADDED + ADMINISTRATIVE_EVENT after create, FAILURE_ALARM after a failed create
  (`--fail-initialize modem`), an admin-state change of `radio` delivering one StateChangeEventType,
  PRODUCER_LOG_LEVEL narrowing and widening, REMOVED after release, unregister checks, a log summary.
  The existing "static deployment" step now expects `event channel INVALID_OBJECT_REFERENCE`
  (nil consumer, SCA137) instead of `NOT_SUPPORTED`.

## Requirement ids / gap rows

| Row | Facility | Ids | Result |
|---|---|---|---|
| 17, 59 | Log Producer, PRODUCER_LOG_LEVEL | SCA420, SCA421, SCA423 | FULL (runtime, facade `Application::configure/query`, each component adapter's `configure/query`); the value lives in the runtime log service, not in the component's own property table |
| 18 | Event Producer / Consumer | SCA424, SCA425, SCA444 | PARTIAL: C++ roles and C API exist; generated component code does not produce events by itself (only through the wf_app state functions) |
| 40 | EventChannelRegistry | SCA136-SCA142 | FULL (static, in-process) |
| 52 | StandardEvent types | 3.1.2.2.2-3.1.2.2.3 | FULL (C, C++, IDL) |
| 53 | Event service push model | SCA454 | PARTIAL: in-process push model; no CORBA event service (stretch not done) |
| 54 | IDM_Channel, ODM_Channel | SCA3 | FULL (static, in-process) |
| 55 | Domain events | SCA101, SCA193, SCA196 | FULL for create, release, registerComponent, unregisterComponent; installApplication emits none (WP-A has an observer hook) |
| 56 | Event connections in the SAD | SCA88, SCA89 | not done (P3) |
| 57 | Log service | SCA453 | PARTIAL: operations shaped after the OMG Lightweight Log Service, no CORBA interface; one log per process |
| 58 | Required log records | SCA99, SCA100, SCA178-SCA182, SCA189, SCA191, SCA195, SCA197 | SCA99, SCA100, SCA179-SCA182, SCA189, SCA191, SCA195, SCA197 FULL; SCA178 PARTIAL (the DMD says log_producer/event_channel, there is no `services` element because the log is a runtime facility, not a service component) |
| quick win 2 | SIGQUIT handler | SCA167, SCA314 | FULL on POSIX and the FreeRTOS POSIX simulator; a real RTOS target has no signals |
| quick win 5 | level filter on wf_log | - | done (`wf_logl`, `wf_log_set_level`) |

## Files changed

New: `runtime/src/wf_event.c`, `runtime/src/wf_logsvc.c`, `runtime/tests/test_events.c`,
`host/wf/generators/sca/framework/events.py`,
`host/wf/generators/sca/framework/templates/Events.hpp.tmpl`, `Events.cpp.tmpl`, `sca_demo_events.inc.tmpl`,
`tests/sca_framework/test_fw_events.py`, this file.

Edited (small, marked WP-B): `runtime/include/wf/wf.h` (end of file; SIGQUIT sentence),
`runtime/CMakeLists.txt` (two sources), `runtime/src/wf_app.c` (state-event wrappers),
`runtime/platform/posix/wf_osal_posix.c`, `runtime/platform/freertos/wf_osal_freertos.c` (SIGQUIT),
`runtime/tests/CMakeLists.txt`, `runtime/tests/test_signal.c` (SIGQUIT checks),
`host/wf/generators/sca/framework/__init__.py`, `code.py` (Events.cpp source), `idl.py`
(EventChannelRegistry block), `readme.py` (descriptions), `descriptors.py` (DMD attributes),
`host/wf/generators/sca/descriptors.py` (PRF PRODUCER_LOG_LEVEL, DCD log flags),
`host/wf/generators/sca/cpp_runtime_text.py` (adapter PRODUCER_LOG_LEVEL hook; a TODO comment resolved),
templates `CFFramework.hpp.tmpl` (two statuses, header comment line), `Framework.cpp.tmpl` (hooks), `sca_demo.cpp.tmpl` (hooks),
`tests/sca_framework/fw_support.py` (file lists), `tests/sca_framework/test_fw_descriptors.py`
(DMD attributes), `tests/sca_framework/test_fw_demo.py` (one step regex), `tests/sca/test_sca_descriptors.py`
(PRF property list), `tests/sca/cpp/sca_generic_adapters.cpp` + `tests/sca/test_sca_integration.py`
(adapter PRODUCER_LOG_LEVEL checks).

## Tests

- `cmake -S runtime -B <b> && cmake --build <b> -j2 --target test_events test_signal test_app test_events_freertos`
  then `ctest -R "^(test_events|test_events_freertos|test_signal|test_app)$"`: all passed
  (test_events: 962 checks, 0 failures, including two contexts x 400 rounds of concurrent producers;
  test_signal includes the two SIGQUIT cases). Same targets with `-fsanitize=thread` (test_events,
  test_app) and `-fsanitize=address,undefined` (test_events, test_signal): passed.
- `pytest tests/sca_framework/test_fw_events.py tests/sca/test_sca_code.py -q`: 86 passed (test_fw_events
  includes a strict build of sca_showcase, the demo run and the `--fail-initialize modem` run).
- `pytest tests/sca/test_sca_integration.py -q`: 4 passed (adapter walk, generic adapters incl.
  PRODUCER_LOG_LEVEL, no allocator in the adapter library).
- `pytest tests/sca_framework/test_fw_events.py tests/sca_framework/test_fw_descriptors.py
  tests/sca/test_sca_descriptors.py tests/sca/test_sca_integration.py -q` (20:11 UTC): 223 passed.
- `pytest tests/sca_framework/test_fw_demo.py tests/sca_framework/test_fw_generation.py -q`: 117 passed,
  6 failed, all `test_expected_files` on an extra `framework/main/apu_main_sca_main.cpp` (another package).
- ref_waveform host_linux: `sca_demo` 84 steps, 0 failed, 0 heap violations; `--fail-initialize mac`
  gives the FAILURE_ALARM step OK.
- `pytest tests/sca -q -k "not build and not corba"`: 294 passed, 1 failure in
  `test_sca_reports.py::test_wf_generate_writes_the_sca_tree` that passed on re-run (concurrent edits).
- `pytest tests/sca_framework/test_fw_descriptors.py -k "dmd_attributes or dtd or valid"`: 13 passed.
  Other failures in `test_fw_descriptors.py` / `test_fw_generation.py` (PDD, local files, WP-D files,
  ctest registration) come from WP-C/WP-D work in progress, not from WP-B.
- `wf generate examples/sca_showcase/model.json --deployment host_linux --backends native,sca`,
  `wf build --strict`, `wf test --strict -j2`: component tests 3 passed, system acceptance passed,
  heap violations 0; `sca_demo`: 85 steps, 0 failed, heap after the freeze point 0 violations;
  `sca_demo --fail-initialize modem`: FAILURE_ALARM step OK, rollback verified, 0 heap violations.

## What remains

- CORBA servants for the channels and the log (stretch): not done.
- SAD event connections (`domainfinder type="eventchannel"`, row 56, P3).
- Records and events on installApplication / uninstallApplication (WP-A owns those operations).
- One log and one set of channels per process; across processes (R5, other Linux processes) they
  are not joined (needs the multi-node control plane, WP-F).

## User-guide text (for docs/user-guide.md)

Events and logging (SCA 4.1-aligned). Every process has two static event channels, `IDM_Channel`
and `ODM_Channel`, and a lightweight log service: a ring of 128 records in static storage. A
change of a component's administrative, operational or usage state made through `wf_app_*` is
published as a StateChangeEventType on `IDM_Channel`; the framework facade puts a
ComponentChangeEventType on `ODM_Channel` when an application is created or released, writes an
ADMINISTRATIVE_EVENT log record when `create()` succeeds and a FAILURE_ALARM record when it fails.
C++ consumers implement `CosEventComm::PushConsumer` (`wf_sca/Events.hpp`) and register with
`DomainManager::registerWithEventChannel(consumer, id, "IDM_Channel")`. C code uses
`wf_event_connect_consumer` and `wf_event_publish_state`. Log from C with
`wf_logl(WF_LOG_ADMINISTRATIVE_EVENT, "my_component", "...")`; records whose level is not enabled
by the producer's `PRODUCER_LOG_LEVEL` (default levels 1..9, set with
`ApplicationManager.configure("<instance>.PRODUCER_LOG_LEVEL")` or `wf_logsvc_set_producer_levels`)
are dropped. Delivery is synchronous and allocation-free. SIGQUIT stops a process in order, like SIGTERM.
