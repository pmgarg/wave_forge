# FIX-SCA: review 05 findings S-13, S-12, S-08, S-04 (remainder), S-09 (remainder)

Status: all five findings done (see each section). Everything is SCA 4.1-aligned design
work; nothing was assessed. Requirement ids are from the official SCA 4.1 text
(third_party/sca41-official, git-ignored); no text of it is copied here.

## S-13 component identifier: FIXED

- `wf_sca::Resource` stores its `CF::ComponentIdentifier::identifier` in its own fixed array
  (`WF_SCA_IDENTIFIER_MAX`, default 160 octets, static storage, no heap): `setIdentifier`,
  `assignApplicationIdentifier`, `instanceId()` (the runtime id) and `identifiedBy()` (instance id,
  identifier or `<instance>:<anything>`). Until an identifier is assigned, `identifier()` is the
  instance id.
- `ApplicationFactory::create()` asks the component's `ApplicationComponentFactory` for the Component
  Identifier `<componentinstantiation id>:<create() name>` (SCA77). The factory copies it into its own
  static table (`ids_`), returns it in the `ComponentType` (SCA387, SCA388) and assigns it to the
  component's adapter. `deployedComponents()` and `COMPONENTS_ID` carry it.
- A device keeps its DCD componentinstantiation id (SCA442, SCA449), which is its instance id.
- Lookups accept both forms: `Node::findComponent`, the factory, the process assembly's `find`,
  `wf_sca::ApplicationManager::adapter`; `getComponents` reports the adapter's identifier.
- CORBA: the server (which deploys the application) assigns `<instance>:<application name>` to each
  application component; `WFRemote::ComponentEntry.identifier` stays the instance id; the client checks
  the SCA77 form.

## S-12 thread safety: FIXED (adapters); facade stays single-thread (documented)

- No SCA 4.1 requirement limits a component to one caller; the OE is multi-threaded and clients
  may be distributed (section 2.2.1). Each `wf_sca::Resource` serialises initialize, releaseObject,
  started, start, stop, configure, query, runTest, connectUsesPorts, disconnectPorts,
  getProvidesPorts and lastRuntimeStatus through a gate made of the OSAL short lock and binary event
  (`wf/wf_osal.h`: pthread mutex on POSIX, critical section on FreeRTOS). The short lock is held only
  around the busy flag, never across the runtime call or a user handler (OSAL rule). The B1 start/stop
  sequence counter is atomic.
- CORBA server's global lock kept: it also covers what spans components (application start/stop with
  the execution contexts and the heap freeze, the servant table, the server's state).

## S-04 remainder: FIXED

- `sca_mapping.md`: "Per-component interface (`<Module>::Components::<Component>`)" is Supported and
  says it inherits the six base interfaces one by one; `CF::ResourceComponent` has its own row,
  "Not supported", WaveForge-defined, not an SCA 4.1 type (only deleted draft requirements SCA38 and
  SCA39 name it). README says the same about `CF_base.idl`.
- Concepts: a CPU domain is a node with a device manager, one DCD and an `ExecutableDevice`;
  `hostcollocation` only says that its instances run on one host.

## S-08 static PortAccessor: FIXED (run-time connections in one process); not across processes

- SCA7 / SCA519: `connectUsesPorts` with a connectionId the model does not have and the
  `portReference` from `getProvidesPorts` of another adapter connects the uses port to that provides
  port when it has the same interface and is in the same process. All entries of a request are
  checked first; a failure while connecting undoes the entries made before it (SCA519).
- Runtime (`wf/wf.h`): `wf_app.ports` (generated table of every port of the process),
  `wf_conn_retarget` / `_retargeted` / `_targets` / `_external`, `wf_app_find_port`,
  `wf_app_connect_ports`, `wf_app_disconnect_port`. A uses port's own sending connection is pointed at
  the new port once it holds no queued message (no message is lost or delivered to the wrong port);
  the service and the enqueue read the destination under the queue lock; a DIRECT connection may only
  be pointed at its own peer. Context queues get the depth of every connection that could be pointed
  into them (generated), so the queue bounds still hold. Releasing either component ends the connection.
