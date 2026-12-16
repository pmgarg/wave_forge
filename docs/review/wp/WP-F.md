# WP-F: Multi-node control plane, APU <-> R5 (status)

Status: implemented as a host simulation; phase 3 is done and the WP-F tests pass (last update 22:55 UTC).
Phase 2 routes the facade's life cycle through the RemoteResource proxies, adds `wf run --sca` for
split deployments, query of every property, and peer-loss handling. Phase 3 makes create configure
the remote components with the assembly's values, adds connections with an end in another process
(control protocol version 2), and makes the control link's liveness times configurable at run time.
Spec: docs/review/06-sca41-gap-analysis.md section 4, WP-F; rows 43 and 93; Medium Profile
(Management Registration across nodes, section 2 "On profiles").

## What was implemented

### Phase 1: protocol, agent, proxy, registration

- **Control-message protocol and link** (new, runtime, plain C11, no heap):
  `runtime/include/wf/wf_ctl.h`, `runtime/src/wf_ctl.c` (added to `wf_runtime`).
  - Messages have a fixed size: a 28-byte header (magic `WFC1`, version, op, flags, remote life-cycle
    state, seq, status, aux, three bounded lengths, FNV-1a check value), then the component id (31
    bytes or fewer), the property id (31 bytes or fewer) and the raw property value (192 bytes or
    fewer). A message is at most 282 bytes on the wire. Ops: HELLO (registration), INITIALIZE,
    CONFIGURE, QUERY, START, STOP, RELEASE, RUN_TEST, STATE, SHUTDOWN.
  - `wf_ctl_decode` refuses every malformed frame: short, long, wrong magic or version, bad op or
    flags, a length beyond its bound or not adding up, a NUL inside an id, any single-byte
    corruption. It never uses a length from the wire to address memory beyond its bound.
  - `wf_ctl_link` is two `wf_transport_v1` instances: requests go one way, replies the other, and
    the sending end owns its transport. Both are started in turn, so neither end can wait for the
    other forever.
  - `wf_ctl_agent` (remote side) dispatches onto the runtime of its own process. `wf_ctl_client`
    (framework side) sends one request at a time, with a timeout, and skips stale replies.
- **Remote agent in the RTOS process.** The native template `wf_main.c.j2` gets the option
  `--control`, marked `WP-F hook`, only for processes of kind `rtos` with execution `freertos_posix_sim`.
  - The process wires, links, initializes and configures at boot as before.
  - It opens the control link `<model>.ctl.<process>` and does not start its components itself.
  - It answers requests until SHUTDOWN, a termination signal, or the loss of the framework's process
    (see phase 2).
  - It then stops and releases whatever the framework left, and prints its usual `WF_RESULT`.
  - Without `--control` nothing changes.
- **Linux side.** `split.py`, plus the templates `RemoteResource.hpp/.cpp.tmpl` and `sca_split_demo.cpp.tmpl`.
  - `ControlLink` (`hello()` is the registration message).
  - `RemoteResource`, a proxy that implements ComponentIdentifier, LifeCycle,
    ControllableInterface, PropertySet and TestableInterface over the link.
  - `sca_split_demo`.
  - One DeviceManager per CPU domain registers with the one DomainManager (SCA216). The remote
    domain's manager registers only once its agent has answered, and unregisters when the remote run ends.

### Phase 2: the facade routes remote components; `wf run --sca` for split deployments

