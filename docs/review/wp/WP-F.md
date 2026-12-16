# WP-F: Multi-node control plane, APU <-> R5 (status)

Status: implemented as a host simulation; phase 2 is done and the WP-F tests pass (last update 22:02 UTC).
Phase 2 routes the facade's life cycle through the RemoteResource proxies, adds `wf run --sca` for
split deployments, query of every property, and peer-loss handling.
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

Showcase `host_split` output (abridged):
```
[ 9] ApplicationFactory.create initialized modem through its RemoteResource proxy: remote state initialized OK
[14] RemoteResource(modem).query() every property -> OK (first INSUFFICIENT_CAPACITY: 112 byte(s) of room asked), 8 properties, total_frames = 401 OK
[16] ApplicationManager.start -> OK: components of apu_main RUNNING, modem RUNNING in rpu_main (one call, start order) OK
[17] traffic across the domains: modem.frames_ok 0 -> 401 (queried over the control link) OK
[20] ApplicationManager.stop -> OK: every component stopped, modem stopped over the link (reverse start order) OK
[24] ApplicationManager.releaseObject -> OK: modem released through its proxy         OK
[27] DomainManager.unregisterComponent(DeviceManager host_sim_rpu) after the remote run ended -> OK, 1 left OK
SCA_SPLIT_DEMO_RESULT {"status": "ok", "steps": 27, "failed": 0, "device_managers": 2, "remote_processes": 1, "heap_guard": true, "heap_violations": 0}
```

## Requirement ids / gap rows

| Row / id | Status | Note |
|---|---|---|
| 43 / SCA216 (a DeviceManager per CPU domain registers with one DomainManager) | PARTIAL | host simulation: both DeviceManagers register with the one DomainManager; the remote domain's manager is a stub in the framework process, registered when the remote agent's registration arrives, unregistered when the remote run ends. No DeviceManager object runs on the R5 itself. |
| 93 APU <-> R5 transport (RPMsg / OpenAMP) | PARTIAL (host) / HARDWARE-DEPENDENT (board) | RPMsg-style request/reply control link over two shm_ring transports, with heartbeat-based loss detection. RPMsg/OpenAMP on the ZCU102 needs the hardware: not implemented, not faked; `zcu102` gets no agent. |
| Medium Profile: Management Registration across nodes | PARTIAL | registration / un-registration of the remote domain's DeviceManager over the link |
| Row 38 remote part (ComponentRegistry across processes) | PARTIAL | the DomainManager registry holds a manager of another process |
| ApplicationFactory / ApplicationManager across nodes (SCA 4.1 section 3.1.3.3.1, deployment of components on several devices and nodes) | PARTIAL (host) | create initializes, start / stop / releaseObject drive the components of the RTOS-simulator process through proxies, in SAD start order across processes. Their configure values are those of the remote image (configured at boot); remote PortAccessor (connections) is not offered: connections are static in each process. |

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
- Remote PortAccessor (connect and disconnect of a remote component's ports) is not offered: the
  connections of each process are static and switched in that process.
- Configure values at create for remote components come from the remote image, which is configured
  at boot with the SAD values. The facade does not send them again.
- The agent's abandon time (10 s) and the facade's loss detection (2 s heartbeat, 2 s call
  timeout) are compile-time constants.

## User-guide text (for docs/user-guide.md)

> **Two CPU domains under one core framework (host simulation).** For a deployment with a Linux
> process and an RTOS-simulator process, such as `host_split`, `wf run <out> --sca` runs the whole
> deployment under SCA control. The Linux process runs as `wf_<process>_sca`. The RTOS process runs with
> `--control` and waits for the framework. The framework attaches over a control link, a
> request/reply channel in the style of RPMsg, which on the host is two shared-memory rings. One
> `RemoteResource` proxy per remote component lets `ApplicationFactory.create` initialize the
> remote components. One `ApplicationManager.start` starts the components of both processes in start
> order, and `stop` and `releaseObject` stop and release them all. The `WF_RESULT` of the Linux
> process lists the remote components in `adapter_calls` (`"remote": true`) and each link in
> `remote_processes`. If either process dies, the other notices through the link's heartbeat and
> ends its run with a failed `wait` step. `sca_split_demo` shows the same steps one by one,
> including configure and query of a remote property. On the ZCU102 the same messages would go
> over RPMsg/OpenAMP, which needs the hardware and is not generated.