- Adapters: static table of `WF_SCA_RUNTIME_CONNECTIONS` slots (generated: the uses ports of the
  busiest process that can take one; CMake cache variable), a process-wide port gate taken inside
  the adapter gate. Both ends report the connection (`connected`, `getProvidesPorts` with its id,
  SCA13/SCA14), either end can disconnect it (SCA10-SCA12; zero length ends all of the component).
- `InvalidPort::errorCode` now has the values of SCA 4.1 section 3.1.3.2.1.2.3.6: 1 invalid reference,
  2 invalid connectionId, 3 no such port, 4 maximum connections (WaveForge adds 5 refused by the
  runtime, 6 bad argument; the old names stay as aliases). `lastInvalidReason()` gives the rule.
- CORBA: `getProvidesPorts` returns a `WFRemote::ProvidesPort` object per provides port;
  `connectUsesPorts` maps it back (`_is_equivalent`, no request); any other reference is errorCode 1.
  The whole request goes to the adapter at once.
- The other S-08 bullets: `configure` / `query` / `runTest` before `initialize` or after
  `releaseObject` return `INVALID_STATE` with no entry flagged (CORBA: `BAD_INV_ORDER`,
  `OBJECT_NOT_EXIST`) instead of UNKNOWN_PROPERTIES / TEST_FAILED / the last value. Disconnect at the
  provides end (and zero length) ending model connections into the component is kept: it is what
  SCA10/SCA11 ask; `connectUsesPorts` is a uses-end operation (SCA7). Documented in gen/sca/README.md.
- Remains: connections between processes (the transports are static); no data over CORBA.

## S-09 remainder: FIXED

- Model: component `tests` (id >= 2, label, inputs, results; schema, resolve checks E-TEST-01/02),
  written as PRF `test` elements; user hook `<Component>_test(self, id)` (generated declaration,
  skeleton, missing-hook list, generated checks call it). `runTest` carries `testValues`: inputs
  configured before, every entry queried after (SCA19-SCA25); unknown id: UnknownProperties, test not run.
- Showcase: `Controller` declares test 2 `tune_in_band` (input `tune_khz`), implemented in
  `user/Controller/Controller_linux_c.c` with a user unit test (band edges, outside, undeclared id).
- sca_demo: `sca_demo_tests.inc` runs every declared test with its inputs and refuses an unknown id.

## Files (all edits marked `FIX-SCA S-xx`)