- **Routing through the proxies.** New templates: `RemoteControl.hpp.tmpl` and `remote_control.cpp.tmpl`.
  Every deployment that has framework code gets them in `wf_sca_framework`. A deployment without an
  RTOS-simulator process gets stubs, and its B1 path is unchanged.
  - `attachRemoteProcesses(timeout)` opens the link to each RTOS-simulator process, takes its
    registration (process and domain are checked), and creates one `RemoteResource` per remote
    component (placement new, static storage, before the freeze point).
  - `detachRemoteProcesses()` sends SHUTDOWN and closes the links. The proxies stay, for the call counts.
  - Hooks in `Framework.cpp.tmpl`, small and marked `WP-F hook`:
    - `ApplicationFactory::create()` step 3 calls `LifeCycle::initialize` of each remote component
      through its proxy, at its place in the start order. A failure rolls back and refuses
      CREATE_APPLICATION_ERROR.
    - `Application::start` uses `startAcrossProcesses` while remote control is active: every
      component of the deployment, in SAD start order. Local components go through their
      `<C>_Resource` adapters (`componentLifecycle`, B1), remote ones through their proxies. It is
      all or nothing, with a reverse rollback.
    - `Application::stop` and the stop after a failed activate use `stopAcrossProcesses` (reverse order).
    - `teardown` (`releaseObject` and create's rollback) calls `releaseRemoteComponents`: reverse
      order, and a running component is stopped first.
    - Without attached processes the B1 `ApplicationManager` path runs exactly as before.
  - `adapterCalls` (`lifecycle.py`, marked hook) falls back to the proxy's call counts, so
    `adapter_calls` lists remote components too, with `"remote": true`.
  - `waitAcrossProcesses` waits like `wf_app_wait` and also returns when a remote component asked to
    stop (STATE with no target, polled every 10 ms) or a remote process is lost (WF_UNAVAILABLE).
- **`wf_<process>_sca` (B1's entry point), marked hooks.**
  - It attaches after `Node.boot` (step `attachRemoteProcesses`).
  - It waits with `waitAcrossProcesses`. It does not linger while remote control is active: the
    order is kept by the facade.
  - It detaches after tear-down.
  - The `sca` member of its `WF_RESULT` gains `remote_processes`: per link, the domain, peer state,
    `lost`, and the counts sent, received, malformed, timeouts and refused.
- **`wf run --sca` on split deployments** (`buildsys.py`, marked hook).
  - When the Linux process runs as `wf_<process>_sca`, every RTOS-simulator process with components
    runs with `--control`. This is checked on the executable itself, like `--linger-ms`.
  - The report marks such processes `"sca_control": true`.
  - One command now runs the whole deployment under SCA control: showcase `host_split`, reference
    `host_split`, and reference `host_full` with three processes, the FPGA simulation running as it is.
  - `--set` overrides still reach the process that hosts the instance.
- **Query of every property on the proxy.** A zero-length `query` works as in the local adapters:
  one request per property, using QUERY with no property id and the index in `aux`, answered by the
  agent in table order.
  - The reply carries the id, the raw value, and the count with the `wf_prop_type` (`aux` = count |
    type << 16). Past the last property the reply is WF_UNAVAILABLE.
  - The entries get id, type and value. Non-scalars without room are reported with the bytes they
    need (INSUFFICIENT_CAPACITY), as locally.
  - A capacity that is too small returns INSUFFICIENT_CAPACITY with the entries that fit.
  - A component the remote process does not host returns INVALID_OBJECT_REFERENCE.
  - The ids live in the proxy's own static storage.
- **A process that dies mid-run.** The control link uses the runtime's R20 heartbeat on the
  request transport (`wf_ctl_link_peer`).
  - Framework side: once the agent's heartbeat is lost (2 s) or it closed its end, a call returns
    WF_UNAVAILABLE at once, without waiting out its timeout. A timeout or a loss latches the
    `ControlLink` as lost, so later calls fail at once. `waitAcrossProcesses` returns
    WF_UNAVAILABLE. The facade's process then fails the step `wait` ("a remote process is gone"),
    stops and releases its own components, and exits 1 within about 2 s.
  - Agent side: `wf_ctl_agent_abandoned` returns true when the framework's heartbeat has been lost
    for `WF_CTL_ABANDON_MS` (10 s), or when it closed its end without SHUTDOWN. The RTOS process
    then ends the run (`wait` failed, `unavailable`), stops and releases its components itself, and
    exits 1.
  - `ctl_serve` now ticks the data links' heartbeats as `wf_app_wait` does. Before this, a process
    under `--control` reported its data links as `waiting` and its peers never saw it beat; now
    both sides report `alive`.
- **Native template.** Under `--control`, the duration and linger are ignored: the framework ends
  the run. The release at the end touches only what the framework has not released already
  (`ctl_release_rest`).
- **`sca_split_demo`** now uses the library: `attachRemoteProcesses` and the library's proxies,
  with no links of its own. Showcase `host_split` has 27 steps, including:
  - create initializes `modem` through its proxy;
  - configure and query, and query of every property (8 properties; 112 bytes of room asked
    on the first call), with room for one, and refused on a component the remote process does not host;
  - **one `ApplicationManager.start`** starts radio, ctl (local) and modem (remote) in start order;
  - traffic `modem.frames_ok` 0 -> 401;
  - runTest, then `ApplicationManager.stop` (every component stopped);
  - `releaseObject` (modem released through its proxy);
  - detach, and the DeviceManager unregisters (2 -> 1).

### Phase 3: create configures and connects the remote components; run-time liveness times

- **Create applies the assembly's configure values to remote components** (SAD
  `componentproperties` over the PRF defaults, the same rule as for local components). `split.py`
  generates `k_remote_properties` in `remote_control.cpp`. It holds every scalar, readwrite
  property of kind configure of each component of an RTOS-simulator process, with its value from
  the IR, which is the SAD's value where the SAD sets one. Examples: showcase `modem.total_frames` is
  400 (PRF default 200); reference `mac.slot_budget` is 8 (default 4).
  - `ApplicationFactory::create` step 4 (a `WP-F hook`) calls `remoteConfigureFromTable` for each
    remote component, after the local configure loop. The values go over the control link with
    the existing CONFIGURE message; they fit its 192-byte value. The proxy carries the
    `wf_prop_type` as the `CF::PropertyType`.
  - A refused value tears the application down and refuses CREATE_APPLICATION_ERROR, with the
    operation `configure` and the property id.
  - So a remote process started with another value (`--set` at boot) holds the SAD's value after
    create, as a local component would. `wf_<process>_sca` then forwards each `--set` that names a
    property of the table through the proxy (`forward_remote_override`, after create). `wf run --sca
    --set` therefore ends with the `--set` value in both kinds of process.
  - Execute and factory parameters of a remote component are those of its static image. The RTOS
    process is built with them, and the agent cannot re-execute it. Non-scalar properties (string,
    struct, sequence) keep their boot value, which is the SAD's, because the remote image is
    configured at boot with the same values. Both are documented limits.
- **Connections with an end in another process** (control protocol version 2). New ops:
  CONNECT, DISCONNECT and CONNECTION on a model connection; CONNECT_PORTS and DISCONNECT_PORT for a
  connection made at run time; PORT to describe a port. A frame of another version decodes as
  WF_VERSION: the agent answers it with status WF_VERSION (counted in `version_mismatch`), and the
  client's call returns WF_VERSION at once. A version-1 agent does not answer version-2 frames, so
  against it a call times out.
  - *Model connections* (declared in the SAD) with an end in a remote process. Both cases are
    switched at every end over the control link: local and remote ends (shm_ring), and both ends in
    one remote process.
    - Entry points: `ApplicationFactory.create` (step 5), `ApplicationManager.connect` /
      `disconnect` (`Application::applyConnection`), `connected()`, and teardown. Each has a
      `WP-F hook` that calls `connectAcrossProcesses` / `connectedAcrossProcesses`.
    - Connect: the receiving ends record the connection first, then the sending end (in the uses
      component's process) is switched on. If that fails, the receiving ends that were not
      connected before are put back.
    - Disconnect: the traffic is cut at the sending end first. The receiving ends are recorded even
      when the sending end's process is gone, and the first error is returned.
    - The data path is the model's own transport. A disconnected connection refuses sends at its
      sending end (`refused` in `WF_RESULT`), and connect switches it back on.
  - *The proxy's PortAccessor.* `RemoteResource` is now also a `CF::PortAccessor`; the errorCode
    values follow SCA 4.1 section 3.1.3.2.1.2.3.6.
    - `connectUsesPorts` / `disconnectPorts` with a model connection id switch that connection at
      every end, as above. The `portReference` must be the model's peer: its proxy, or the local
      `wf_component`, plus the port name.
    - `connectUsesPorts` with a *new* connection id makes a connection at run time inside the
      remote process (`wf_app_connect_ports` of FIX-SCA S-08, through CONNECT_PORTS). Conditions:
      - the target is a provides port of a component of the same remote process (the reference
        from that component's proxy's `getProvidesPorts`);
      - the uses port's sending connection stays in that process (local queue or direct call; PORT
        reports this as `WF_CTL_PORT_LOCAL_PATH`);
      - the model connection of that port is disconnected first;
      - at most 8 run-time connections per remote process (`WF_CTL_RUNTIME_CONNECTIONS`).
    - The same request again returns OK (SCA7). `disconnectPorts` ends the connection. A
      zero-length `disconnectPorts` ends every connection of the component at every end: run-time
      ones and model ones.
    - `getProvidesPorts` lists the remote component's provides ports. The `interfaceRepId` is the
      agent's interface id; the `handle` is the proxy.
    - Refusals (InvalidPort errorCode):
      - unknown port or wrong direction: 3;
      - empty, unknown or conflicting connection id: 2;
      - a reference that is not the model's peer, or a new connection to a port of another process
        (no data path is made at run time between processes): 1;
      - a uses port whose sending end is a cross-process transport: 2;
      - no free slot, or the port already carries a connection: 4;
      - the remote process is gone or refused: 5;
      - a null sequence: 6.
  - *A local adapter asked for a new connection to a remote component's port* (FIX-SCA's
    `Resource::connectUsesPorts`) refuses with INVALID_PORT: errorCode 2 when its uses port
    has a cross-process sending end, errorCode 1 when the reference is not a component of its process.
- **Run-time liveness times.** `WF_CTL_LOSS_MS` sets how long the peer's heartbeat may stop before
  it counts as lost (default 2000). `WF_CTL_ABANDON_MS` sets how long the agent waits after that
  before it ends the run itself (default 10000). Both are environment variables with values of
  1..86400000 ms, digits only (`wf_ctl_parse_ms`).
  - The RTOS process under `--control` reads them when it parses its arguments. A bad value fails
    the step `arguments` at once (exit 1). It logs `control link ... up (peer lost after N ms,
    abandoned after M ms)`.
  - The facade (`wf_<process>_sca`, `sca_split_demo`) reads them through `remoteTimes`. A bad value
    fails the step `controlTimes` before any wait. `ControlLink::setLossMs` sets the loss time, and
    a call over the link waits max(loss, 2000) ms for its reply.
  - `remote_processes` in `WF_RESULT` reports `loss_ms`, `call_timeout_ms` and `version_mismatch`.
  - The agent abandons when both have passed (the heartbeat counts as lost, and `WF_CTL_ABANDON_MS`
    has passed since the last beat), so the effective time is max(loss, abandon).
  - `wf run --sca --control-loss-ms MS --control-abandon-ms MS` sets both for every process of the
    run. Each option falls back to the environment variable, then to the default. A bad value, or
    the options without `--sca`, is a usage error (exit 2). The report gains
    `"control": {"processes": [...], "loss_ms": N, "abandon_ms": M}`.