runtime: `include/wf/wf.h`, `src/wf_conn.c`, `src/wf_mq.c`, `src/wf_app.c`, `src/wf_internal.h`,
`tests/test_conn_retarget.c` (new), `tests/CMakeLists.txt`. Generators: `native/view.py`,
`native/templates/assembly.c.j2` (+ S-09 templates), `sca/cpp_text.py`, `sca/cpp_runtime_text.py`,
`sca/code.py`, `sca/reports.py`, `sca/framework/__init__.py`, `framework/readme.py`,
`framework/runtime_ports.py` (new), `framework/model_tests.py` (new), `framework/templates/sca_demo.cpp.tmpl`,
`sca_corba/__init__.py`, `sca_corba/readme.py`, `sca_corba/templates/{WFRemote.idl,servants.hpp,
servants.cpp,client.cpp,domain.cpp}.tmpl`. Example: `examples/sca_showcase/model.json`,
`user/Controller/Controller_linux_c.c`, `user/Controller/test_Controller.c`. Tests: `tests/sca/cpp/
sca_runtime_connections.cpp` (new), `tests/sca/test_sca_runtime_connections.py` (new),
`tests/sca/cpp/sca_identifier_threads.cpp`, `tests/sca/test_sca_identifier_threads.py`,
`tests/sca_framework/test_fw_runtime_connections.py` (new), `tests/sca_framework/fw_support.py`,
`tests/sca_corba/test_sca_corba_orb.py`, `tests/sca_corba/test_sca_corba_generate.py`,
`tests/runtime/test_runtime.py`, `tests/sca/cpp/sca_adapter_walk.cpp` (new id without a reference:
errorCode 1), `tests/sca/test_sca_descriptors.py` (PRF: built-ins plus the declared tests),
`tests/sca/test_sca_model_tests.py` (fixture test 7 added to the showcase's own test 2).

## Tests

- `runtime/tests/test_conn_retarget` (352 checks): POSIX, TSan, FreeRTOS sim, bare-metal sim: 0 failures.
- `pytest tests/sca/test_sca_runtime_connections.py`: generation checks, C++ walk (every errorCode,
  SCA519 both ways, slot exhaustion, both-end disconnect, release) and a switch/cut/send thread test,
  plain and `-fsanitize=thread`.
- `pytest tests/sca_framework/test_fw_runtime_connections.py`: the demo steps (showcase build).
- `pytest tests/sca_corba/test_sca_corba_orb.py`: the CORBA client makes and ends a run-time
  connection with a `ProvidesPort` reference, all refusals with their errorCode; wrong-state calls.
- Results of the full runs: see the end of this file.

## User guide (5-15 lines)

A uses port can be connected at run time to another provides port of the same interface in the
same process: call `getProvidesPorts` on the component that has the provides port and pass the
returned `portReference` to `connectUsesPorts` with a connectionId of your own. A uses port carries
one connection at a time, so disconnect its model connection first. The connection is made once the
messages already queued for the old port are delivered (up to `WF_SCA_DRAIN_TIMEOUT_US`, else
errorCode 5); `disconnectPorts` with that id, at either end, points the port back at its model
destination, still disconnected, so connect the model connection again. `WF_SCA_RUNTIME_CONNECTIONS`
(CMake cache variable, generated) bounds how many such connections exist at once (errorCode 4 when
full). Over CORBA the reference is a `WFRemote::ProvidesPort` object. Declare component tests in the
model (`tests`: id, label, inputs, results) and implement `<Component>_test`; `runTest` configures
the inputs from `testValues` and returns the results in it.

## Results of the full runs (final)

- `pytest tests/sca tests/sca_framework tests/sca_corba -q`: 931 passed; the 29 failed / 12 errors
  of that run were all in other packages' in-progress work at the time (PlatformComponentFactory /
  platform aggregate: `aggregateOf`, `kQualifierCapacity`, `platform_factory.demo_text`; split:
  `attachRemoteProcesses` undefined; one `test_sca_reports` tree mismatch from a STOP-BUG edit of
  `cpp_runtime_text.py` landing mid-run). Rerun once they settled: `test_sca_corba_domain`,
  `test_fw_platform_factory`, `test_fw_platform_deployment`, `test_fw_time`, `test_fw_split`,
  `test_fw_demo`, `test_sca_reports`: 270 passed. All FIX-SCA tests passed (`test_sca_corba_orb`,
  `test_sca_corba_generate`, `test_fw_runtime_connections`, `test_sca_model_tests`,
  `test_sca_runtime_connections`, `test_sca_identifier_threads`, `test_sca_descriptors`,
  `test_sca_integration`).
- `wf test out --strict` on examples/sca_showcase host_linux: RESULT PASS, heap violations 0
  (test_Controller 22 tests, 5 yours, including `tune_in_band`).
- sca_demo (showcase): `status ok, steps 118, failed 0, heap_violations 0`; run-time connection
  steps [76]-[84] and declared-test steps [85]-[87] OK.
- `pytest tests/runtime -q`: test_conn_retarget passes in every configuration (posix, posix-only,
  ASan/UBSan, TSan, FreeRTOS sim, bare-metal, aarch64); the 4 failing tests fail on `test_ctl`
  (test_malformed, WP-F in progress) and `test_peer_liveness` (test_unsupported_transport), not on
  FIX-SCA files.
- `pytest tests/native -q`: 308 passed, 8 failed, all on the generated stop-consistency check
  `after == WF_STATE_RUNNING || after == WF_STATE_FAILED` (`<C>.handlers`), from the STOP-BUG change
  of the test harness (a failed stop now releases); not FIX-SCA.