- **`sca_split_demo`** (showcase `host_split`: 37 steps) adds these steps:
  - the value after create (the SAD's);
  - `ApplicationManager.disconnect` / `connect` of a connection with a remote end;
  - the proxy's `disconnectPorts` / `connectUsesPorts`;
  - `getProvidesPorts`;
  - a new connection across processes refused (errorCode 1), in both directions (the local
    adapter's refusal);
  - the seven refusal codes;
  - a zero-length `disconnectPorts` (5 of 5 connections cut and connected again).
  - With two components in the remote process (the test-only deployment `host_split_pair`, mac and
    phy in rpu_main), it also makes a connection at run time inside that process and removes it.

Showcase `host_split` output (abridged):
```
[11] ApplicationFactory.create initialized modem through its RemoteResource proxy: remote state initialized OK
[12] RemoteResource(modem).query(total_frames) after create -> OK, value 400 (the assembly's value) OK
[16] RemoteResource(modem).query() every property -> OK (first INSUFFICIENT_CAPACITY: 112 byte(s) of room asked), 8 properties, total_frames = 401 OK
[18] ApplicationManager.disconnect(c_tx) -> OK: traffic cut in rpu_main (sending end), recorded here OK
[19] ApplicationManager.connect(c_tx) -> OK: at both ends                             OK
[20] RemoteResource(modem).disconnectPorts / connectUsesPorts(c_tx) -> OK / OK        OK
[21] RemoteResource(modem).getProvidesPorts() -> OK: 3 provides port(s), first from_radio of FramePush OK
[22] RemoteResource(modem).connectUsesPorts(new id -> radio.tx of this process) refused -> INVALID_PORT, errorCode 1 (no data path made at run time between processes) OK
[23] RemoteResource(modem) PortAccessor refusals, errorCode: unknown port 3, provides port 3, empty id 2, not the peer 1, unknown connection 2, uses port 3, null sequence 6 OK
[24] RemoteResource(modem).disconnectPorts() zero length -> OK: 5 of 5 connection(s) cut at every end, 5 connected again OK
[25] Resource(radio).connectUsesPorts(new id -> modem.from_radio in rpu_main) refused -> INVALID_PORT, errorCode 2; c_rx still connected OK
[26] ApplicationManager.start -> OK: components of apu_main RUNNING, modem RUNNING in rpu_main (one call, start order) OK
[27] traffic across the domains: modem.frames_ok 0 -> 401 (queried over the control link) OK
[30] ApplicationManager.stop -> OK: every component stopped, modem stopped over the link (reverse start order) OK
[34] ApplicationManager.releaseObject -> OK: modem released through its proxy         OK
[37] DomainManager.unregisterComponent(DeviceManager host_sim_rpu) after the remote run ended -> OK, 1 left OK
SCA_SPLIT_DEMO_RESULT {"status": "ok", "steps": 37, "failed": 0, "device_managers": 2, "remote_processes": 1, "heap_guard": true, "heap_violations": 0}
```

`host_split_pair` (test-only, mac and phy in rpu_main):
```
RemoteResource(mac).connectUsesPorts(wf_demo_runtime: mac.to_phy -> mac.from_phy, both in rpu_main) -> OK, again OK; ApplicationManager.connect(c_mac_phy) meanwhile -> INVALID_PORT OK
RemoteResource(mac).disconnectPorts(wf_demo_runtime) -> OK; ApplicationManager.connect(c_mac_phy) -> OK OK
```

## Requirement ids / gap rows

| Row / id | Status | Note |
|---|---|---|
| 43 / SCA216 (a DeviceManager per CPU domain registers with one DomainManager) | PARTIAL | host simulation: both DeviceManagers register with the one DomainManager; the remote domain's manager is a stub in the framework process, registered when the remote agent's registration arrives, unregistered when the remote run ends. No DeviceManager object runs on the R5 itself. |
| 93 APU <-> R5 transport (RPMsg / OpenAMP) | PARTIAL (host) / HARDWARE-DEPENDENT (board) | RPMsg-style request/reply control link over two shm_ring transports, with heartbeat-based loss detection. RPMsg/OpenAMP on the ZCU102 needs the hardware: not implemented, not faked; `zcu102` gets no agent. |
| Medium Profile: Management Registration across nodes | PARTIAL | registration / un-registration of the remote domain's DeviceManager over the link |
| Row 38 remote part (ComponentRegistry across processes) | PARTIAL | the DomainManager registry holds a manager of another process |
| ApplicationFactory / ApplicationManager across nodes (SCA 4.1 section 3.1.3.3.1, deployment of components on several devices and nodes) | PARTIAL (host) | create initializes the components of the RTOS-simulator process through proxies, configures them with the assembly's scalar configure values, and connects the connections with a remote end at every end. start / stop / releaseObject drive them in SAD start order across processes; ApplicationManager connect / disconnect / connected work across processes. Execute / factory parameters of a remote component are those of its static image. |
| PortAccessor of a remote component (SCA7, SCA519, section 3.1.3.2.1.2) | PARTIAL (host) | the proxy implements connectUsesPorts / disconnectPorts / getProvidesPorts: model connections at every end, new connections inside one remote process (local path only, 8 per process), the InvalidPort errorCodes for the rest. A new connection between processes is refused (errorCode 1 or 2): the inter-process data path is the model's transports, fixed at generation. |

## Files changed

New (phase 1): `runtime/include/wf/wf_ctl.h`, `runtime/src/wf_ctl.c`, `runtime/tests/test_ctl.c`,
`host/wf/generators/sca/framework/split.py`, `templates/{RemoteResource.hpp.tmpl, RemoteResource.cpp.tmpl,
sca_split_demo.cpp.tmpl}`, `tests/sca_framework/test_fw_split.py`, this file.

New (phase 2): `host/wf/generators/sca/framework/templates/{RemoteControl.hpp.tmpl, remote_control.cpp.tmpl}`.

Edited in phase 2. Changes to other packages' files are small and marked `WP-F hook`:
- `runtime/include/wf/wf_ctl.h`, `runtime/src/wf_ctl.c`: query by index, heartbeat on the link,
  `wf_ctl_link_peer`, `wf_ctl_agent_abandoned`, the `refused` counter, and STATE with no target.
- `runtime/tests/test_ctl.c`: query by index, liveness over a loopback heartbeat.
- `host/wf/generators/native/templates/wf_main.c.j2`: inside the rtos-simulator `{% if %}` blocks
  only. Linux and board processes render byte-identical.
- `host/wf/generators/sca/framework/templates/Framework.cpp.tmpl`: 6 hooks (include, create step 3,
  teardown, start, failed-activate stop, stop).
- `templates/sca_main.cpp.tmpl` (B1): include, attach, wait, linger, detach, remote adapter calls,
  `remote_processes`, header comment.
- `templates/RemoteResource.{hpp,cpp}.tmpl`, `templates/sca_split_demo.cpp.tmpl`.
- `framework/lifecycle.py` (B1): include and `adapterCalls` fallback.
- `framework/code.py`: library sources hook.
- `framework/split.py`, `framework/readme.py`: file descriptions.
- `host/wf/buildsys.py`: `CONTROL_OPTION`, `_controlled_processes`, `--control` per process, and
  the `sca_control` report field.
- `host/wf/commands/run.py`: `--sca` help text.
- `tests/sca_framework/fw_support.py`: `LIBRARY` includes the two new files.
- `tests/sca_framework/test_fw_split.py`: phase-2 tests.
- `tests/runtime/test_runtime.py`: `test_ctl` in `PORTABLE_TESTS` (one marked line).

Edited in phase 3. Changes to other packages' files are small and marked `WP-F hook`:
- `runtime/include/wf/wf_ctl.h`, `runtime/src/wf_ctl.c` (WP-F's own files): version 2, WF_VERSION
  replies, connection and port ops, run-time connections, `wf_ctl_link_set_loss_ms`,
  `wf_ctl_parse_ms`, the agent's `abandon_ms`, and the `version_mismatch` counter.
- `runtime/tests/test_ctl.c`: `test_version`, `test_times` and `test_connections`.
- `host/wf/generators/native/templates/wf_main.c.j2`: the times from the environment, read in the
  rtos/bare-metal simulator `{% if %}` blocks only. Linux and board processes render as before.
- `templates/Framework.cpp.tmpl`: 5 hooks (create's remote configure loop, create step 5,
  teardown, applyConnection, connected).
- `templates/sca_main.cpp.tmpl` (B1): step `controlTimes`, `forward_remote_override`, the attach
  argument, and the new `remote_processes` fields.
- `templates/{RemoteControl.hpp, remote_control.cpp, RemoteResource.hpp, RemoteResource.cpp,
  sca_split_demo.cpp}.tmpl`, `framework/split.py` (WP-F's own files).
- `host/wf/buildsys.py`: `CONTROL_TIMES`, `control_ms_arg`, `control_times`, the run's
  environment, and `report["control"]`. `host/wf/commands/run.py`: `--control-loss-ms`,
  `--control-abandon-ms`.
- `tests/sca_framework/test_fw_split.py`: phase-3 tests.

## Tests run (phase 3)

- Runtime: `test_ctl` has 1572 checks, 0 failures, on posix, the FreeRTOS simulator and bare metal,
  and with `-DWF_SANITIZE=address`. `wf_ctl.c` and `test_ctl.c` compile clean with strict gcc and
  clang flags. New tests:
  - version mismatch: v1, v3 and v9 frames decode as WF_VERSION; the agent answers WF_VERSION
    without handling the request; the client returns WF_VERSION at once; a stale v3 reply is
    skipped;
  - `wf_ctl_parse_ms` / `set_loss_ms` good and bad values;
  - CONNECT / DISCONNECT / CONNECTION, PORT by name and by index (with `LOCAL_PATH`), every
    CONNECT_PORTS refusal including slots full, a run-time connection that delivers to its new
    target, and DISCONNECT_PORT with reuse of the id.
- `pytest tests/sca_framework/test_fw_split.py`: 53 passed. Phase-3 tests:
  - the remote property table equals the IR's SAD-effective values (showcase, reference), and is
    empty without a remote process; the Framework hooks;
  - `buildsys.control_times` / `control_ms_arg`: option, environment, default, bad values;
  - built (showcase and reference). The remote process starts with `--set <comp>.<prop>=SAD+3`,
    and the demo reads the SAD value after create. The run also checks the connection steps, the
    seven refusal codes, the zero-length `disconnectPorts`, the local adapter's refusal, and the
    default-times log line;
  - `wf run --sca --set <remote prop> --control-loss-ms 1500 --control-abandon-ms 4000`: the final
    remote value is the `--set` one; `report["control"]`, `loss_ms` / `call_timeout_ms` of the
    link, and the agent's log line;
  - `wf run` usage errors (exit 2): 0, a non-number, the options without `--sca`, and a bad
    `WF_CTL_ABANDON_MS` in the environment;
  - both processes with a bad time: exit 1 in under 5 s, at `arguments` / `controlTimes`;
  - the kill tests with the default times and with `WF_CTL_LOSS_MS=1000`,
    `WF_CTL_ABANDON_MS=2500`. With the short times the remote process ends 2.2..8 s after the
    facade is killed, against 9..30 s with the defaults;
  - `host_split_pair`, built from a patched copy of the reference model: a connection made at run
    time inside the remote process.
- `pytest tests/sca_framework --ignore test_fw_split.py`: 554 passed, 0 failed.
- `pytest tests/tooling/test_tooling_run.py tests/native/test_component_stop.py tests/native/test_generation.py`: 98 passed.
- `pytest tests/runtime`: 11 passed (`test_ctl` in all three variants).
- `pytest tests/baremetal/test_baremetal_e2e.py -k "control or split"`: 4 passed (the split demo
  against the bare-metal node, whose wf_main reads the same times).
- `wf test <out> --strict`: showcase `host_split` and reference `host_split` RESULT PASS, heap violations 0.

## Tests run (phase 2)

- Runtime: `cmake --build <b> --target test_ctl test_ctl_freertos test_ctl_baremetal; ctest -R test_ctl`
  gives 3/3 passed, 1098 checks each (posix, FreeRTOS simulator, bare metal). `test_ctl` also
  passes with `-DWF_SANITIZE=address`. `wf_ctl.c` and `test_ctl.c` compile clean with gcc and
  clang `-std=c11 -Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion -Werror`.
- `pytest tests/sca_framework/test_fw_split.py`: 27 tests. Unless a test says otherwise below, it
  is parametrized for the showcase and the reference waveform:
  - generation per deployment;
  - remote control generated for every deployment: 1 process on host_split, stubs on host_linux;
  - control agent only in RTOS-simulator processes;
  - `sca_split_demo` run, covering create initializing through the proxy, one start for both
    processes, query of every property and its refusals, and release through the proxy;
  - demo without the remote process;
  - `wf run --sca` on `host_split`, checking the adapter calls of the remote component, `sca_control`, and RELEASED;
  - the remote process killed mid-run: the facade fails at `wait` within 15 s, heap 0;
  - the facade killed mid-run: the remote process ends after the 10 s abandon time, components RELEASED, heap 0;
  - `wf run --sca` with the remote process killed: the facade still ends in order (not killed), heap 0;
  - an RTOS process without `--control`: attach fails with a timeout, and the reason names `--control`;
  - `wf run --sca` on the reference `host_full` (three processes, verilator).
- `pytest tests/sca_framework -q` (final, the whole package with every WP-F change): 556 passed.
  An earlier run had transient failures in `test_fw_generation` / `test_fw_descriptors` while
  another package was mid-edit; they passed on re-run (195 passed).
- `pytest tests/runtime -q`: `test_ctl` added to `PORTABLE_TESTS` (so `test_ctl_freertos` is in the
  FreeRTOS set). 10 passed, 1 failed: `test_posix_suite` failed once, on `test_context_freertos`
  `test_timer_skip` (`missed <= 12u`, a timing check under load, not WP-F code). On re-run,
  `test_posix_suite` passed.
- `pytest tests/tooling/test_tooling_run.py tests/native/test_component_stop.py tests/native/test_generation.py -q`: 97 passed.
- `pytest tests/sca/test_sca_lifecycle.py tests/sca/test_sca_reports.py -q`: 73 passed.
- `wf test <out> --strict`: showcase `host_split` RESULT PASS, heap violations 0; reference `host_split` RESULT PASS, 0.

## What remains

- RPMsg/OpenAMP on the ZCU102 is hardware-dependent. It needs a `wf_transport_v1` over an RPMsg
  endpoint pair on Linux (`/dev/rpmsgN`) and on the R5 (OpenAMP). The agent, proxies and routing
  then apply unchanged.
- A DeviceManager that runs on the R5 itself. Today the remote domain's manager is a stub in the
  framework process. Remote device registration (Device / allocateCapacity over the link) is not
  done. No deployment places a device in an RTOS process (both rpu DCDs have none), so it could not
  be exercised. The R5-side manager belongs with the board work.
- A new connection between two processes at run time (a uses port pointed at a provides port of
  another process) is refused. The inter-process data path is the model's transports: shm_ring
  pairs named and sized at generation, one per connection. Supporting it needs a pool of spare
  transports per process pair, which the runtime does not have. `wf_conn_retarget` refuses REMOTE
  connections for the same reason.
- Execute and factory parameters, and non-scalar configure properties of remote components, are
  not sent at create. The remote image is built with the same values; re-executing a component of
  the RTOS image is not possible.
- A version-1 agent does not answer version-2 frames, so a mixed pair fails by timeout, not by
  WF_VERSION. Version 2 itself answers every other version with WF_VERSION.

## User-guide text (for docs/user-guide.md)

> **Two CPU domains under one core framework (host simulation).** For a deployment with a Linux
> process and an RTOS-simulator process, such as `host_split`, `wf run <out> --sca` runs the whole
> deployment under SCA control. The Linux process runs as `wf_<process>_sca`. The RTOS process runs with
> `--control` and waits for the framework. The framework attaches over a control link, a
> request/reply channel in the style of RPMsg, which on the host is two shared-memory rings. One
> `RemoteResource` proxy per remote component lets `ApplicationFactory.create` initialize the
> remote components, configure them with the assembly's values (the SAD's scalar configure
> properties, as for local components), and connect the connections that have an end in the other
> process. One `ApplicationManager.start` starts the components of both processes in start
> order, and `stop` and `releaseObject` stop and release them all. `wf run --sca --set
> <instance>.<property>=<value>` also reaches a remote component: the facade forwards it through the
> proxy after create. The `WF_RESULT` of the Linux
> process lists the remote components in `adapter_calls` (`"remote": true`) and each link in
> `remote_processes`. If either process dies, the other notices through the link's heartbeat and
> ends its run with a failed `wait` step. `sca_split_demo` shows the same steps one by one,
> including configure and query of a remote property. On the ZCU102 the same messages would go
> over RPMsg/OpenAMP, which needs the hardware and is not generated.
>
> **Connections across the two processes.** `ApplicationManager.connect` / `disconnect` of a SAD
> connection switch it at every end, whichever process each end is in. A remote component's proxy
> is a `CF::PortAccessor`:
>
> | Request | Result |
> |---|---|
> | `connectUsesPorts` / `disconnectPorts` with a SAD connection id and its SAD peer | OK, at every end |
> | `connectUsesPorts` with a new id, both ports in the same remote process, local-queue uses port | OK (at most 8 per process); the SAD connection of that port must be disconnected first (errorCode 4 otherwise) |
> | `connectUsesPorts` with a new id to a port of another process (either direction) | refused, INVALID_PORT errorCode 1 or 2: between processes the data path is the SAD's |
> | zero-length `disconnectPorts` | every connection of the component, at every end |
> | `getProvidesPorts` | the component's provides ports; `handle` is the proxy |
>
> **Liveness times.** A process counts its peer on the control link as lost after
> `WF_CTL_LOSS_MS` without a heartbeat (default 2000). An RTOS process under `--control` whose
> framework process is gone stops and releases its components itself after `WF_CTL_ABANDON_MS`
> (default 10000). Both are environment variables in milliseconds (1..86400000).
> `wf run --sca --control-loss-ms MS --control-abandon-ms MS` sets them for every process of the
> run and records them in the report (`control`). A value outside that range ends the run at once:
> `wf run` exits 2; a process started by hand fails its first step and exits 1.
