# WaveForge user guide

This guide takes you from an empty folder to a running waveform on Linux, then shows how to move
parts of it to the RTOS, a bare-metal core and the FPGA. The commands were run against the examples
in `examples/` on the host; [status.md](status.md) lists the results. Host runs simulate the RTOS,
the bare-metal core and the FPGA; nothing in this guide has run on hardware.

## 1. Install

You need Python 3.11 or later, GCC or Clang, CMake 3.16 or later and Ninja. Verilator 5 is needed
only for FPGA parts, Node only to rebuild the studio.

```
git clone <repository> wave_forge && cd wave_forge
python3 -m venv .venv && . .venv/bin/activate      # optional, keeps the install separate
pip install -e .                                   # add ".[test]" for the test suite, ".[agent]" for MCP
wf --version
```

`wf` finds the runtime, schemas, board packs and templates in the checkout it was installed from,
so an editable install (`-e`) needs nothing else. If you install a copy instead (no `-e`), or run
`wf` from another checkout, point it at the checkout with `WF_HOME`:

```
export WF_HOME=/path/to/wave_forge
```

For the simulated RTOS domain, fetch the FreeRTOS kernel once:

```
third_party/fetch_freertos.sh
```

## 2. The five-minute tour

```
wf validate examples/ref_waveform/model.json
wf deployments examples/ref_waveform/model.json
wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux
wf build out/host_linux --strict
wf run out/host_linux
wf test out/host_linux --strict
```

`wf run` prints a report. The run passes when `pdus_ok` equals `total_pdus`, no connection dropped
a message and the heap-violation count is zero.

On a link between two processes each process counts only its own end, so `wf run` also compares
them: the sender's `sent` minus the receiver's `delivered`, minus what either side dropped or
rejected (`connections.<id>.reconciliation` in `--json`, with `status` `balanced`,
`in_flight_at_stop` or `unaccounted`). After a clean stop (a component asked for it, no
`--duration-ms`, timeout or signal, every process ok) a gap on a `return_full` link fails the run
("unaccounted: ..."); on a lossy link it is only reported. After any other stop the gap is shown
as "in flight at stop": the processes stopped independently and messages can still be in a queue
or a ring.

Or run the whole showcase in one go:

```
scripts/demo.sh
```

## 3. What you get

`wf generate` writes two trees.

```
out/host_linux/                  generated; delete it any time, never edit it
  wf-manifest.json               every generated file with its hash, the model and the user directory
  gen/
    README.md                    a description of this tree
    wf-ir.json                   the resolved model (IR) that build, run and test read
    CMakeLists.txt               one executable per process, plus the tests
    common/                      message structs and codecs: Pdu.h, Pdu_codec.c, wf_support.c, ...
    components/<Component>/      <Component>.h           the API between the tool and your code
                                 <Component>_gen.c       the plumbing
                                 <Component>_internal.h  shared by the plumbing and the tests only
    processes/<process>/         assembly.h, assembly.c  every thread, queue, pool and connection, statically
                                 wf_main.c               lifecycle and the result report
    tests/<Component>/           generated component tests and the test harness
    sca/                         SCA descriptors, IDL, C++ SCA interfaces and adapters
    sca/framework/               core-framework facade and the sca_demo program
    sca_corba/                   CORBA server and client (needs omniORB to build)
    docs/                        architecture, interface control document, memory ledger
    fpga/                        RTL shell, register maps, simulation (only with FPGA parts)
    target_stubs/                transports of a board deployment (only for boards)
  build/                         written by `wf build`
  run/<run id>/                  written by `wf run` and `wf test`: report.json and one log per process

examples/ref_waveform/user/      yours; created once from templates, never overwritten
  <Component>/<Component>_state.h        your state
  <Component>/<Component>_logic.h        your logic, shared by every implementation
  <Component>/<Component>_<impl>.c       your hooks, one file per implementation
  <Component>/test_<Component>.c         your tests
```

If you edit a generated file by hand, the next `wf generate` stops and tells you which file, so
the edit is not lost silently. Move the change into your user file, or pass `--force`.

## 4. Write your logic

Open `user/MacScheduler/MacScheduler_linux_c.c`. The generated header
`gen/components/MacScheduler/MacScheduler.h` lists the hooks you implement and the calls you may
make.

The state struct is yours (`MacScheduler_state.h`); in the reference it holds a transmit FIFO
`tx` with `items`, `head` and `count`. A shortened version of the reference logic:

```c
#include <string.h>

#include "MacScheduler.h"

wf_status MacScheduler_on_initialize(MacScheduler *self)
{
    memset(MacScheduler_state_of(self), 0, sizeof(MacScheduler_state));
    return WF_OK;
}

/* A PDU arrived from the application: copy it into the transmit FIFO.
 * msg is valid only during this call. */
void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg)
{
    MacScheduler_state *st = MacScheduler_state_of(self);

    if (st->tx.count == MAC_FIFO_CAPACITY) {
        st->tx_overflow++;
        return;
    }
    st->tx.items[(st->tx.head + st->tx.count) % MAC_FIFO_CAPACITY] = *msg;
    st->tx.count++;
}

/* Slot tick: release up to slot_budget PDUs as bursts. This is your scheduler. */
void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us)
{
    MacScheduler_state *st = MacScheduler_state_of(self);
    const uint32_t budget = MacScheduler_get_slot_budget(self);

    (void)now_us;
    for (uint32_t n = 0; n < budget && st->tx.count > 0u; n++) {
        const Pdu *pdu = &st->tx.items[st->tx.head];
        Burst *b = NULL;

        if (MacScheduler_to_phy_loan(self, &b) != WF_OK) {
            return;                      /* the PHY queue is full: try again next slot */
        }
        b->seq = pdu->seq;               /* fill the loaned burst in place */
        b->payload_len = (uint16_t)(pdu->payload_len < sizeof b->payload ? pdu->payload_len
                                                                         : sizeof b->payload);
        memcpy(b->payload, pdu->payload, b->payload_len);
        (void)MacScheduler_to_phy_commit(self, b);
        st->tx.head = (st->tx.head + 1u) % MAC_FIFO_CAPACITY;
        st->tx.count--;
    }
}
```

The other hooks of the component (`on_start`, `on_stop`, `on_release`, `on_configure`,
`on_from_phy`) are in the same file; the generated header lists every one.

### Logic shared by several implementations

There is one hook file per implementation of a component (`MacScheduler_linux_c.c`,
`MacScheduler_rtos_c.c`), so that what really differs between targets (a driver call, a section
attribute) has a place. Write the logic once, in `user/<Component>/<Component>_logic.h`: the
template creates it next to the first hook file, every hook file created from the template
includes it, and `wf generate` never overwrites it. Put `static inline` functions there that take
the instance and call them from the hooks of each implementation;
`examples/ref_waveform/user/MacScheduler/MacScheduler_logic.h` and
`examples/sca_showcase/user/Modem/Modem_logic.h` are complete examples. Larger shared code can go
into further `.c` files in `user/<Component>/`: the build compiles every `.c` file there into the
component, except `test_*.c` (tests) and the files of other implementations (those that define
`<Component>_on_initialize`).

### Rules for hooks

- Do not allocate. Keep state in your state struct with fixed sizes.
- Do not block or sleep. Return quickly; use a timer for periodic work.
- Do not keep the `msg` pointer after the hook returns.
- Check the result of `loan`, `commit` and `send`. `WF_FULL` means the receiver's queue is full.
- Do not keep a loaned pointer after `commit` or `cancel`: the block goes back to the pool and is
  loaned again. Where a loan can outlive its turn (kept in the state struct, cancelled later), use
  `<Component>_<port>_loan_tagged`, `_commit_loan` and `_cancel_loan`: they carry a tag per loan,
  so a late commit or cancel of an old loan is refused (`WF_INVALID`) and counted as
  `stale_loan_refused` instead of taking the block from its new holder.
- Everything that runs in one execution context is serialised, so the state of a component whose
  ports and timers share a context needs no lock.
- A component can be stopped on its own while the rest runs (SCA `Resource::stop`,
  `wf_app_component_stop`). `on_stop` is then called after its running handlers and timer hooks
  have returned, and none of them is called again until it is started; messages that arrive in
  between are dropped and counted (`refused_while_stopped` in the run report). If `on_stop`
  returns an error the component stays started and keeps working. `wf run OUT --cycle-component
  <instance>` tries this on the running deployment. Messages sent to a stopped component are lost
  unless the sender retries, so a waveform whose logic counts every message fails such a run:
  the reference `AppSource` reports the PDUs that `mac` dropped while it was stopped. On the
  showcase, `--cycle-component radio` passes: three stop/start rounds, 24 frames refused while
  stopped and counted, and all 400 frames still returned because the modem sends them again.
- Say whether the run did what it should with `<Component>_report_result(self, false, "why")`,
  never with an error from `on_stop`. An error from `on_stop` means "this component cannot
  stop": the run then fails at step `stop` with `<instance>: on_stop refused the stop
  (<status>)`, the component stays started, and it is released all the same at the end. A run
  stopped from outside before it was complete (`wf run --duration-ms`, Ctrl+C, a CORBA client's
  `stop`) is a verdict, best given in `on_release`, because `on_stop` also runs when the component
  is only stopped and started again. The reference `AppSource` does this: `wf run OUT
  --duration-ms 100` stops and releases every instance and fails with `app: stopped after 368 of
  2000 PDUs returned (incomplete run)`. A stop whose running handler or timer hook does not
  return within the drain time (1 s) fails with `<instance>: stop given up: ...`; each instance
  counts both kinds in the run report (`stops_refused`, `stop_drain_timeouts`).

Whether `to_phy` is a function call, a queue to another thread, a shared-memory ring to the RTOS
or an AXI stream to the FPGA is decided by the deployment, not by your code.

### C++ components with std::pmr

A component can be written as a C++ class whose standard containers live on a static arena. Set
this on the implementation:

```
"language": "cpp", "cpp_api": "class", "memory": {"pmr_bytes": 16384, "pmr_resource": "pool"}
```

`memory` is optional; `pmr_resource` is `pool` (freed blocks are reused) or `monotonic`. `wf
generate` writes a base class `wf_gen::<Component>_base` in `gen/components/<Component>/<Component>.hpp`
and a user file `user/<Component>/<Component>_<impl>.cpp` with your class. That file ends with
`<COMPONENT>_COMPONENT(<YourClass>);`, for example `STATS_COMPONENT(Stats_linux_cpp);`.

- One object per instance is built at initialise and destroyed at release, without heap.
- `mr()` is a `std::pmr::memory_resource` over a static buffer of `pmr_bytes`. Give it to every
  container: `std::pmr::vector<int32_t> v{mr()};`. Reserve capacity in `on_initialize`.
- A plain `std::vector`, `std::string` or `new` uses the global heap: `wf test --strict` counts it as
  a heap violation after start-up. A pmr container without a resource is refused.
- C++ is compiled without exceptions and RTTI. An exhausted arena logs `wf: pmr: <instance> refused
  a request ...` and aborts.
- In `on_configure(prop_index, next)`, `next.get_<prop>()` is the new value.

`examples/cpp_pmr_demo` runs the `Stats` class on Linux and on the FreeRTOS simulator:

```
wf generate examples/cpp_pmr_demo/model.json --deployment host_split --out out/pmr_split
wf test out/pmr_split --strict
```

Its `zcu102_r5` deployment is a Cortex-R5 cross-compile check only; on a target there is no heap
guard.

### Debugging your logic

`wf build` compiles with optimisation and debug information (`RelWithDebInfo`), so every built
process can be run under `gdb` as it is. The debug information uses short path names so that
the executable holds no path of the build machine: `wf_user/` (your user directory), `wf_gen/`
(`OUT/gen`), `wf_runtime/` (the runtime) and `wf_build/`. Tell `gdb` where they are, then break on a
hook and look at the message and your state:

```
cd out/host_linux
gdb --args build/wf_apu_main --duration-ms 2000
(gdb) set substitute-path wf_user /path/to/your/user
(gdb) set substitute-path wf_gen gen
(gdb) set substitute-path wf_runtime /path/to/wave_forge/runtime
(gdb) break AppSource_on_rx if msg->seq == 3
(gdb) run
(gdb) bt                               # hook <- generated port handler <- wf_mq_service_ <- context thread
(gdb) print *msg
(gdb) print *AppSource_state_of(self)  # your state struct
(gdb) info threads                     # one thread per execution context, named <instance>.<context>
```

Some locals show as `<optimized out>` in this build. For stepping line by line, build the same
generated project once more without optimisation, in a directory of its own:

```
cmake -S out/host_linux/gen -B out/host_linux/build-debug -G Ninja -DCMAKE_BUILD_TYPE=Debug \
      -DWF_RUNTIME_DIR=/path/to/wave_forge/runtime -DWF_USER_DIR=/path/to/your/user
cmake --build out/host_linux/build-debug --target wf_apu_main
```

Add `-DWF_SANITIZE=address` (AddressSanitizer with UndefinedBehaviorSanitizer) or
`-DWF_SANITIZE=thread` (ThreadSanitizer) to that configure line to build the process with the
runtime's sanitizer options, and run the executable as usual: a report is printed on stderr when
your code reads out of bounds, uses a message after its hook returned, or shares state between
contexts without synchronisation. `-DWF_STRICT=ON` adds the heap guard of `wf build --strict` and
works together with either sanitizer. Run RTOS-simulator processes without a sanitizer (the
simulator port is not built with sanitizers). On a split deployment, start the other processes by hand with the same `WF_RUN_ID`
in the environment so the links meet. A process held at a breakpoint stops its link heartbeat:
the other processes report it as `peer_lost` after `WF_PEER_TIMEOUT_MS` (2000 ms by default), so
raise that value in their environment for a debugging session.

## 5. Test

Each component gets a generated test that checks what can be checked without knowing your logic:
lifecycle order, property configure and query, read-only properties, every input port accepting
the smallest and largest message, codec round trips and, in a strict build, no allocator use.

Your own tests go in `user/<Component>/test_<Component>.c` and use the generated harness: inject a
message on an input port, fire a timer at a chosen time, read what the component sent on each
output port, get and set properties. No threads are involved, so the tests are deterministic.

```
wf test out/host_linux --strict          # component tests, then the system run
wf test out/host_linux --strict --json   # the same as a machine-readable report
```

### Reading the run statistics

Every process prints one `WF_RESULT` line; `wf run` and `wf test` merge them into one report. The
counters of a connection mean the same on every kind of link:

- `sent`: messages the connection accepted (`commit` or `send` returned `WF_OK`).
- `delivered`: accepted messages that left the connection: the handler returned (in one process),
  or the transport took the frame (between processes; the receiving process reports its own
  `received` and `delivered`).
- `dropped`: messages the overflow policy discarded: a new one that was not accepted (`drop_new`,
  not in `sent`) or an accepted one evicted before it left (`drop_oldest`, `keep_latest`).
- `full`: calls that returned `WF_FULL` (`return_full` back-pressure); nothing was lost.
- `sent` = `delivered` + evicted + still waiting at any time; with `return_full` nothing is
  evicted, so after a clean stop `sent` equals `delivered`.

Depth. Inside one process a connection holds at most `queue_depth` messages (on loan, waiting or
in the handler). A link between processes has three stages, each bounded by its own
`queue_depth`: the sending connection, the transport (`shm_ring`: `queue_depth` frames;
`unix_socket`: the kernel buffer) and the receiving side. A `return_full` sender therefore sees
`WF_FULL` only when up to three times `queue_depth` messages are under way. The generated memory
ledger (`gen/docs/memory.md`) repeats this rule for the links of the deployment.

For a link between processes `wf run` compares the sender's `sent` with the receiver's
`delivered` (`reconciliation`): `balanced`, `in_flight_at_stop` (the processes stopped on a timer
or a signal), `unaccounted` (after a clean stop; fails the run on a `return_full` link) or
`peer_lost`. Each link also reports the liveness of the other process (`links` in `--json`:
`peer_state` `alive`, `closed`, `waiting` or `peer_lost`, with `peer_lost`, `peer_back`,
`last_seen_ms` and `timeout_ms`): a process whose heartbeat stopped for longer than
`WF_PEER_TIMEOUT_MS` (default 2000 ms) while it was still attached, because it was killed or
hung, is reported lost and the gap of its links is put down to that. On a `unix_socket` link a
killed process is reported at once, without waiting for the timeout (its connection ended
without the goodbye an orderly stop sends), and a restarted process that connects again counts
in `peer_back`. Both `shm_ring` and `unix_socket` links have a heartbeat (`unsupported` only
appears for a plug-in transport without one). This detects a dead or hung process; it is not a
security check. `heap_calls_seen_by_guard` (older name `heap_allocs`, same
value) counts the allocator calls the heap guard saw in code linked into the executable, and
`heap_violations` those made by checked contexts after start-up; the runtime README ("Heap
guard") lists what the guard cannot see and the `LD_PRELOAD` recorder that counts the whole
process.

Shared memory. `wf run` removes shared-memory objects a run left behind. When every process ended
through its own clean-up, anything left is a leak of the processes: the run fails with `SHARED
MEMORY LEAK` and the report lists it under `shm_leaked`. After a process was stopped without its
clean-up, the removal is only reported.

## 6. The SCA output

With `"standard": {"name": "sca", "version": "4.1", "profile": "lightweight"}` in the model,
`gen/sca/` contains:

| Files | Content |
|---|---|
| `<Component>.spd.xml`, `.scd.xml`, `.prf.xml` | Software package, software component and properties descriptors |
| `<Model>.sad.xml` | Software assembly descriptor: instances, connections, assembly controller |
| `*.dcd.xml` | Device configuration descriptors for device components |
| `idl/CF_base.idl`, `idl/<Interface>.idl` | The SCA base application interfaces and your port interfaces as IDL |
| `include/CF/` | The base interfaces as C++ abstract classes, without heap or exceptions |
| `components/<Component>/<Component>_sca.hpp/.cpp` | An adapter per component that implements LifeCycle, ControllableInterface, PropertySet, TestableInterface, PortAccessor and ComponentIdentifier on top of the generated component |
| `sca_mapping.md`, `traceability.csv` | How the model maps to SCA, and a traceability matrix to fill for an assessment |

This output is SCA 4.1-aligned; nothing here is a statement of compliance, and no assessment has
taken place. `gen/sca/README.md` lists the known limits.

The SCA tests validate every generated descriptor against a DTD set, chosen in this order:
`WF_SCA_OFFICIAL_DIR`, `WF_SCA_DTD_DIR`, `third_party/sca41-official/dtd`, then the third-party
copy. The official SCA 4.1 release is distributed as PDF files and cannot be stored in this
repository. If you have it, `third_party/import_sca41_official.sh <folder of the release PDFs>`
rebuilds its DTD and IDL files into the git-ignored `third_party/sca41-official/`. A clean clone uses
the third-party copy, which `third_party/fetch_sca41_reference.sh` fetches. The official and
third-party DTDs define the same elements and attributes; `docs/review/sca41-official-check.md`
records the comparison.

```
third_party/fetch_sca41_reference.sh                       # once; third-party copy
third_party/import_sca41_official.sh ~/Downloads/Sca4.1Final   # optional; the official release PDFs
```

### The SCA showcase

`examples/sca_showcase` is a three-component waveform written to exercise the SCA features:
`RadioDevice` (a device with allocation properties), `Modem` and `Controller`; the three interface
styles `push`, `request_reply` and `operations`; and string, struct and sequence properties with
kinds (configure, query, allocation, test, ...). It has two deployments, `host_linux` (one process)
and `host_split` (two processes).

```
wf generate examples/sca_showcase/model.json --deployment host_linux --out out/showcase
wf build out/showcase --strict
wf test out/showcase --strict
```

### sca_demo: the SCA sequence in the running program

For a deployment with one Linux process, `wf build` also builds `sca_demo` from
`gen/sca/framework`. It links the static core-framework facade (domain manager, device manager,
application factory) into the same process as the waveform and runs the SCA sequence through it:
the device manager registers the devices, the domain manager installs the application,
`ApplicationFactory::create`, configure, start, traffic with counters read through `query`,
disconnect and reconnect of a connection, stop, `releaseObject`, uninstall. Before the application
starts, it also takes every component of the process from the generated SCA assembly and calls it
through its CF interfaces (`<Component>_Resource` or `_Device`): `identifier`, `query` of every
property, `configure`, `runTest(1)` (the built-in self check that the PRF declares; test 0 is a
presence check, any other id is `UNKNOWN_TEST`), and, on one component that is not the assembly controller,
`start`/`stop`/`start` and `disconnectPorts`/`connectUsesPorts`. It then makes a connection at run
time and runs the tests the model declares (see "Run-time connections and declared tests" below).
While the traffic runs, it stops and starts that component again through its
`ControllableInterface`.

The facade drives the application through these adapters:
- `ApplicationFactory.create` initialises each component through its `<Component>_Resource`.
- `ApplicationManager.start` calls `Resource::start` on every component in start order.
- `stop` calls `Resource::stop` in reverse order.
- `releaseObject` releases each application component through its adapter.

The adapters map these calls onto the runtime's per-component functions. A component stopped
through its Resource is therefore stopped in the runtime too: the stop gate keeps its handlers and
timer hooks out until it is started again. Each adapter counts its calls, and `sca_demo` checks the
counts in its own steps.

`sca_demo` prints one numbered line per step, in this order: platform start-up (device managers,
devices, file systems, event channels), installation, the checks `create()` makes before it
allocates, `create()`, file services and events, the time service, the adapter calls above,
traffic, stop, release and shut-down. The number of steps grows as features are added; the last
line, `SCA_DEMO_RESULT`, gives the count and how many failed. `gen/sca/framework/README.md` says
exactly what is linked and called. The CORBA server below exposes the same adapters over IIOP.

**Running the waveform itself through SCA.** For every Linux process with SCA adapters, `wf build`
also builds `wf_<process>_sca`. It runs the process only through the facade:
1. boot the node and register the devices;
2. install the application;
3. `ApplicationFactory.create`, then `Application.start`;
4. at the end, stop, `releaseObject`, uninstall and shut down.

`wf run <out> --sca` runs it in place of `wf_<process>`. Its `WF_RESULT` line then carries the
adapter call counts of each component, and the text report shows them under the process
(`under SCA: framework facade, application ScaShowcase_1; ...`). The plain `wf_<process>` and `wf run` start the runtime
directly, without SCA. A deployment that also has an RTOS-simulator process runs under SCA in the
same way; see "Two CPU domains under one core framework" below.

```
wf run out/showcase --sca --json      # "adapter_calls": each component initialize 1, start 1, stop 1, release 1
```

```
out/showcase/build/sca/framework/sca_demo                 # every step, then SCA_DEMO_RESULT
out/showcase/build/sca/framework/sca_demo --quiet         # steps only
```

The program exits 0 when every step passed. `gen/sca/framework/README.md` lists the options,
including a failure path where `create()` rolls back.

### The framework services

The facade in `gen/sca/framework` provides the SCA 4.1 framework services below. Each is static:
fixed tables, no heap, usable after the freeze point. `sca_demo` shows each one as steps, and
`gen/sca/framework/README.md` gives the limits.

**Application component factories.** Each process that hosts application components gets one
`ApplicationComponentFactory` (`wf_sca/ComponentFactory.hpp`). The SAD places it, and each
application instance names it with `componentfactoryref`.
- `create()` obtains every component through the factory's `createComponent`.
- A second create of the same id gives `CREATE_COMPONENT_FAILURE`.
- Releasing the application releases the components through the factory.
- `create()` accepts a `DEPLOYMENT_CHANNEL` dependency, which must name the PDD channel
  (`ch_<deployment>`).
- The result carries `COMPONENTS_ID`; read it with `wf_sca::framework::componentsOf`.

**Deployment data and checks in `create()`.**
- SPDs carry `stacksize`, `priority` and `os_name`/`processor_name` dependencies.
- SAD instances carry `coreaffinity` and `deploymentdependencies`.
- Every CPU domain that hosts a component has a DCD.

Before it allocates anything, `create()`:
- refuses a device whose capacity is too small; the reason gives both numbers;
- refuses a device assignment that matches none of the component's allocation properties;
- refuses an `executionAffinityAssignments` that differs from the model.

The generated `framework/tests/verify_deployment_plan.py` checks that the tables compiled into the
program equal the descriptors (`cmake -DWF_SCA_PLAN_CTEST=ON`, then
`ctest -R sca_deployment_plan_verifier`).

**Devices.** `gen/sca/platform/<board>_platform.hpp` models the board as a `BoardDevice`, an
AggregateDevice. Its children are:
- one `ExecutableDevice` per CPU domain, with `os_name`, `processor_name` and
  `supported_load_types`;
- for each FPGA instance, a `<C>_Device` over the register map (`<C>_regs.h`), whose `configure()`
  writes the registers and `query()` reads them back.

`releaseObject()` on a device locks it, releases its children and unregisters it. Nothing can be
loaded or executed on a static image, so `load` and `execute` raise `LOAD_FAIL` and `EXECUTE_FAIL`
with `CF_ENOTSUP`.

<!-- SCA-REST hook -->
**Platform deployment by the DeviceManager.**
- Each DeviceManager starts the board device of its DCD with the execute parameters `DEVICE_ID` and
  `COMPONENT_REGISTRY_IOR`; the device sets its identifier and registers. Each CPU DCD places a
  `<domain>_platform_component_factory`, started with `COMPONENT_IDENTIFIER` and
  `COMPONENT_REGISTRY_IOR`. It creates the board's child, the executable device of the domain, from
  the qualifiers `DEVICE_ID` and `Composite_DEVICE_IOR`; the child joins the board. Read the devices
  with `DeviceManager::registeredDevices()`.
- `DeviceManager::shutdown` releases the board first, and the board releases its children.
- Each model device has `deployondevice`, which names the executable device of its domain.
- Each device or service of the facade's process is created through the same factory, from a
  `DEVICE_ID` or `SERVICE_NAME` qualifier. The factory refuses application components.
- A property with kind `factoryparam` (scalar or string) is written as `componentfactoryproperties`
  of the component's `componentfactoryref`, with the instance value, and the DeviceManager passes it
  as a qualifier. The factory refuses a qualifier the component does not declare, and a value of
  another type, outside the property's range or `max_length`, or other than the value the process
  was built with (the image is static).

**Event channels and channels.**
- An `event` connection can name `"event_channel": "<name>"`, for example `IDM_Channel`. The
  connection is then written as two halves through that channel. `create()` connects them and
  creates the channel if it is missing. `releaseObject()` disconnects them.
- A deployment can list `"sca_channels": [{"name": "ch_a", "devices": [...]}, ...]` in order of
  preference. Without `devices`, a channel holds every device.
- `create()` uses the first `DEPLOYMENT_CHANNEL` alternative, or else the first channel of the ADD,
  that holds every device the application is connected to. Errors E-CHAN-01..03 report a name used
  twice, an entry that is not a device or service, and no channel that could host the application.

**Events and logging.** Every process has the channels `IDM_Channel` and `ODM_Channel`, and a log
service: a ring of 128 records.
- State changes made through `wf_app_*` are published as StateChangeEventType on `IDM_Channel`.
- `create()` and `releaseObject()` publish ComponentChangeEventType on `ODM_Channel`.
- `create()` writes an ADMINISTRATIVE_EVENT log record when it succeeds and FAILURE_ALARM when it
  fails.

To use them:
- In C++, register a `CosEventComm::PushConsumer` with
  `DomainManager::registerWithEventChannel(consumer, id, "IDM_Channel")`.
- In C, use `wf_event_connect_consumer` and `wf_event_publish_state`.
- Log with `wf_logl(WF_LOG_ADMINISTRATIVE_EVENT, "my_component", "...")`.

Each producer's `PRODUCER_LOG_LEVEL` property chooses which levels are kept. Delivery is synchronous.
Kept records of level 1 to 9 are also printed, as `[<seconds>.<microseconds>] [<LEVEL>] <producer>:
<text>` (monotonic clock, the same in every process of one host); `--log-level N` on a process, or
`WF_LOG_LEVEL=N` in the environment of `wf run`, prints levels 1 to N instead (0: none, up to 25).
SIGQUIT stops a process in order, like SIGTERM.

**File services.** `DomainManager::fileMgr()` is a FileManager with a fixed mount table.
- `/domain` is a read-only file system over the deployment's own descriptors, compiled into the
  program, so an RTOS node can read its domain profile too.
- On Linux, `DeviceManager::createFileSystem(dir)` creates a file system confined to `dir`. It is
  mounted at the DCD's `filesystemname` when the device manager registers.
- Names follow the SCA limits: absolute paths of up to 1024 characters, names of up to 40.
- `.` and `..` are invalid, and symbolic links are never followed, so no path leaves the directory.
- At most 8 files are open per file system.

### Run-time connections and declared tests

**Connections made at run time.** A uses port can be connected at run time to another provides port
of the same interface in the same process:
1. Call `getProvidesPorts` on the component that has the provides port.
2. Disconnect the uses port's model connection (`disconnectPorts`): a uses port carries one
   connection at a time.
3. Pass the returned `portReference` to `connectUsesPorts`, with a connectionId of your own.

The connection is made once the messages already queued for the old port are delivered (up to
`WF_SCA_DRAIN_TIMEOUT_US`, else errorCode 5). `disconnectPorts` with that id, at either end, points
the port back at its model destination, still disconnected, so connect the model connection again.
The CMake cache variable `WF_SCA_RUNTIME_CONNECTIONS` (generated) bounds how many such connections
exist at once (errorCode 4 when full). Request/reply ports and connections between processes take
only the connections of the model. Over CORBA the reference is a `WFRemote::ProvidesPort` object.
`gen/sca/README.md` lists every errorCode.

**Declared tests.** Besides the built-in tests 0 and 1, a component can declare its own tests in
the model, with ids from 2:

```
"tests": [{"id": 2, "label": "tune_in_band", "inputs": ["tune_khz"], "results": []}]
```

Implement `wf_status <Component>_test(<Component> *self, uint32_t test_id)` in your hook file.
`runTest` configures the inputs from `testValues`, calls your function and returns the results in
`testValues`. Inputs and results are properties of the component. The showcase `Controller` has
such a test, and `sca_demo` runs it.

### Two CPU domains under one core framework (host simulation)

For a deployment with a Linux process and an RTOS-simulator process, such as `host_split`, `wf run
<out> --sca` runs the whole deployment under SCA control:
- The Linux process runs as `wf_<process>_sca`. The RTOS process runs with `--control` and waits for
  the framework.
- The framework attaches over a control link: a request/reply channel in the style of RPMsg, which
  on the host is two shared-memory rings. One `RemoteResource` proxy per remote component stands in
  for it.
- `ApplicationFactory.create` initialises the remote components, configures them with the
  assembly's values (the SAD's scalar configure properties, as for local components), and connects
  the connections that have an end in the other process.
- One `ApplicationManager.start` starts the components of both processes in start order. `stop`
  and `releaseObject` stop and release them all.
- `wf run --sca --set <instance>.<property>=<value>` also reaches a remote component: the facade
  forwards it through the proxy after create.
- The `WF_RESULT` of the Linux process lists the remote components in `adapter_calls` (`"remote":
  true`) and each link in `remote_processes`.
- If either process dies, the other notices through the link's heartbeat and ends its run with a
  failed `wait` step.

```
wf generate examples/sca_showcase/model.json --deployment host_split --out out/showcase_split
wf build out/showcase_split
wf run out/showcase_split --sca --json
```

`sca_split_demo` shows the same steps one by one, including configure and query of a remote
property. Start the RTOS process first, under the same `WF_RUN_ID`:

```
cd out/showcase_split
WF_RUN_ID=demo build/wf_rpu_main --control &
WF_RUN_ID=demo build/sca/framework/sca_split_demo        # ends with SCA_SPLIT_DEMO_RESULT
```

**Connections across the two processes.** `ApplicationManager.connect` and `disconnect` of a SAD
connection switch it at every end, whichever process each end is in. A remote component's proxy is a
`CF::PortAccessor`:

| Request | Result |
|---|---|
| `connectUsesPorts` / `disconnectPorts` with a SAD connection id and its SAD peer | OK, at every end |
| `connectUsesPorts` with a new id, both ports in the same remote process, local-queue uses port | OK (at most 8 per process); the SAD connection of that port must be disconnected first (errorCode 4 otherwise) |
| `connectUsesPorts` with a new id to a port of another process (either direction) | refused, INVALID_PORT errorCode 1 or 2: between processes the data path is the SAD's |
| zero-length `disconnectPorts` | every connection of the component, at every end |
| `getProvidesPorts` | the component's provides ports; `handle` is the proxy |

**Liveness times.** A process counts its peer on the control link as lost after `WF_CTL_LOSS_MS`
without a heartbeat (default 2000). An RTOS process under `--control` whose framework process is
gone stops and releases its components itself after `WF_CTL_ABANDON_MS` (default 10000). Both are
environment variables in milliseconds (1 to 86400000). `wf run --sca --control-loss-ms MS
--control-abandon-ms MS` sets them for every process of the run and records them in the report
(`control`). A value outside that range ends the run at once: `wf run` exits 2; a process started by
hand fails its first step and exits 1.

Limits: this is a host simulation. Execute and factory parameters, and non-scalar configure
properties, are not sent to remote components at create; the remote image is built with the same
values. On the ZCU102 the same messages would go over RPMsg/OpenAMP, which needs the hardware and
is not generated.

### Over CORBA

The `sca_corba` backend (on by default) generates a server that exposes the same components as CORBA
objects and a client that runs the life cycle over IIOP. It needs omniORB 4.3 (`omniidl`,
`omniORB4`, `omniDynamic4`).

```
cmake -S out/showcase/gen/sca_corba -B out/showcase/build-corba -G Ninja \
      -DWF_RUNTIME_DIR=$PWD/runtime -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON
cmake --build out/showcase/build-corba --target scashowcase_corba_server sca_corba_client

out/showcase/build-corba/scashowcase_corba_server --ior-file /tmp/ScaShowcase.ior &     # waits
out/showcase/build-corba/sca_corba_client --ior-file /tmp/ScaShowcase.ior --expect modem.frames_ok=400
```

The client prints one line per step and `RESULT ok`; it then ends the server, which prints its own
`WF_RESULT` line. `gen/sca_corba/README.md` has the other scenarios and the naming-service variant.

**Framework facilities in the application server.** The server also publishes these objects next
to `application` in its reference file (and naming context):
- `fileManager`: a `CF::FileManager` whose `/domain` mount holds the deployment's descriptors,
  read-only (`list`, `exists`, `open`, `read`, `query`, `getMounts`);
- `eventChannelRegistry`: a `CF::EventChannelRegistry` over `IDM_Channel` and `ODM_Channel`.
  Register a `CosEventComm::PushConsumer` with `registerWithEventChannel(consumer, "<id>",
  "IDM_Channel")` to receive StateChangeEventType and ComponentChangeEventType as an `any`;
- `logConsumer` (`WFLog::LogConsumer`, WaveForge's own interface): reads the runtime's log records
  by id, level or producer id.

The waveform threads stay heap-free: the runtime only copies an event into a fixed ring, and a
thread of the CORBA layer pushes it.

**The core framework over CORBA.** The CORBA backend also builds `<model>_corba_domain`: the process
under the facade, served through the core-framework interfaces.

```
cmake --build out/showcase/build-corba --target scashowcase_corba_domain sca_corba_client
out/showcase/build-corba/scashowcase_corba_domain --ior-file /tmp/ScaShowcase_domain.ior &
out/showcase/build-corba/sca_corba_client --ior-file /tmp/ScaShowcase_domain.ior --scenario domain
```

- The reference file (or naming context `<model>.domain`) holds `domainManager`, one
  `deviceManager:<label>` per DeviceManager, `fileManager`, `eventChannelRegistry`, `logConsumer`,
  `IDM_Channel` and `ODM_Channel`.
- From the DomainManager a client reads `managers`, `applicationFactories` and `applications`. It
  calls `ApplicationFactory.create` (initConfiguration `<instance>.<property>`, with the property's
  type) and drives the returned ApplicationManager (`start`, `stop`, `configure`, `query`,
  `releaseObject`).
- `installApplication` and `uninstallApplication` work on the one compiled-in assembly.
- Each DeviceManager's directory (`--fs-root DIR`, default `sca_fs/<label>`) is mounted at `/<label>`
  and is also its `fileSys`.
- `IDM_Channel` and `ODM_Channel` are `CosEventChannelAdmin::EventChannel`s (push model).
- Calls are serialised. The server ends when the last DeviceManager is shut down.

`--scenario domain` shows every step and ends with `RESULT ok`. Limits: the domain server and the
application server are two alternatives; there is one `create` per run, no pull-model events, and
the domain server has been run only for single-process deployments.

## 7. Make your own waveform

### In the studio

Start from an empty folder. Name a model file that does not exist yet:

```
mkdir my_waveform && cd my_waveform
wf studio model.json
```

The Studio opens the template gallery: a Linux + RTOS + FPGA radio, a Linux chain, a dual-link
router, a Linux + FPGA accelerator, the SCA showcase and transceiver bursts at absolute times. Pick one and the Studio writes `model.json`
and, next to it, a `user/` directory with the logic of the template's components, so the first
Generate, Build and Run work before you change anything. Then:

1. Define messages and interfaces in the Types tab. An interface is `push` (one message one way),
   `request/reply` (a request and its reply) or `operations` (named operations, each a request with
   an optional reply).
2. Create components: kind, ports, properties, and an implementation per target kind with its
   threads, timers and which thread handles each input port. A request/reply or operations port has
   one handler per operation (`<port>_<operation>` where it is served, `<port>_<operation>_reply`
   where it is called), each with its own context picker. A property is a scalar, a `string` (max
   length), a `struct` (fields) or a `sequence` (element type, max count), with optional kinds
   (configure, query, allocation, execparam, factoryparam, test, event), units and range.
3. Drag components onto the canvas and connect output ports to input ports. Select a block to set
   its property values for that instance; values are checked against type and range as you type.
4. In the Deployment tab pick a board, place each instance and choose transports.
5. Fix what the diagnostics panel reports, then Generate, Build, Test and Run. A run lasts 3000 ms
   unless you change "run for". Run and Test are disabled for a deployment on a target board: the
   Studio cross-builds for it but nothing runs on a board from here.

`docs/review/assets/studio/` has screenshots of this walk, taken by `tests/studio/test_studio_walkthrough.py`.

### By hand

The model is one JSON file. Start from `examples/ref_waveform/model.json` or a file of
`library/templates/`; the schema is `schemas/model.schema.json`. Check it with `wf validate`, which
checks every deployment unless you name one. Each diagnostic has a rule id, the path of the
element and a hint.

### Changing a model

Change the model and run `wf generate` again into the same output directory. The generated tree is
rewritten; files of components that no longer exist are removed. Your user directory is never
overwritten:

- A new component gets new user files from the templates.
- A new port, timer or operation needs a new hook in an existing user file. `wf build` stops before
  compiling and names each missing hook; the template text of the new hooks is written into the
  generated tree, and the message says where, so you can copy it into your file.
- A hook of a renamed or removed port or timer is reported as no longer called; delete it.
- A call to a function the generated code no longer provides is reported as well.

Run `wf validate` first: renaming a component or port also renames the generated functions.

### Upgrading an old model (wf migrate)

`wf validate` refuses a model written for schema 0.1 and says to migrate it. Upgrade it:

```
wf migrate old.json --out new.json       # or --in-place; with neither, the result goes to standard output
wf migrate old.json --check              # writes nothing; exits 1 when a migration is needed
```

The migration is deterministic, validates the result and lists every change it made, including
every default it had to insert; review those lines. Bare-metal targets and models that span several
boards cannot be migrated automatically; the error says what to change first.

### Library versions (wf library)

Every library component (`library/components/*.json`) has a `version` and a content `hash`. A
component copied from the library (Studio palette or the assistant) records them in the model as
`"library": {"name", "version", "hash"}`.

```
wf library check model.json      # components whose library entry changed since they were copied
wf library list                  # library entries with version and hash
```

`wf library check` exits 1 when there is drift. Edits you made to the copy are reported but are
not drift. After changing a library component, bump its `version` and run `wf library stamp`.

### Time and transceivers (WInnForum-aligned facilities)

WaveForge has a time service and a transceiver component whose design follows the WInnForum Time
Service Facility (TS-3004) and Transceiver Facility (TS-0008). They use WaveForge's own names; no
WInnForum interface is generated, and nothing here claims conformance.
`docs/review/07-winnf-facilities-gap-analysis.md` lists what is covered.

**Time service.** The runtime keeps several timebases (see the "WINNF-TIME" section of `wf.h`):
- this domain's monotonic clock;
- terminal time, which is monotonic and never stepped;
- TAI and UTC, from one system-time estimate, in ns since 2000-01-01;
- 16 application-specific times and 16 transceiver times.

The functions:
- `wf_time_now(tb, &t)` reads a timebase together with its uncertainty.
- `wf_time_convert` maps an instant from one timebase to another.
- `wf_time_provide` gives TAI, UTC or a specific time a reference: a value, a terminal-time stamp
  and an uncertainty. Until a timebase has a reference, it reads as unknown (`WF_UNAVAILABLE`).

Timers:
- A timer can fire once: `"mode": "oneshot"` in the model.
- It can be armed at an absolute time with the generated `<Comp>_<timer>_start_at(self, &t)`; the
  time is converted once, when the timer is armed.

Board packs describe their clocks in `timebases[]`. The compiler warns (`W-TIME-01`) when a
connection with a deadline crosses domains that share no timebase. The library adds `TimeService`,
which feeds references into the runtime, and `SimGnssSource`, a host-only stand-in for a GNSS
receiver. `hdl/wf_time_counter.sv` is a time-stamp counter for the FPGA, simulated in Verilator;
an FPGA core can read it as the PL time (section 8, "FPGA parts"). Real PPS, GNSS and PTP inputs, and one time base shared by the A53, R5 and FPGA, need the board.

<!-- WINNF-TIME2 -->
More time features (runtime/README.md, "Time service, package 2"):
- `"time": {"shared": true}` in a host deployment gives its processes one time table: TAI read in
  the RTOS-simulator process is the TAI a Linux process provided.
- A `time` type for message fields and properties: a value with its timebase and uncertainty.
  Write property values as `{"ns": 0, "timebase": "tai", "uncertainty_ns": 1000}`.
- Remote messages carry their send time in ns; `wf_time_msg_stamp` reads it in a handler.
- `wf_time_sync_estimate` estimates offset and rate between two clocks from paired reads, with a
  drift simulation for host tests.
- In the SCA output, `wf_sca/TimeService.hpp` answers TS-3004-style queries (`getCurrentTAI`, ...).

**Transceiver.** The library entry `Transceiver` (`library/components/transceiver.json`) is a
transceiver device. It provides:
- sample blocks (`XcvrSampleBlock`), each with a burst id, its first-sample index and a `time_ns`
  stamp;
- bursts that start now, after the previous burst, or at an absolute transceiver time, and stop;
- tuning presets, gain lock, radio silence, reset and time access;
- time-stamped events and errors: late start, underflow, overflow, overlap and late tuning.

Instance properties of the Transceiver:
- `tx_channels` and `rx_channels` (1 to 4). E-XCVR-01 checks them against the board's
  `rf_frontends`.
- `error_policy` chooses, per error code, to report the error, stop the burst or reset its channels.
- `agc_enabled` turns on the simulated AGC. A gain lock overrides it.
- `strobe_period_ns` gives a simulated strobe. A burst created with `when = 3` starts at the next
  strobe plus its delay; the strobe comes from `mgmt.strobe` or from this period.

Channel state changes arrive as `XcvrEvent` kind 9.

<!-- XCVR-LAST -->
Receive packets: `rx_packets.set_length` (1 to 256 samples, default 256) sets how a received
block is cut on `rx0`, from the next block on. A block of 256 samples at length 100 comes back as
packets of 100, 100 and 56 samples. Each packet has its own `first_sample` and `time_ns`; flag 8
marks the last packet of a block, and I/Q pairs after `count` are zero. Other lengths are refused
(status -1, error 8) and the length in force stays; the readonly `rx_packet_length` shows it. In
the example, `c_events` names the SCA event channel `XcvrEventChannel`. The SCA facade makes and
breaks that channel connection, and the events still travel on the `c_events` transport.

It has Linux, RTOS and FPGA implementations. All of them are digital loopbacks for host runs, and
drive no RF hardware:
- A transmitted block comes back on `rx0`, stamped with its air time plus `loopback_delay_ns`.
- A request to start earlier than now plus `min_lead_time_ns` is refused and reported on `errors`.
- The FPGA implementation (`fpga_sv`) runs as RTL in Verilator and behaves as the C implementation;
  a differential testbench checks this. It is not synthesised or timed. Its control operations go
  through the command mailbox, and its streams carry the PL time (section 8, "FPGA parts").

Start from the Studio template "Transceiver bursts at absolute times"
(`examples/transceiver_loopback`). `wf test --strict` checks every stamp and every error report:

```
wf generate examples/transceiver_loopback/model.json --deployment host_split --out out/xcvr
wf build out/xcvr --strict && wf test out/xcvr --strict

wf generate examples/transceiver_loopback/model.json --deployment host_fpga --out out/xcvr_fpga
wf build out/xcvr_fpga --strict && wf test out/xcvr_fpga --strict     # the transceiver as RTL
```

**Stream interfaces.** An interface can be a one-way sample stream:

```
{"id": "RxIq", "version": "1.0.0", "style": "stream", "sample_type": "ci16", "block_samples": 256, "rate_hz": 1.92e6}
```

WaveForge generates the message `<interface>Block` (here `RxIqBlock`) with the fields `channel`,
`flags`, `burst_id`, `block_seq`, `first_sample`, `time_ns`, `count` (1 to N) and `iq` (2N values).
The interface itself becomes a push interface of that message. On a transceiver port, `rate_hz` is
checked against the board's RF front end (E-XCVR-01). A model whose interfaces are all streams may
have an empty `messages` list. In the Studio, pick the style `stream` in the Types tab, then set the
sample type, block size and rate. The block size is fixed when the model is built; `count` says how
much of each block is used.

**Field ranges.** A numeric message field may declare `"range": {"min": .., "max": ..}`. The
generated `<Msg>_range_violation()` returns the first field outside its range, or NULL; a NaN is
never inside a range. On every provides port that carries the message, the generated code checks
the range before your handler runs. An out-of-range message is counted
(`<Component>_out_of_range_messages()`) and goes to `on_<port>_out_of_range(self, msg, field)`
instead of `on_<port>`. Use that hook to answer the request, for example with a BAD_PARAM
acknowledgement.

Board packs may describe RF front ends in `rf_frontends[]`. The zcu102 (AD9361 FMC) and zcu111
(RF data converter) entries are illustrative, with nominal values only. An RF driver, real strobe
inputs, and measured tuning and stamping figures need the hardware. `hdl/wf_axis_time_gate.sv`, an
AXI4-Stream gate that releases a packet at its time, has its own testbench but is not wired into
the FPGA transceiver.

## 8. Move parts to the RTOS, bare metal and the FPGA

Your logic does not change. Add or choose a deployment that places instances elsewhere. A
component placed on a target kind for the first time needs a hook file for that implementation:
`wf generate` creates it from the template and names it ("new user template"); it includes
`<Component>_logic.h`, so with the logic there (section 4) the new file only forwards the hooks.

```
wf generate examples/ref_waveform/model.json --deployment host_split --out out/host_split
wf test out/host_split --strict          # MAC runs as FreeRTOS tasks in a second process

wf generate examples/ref_waveform/model.json --deployment host_full --out out/host_full
wf test out/host_full --strict           # PHY runs as RTL in Verilator in a third process
```

A component needs an implementation for the target kind it is placed on: `MacScheduler` has
`linux_c` and `rtos_c`; `PhyLoopback` has `linux_c` and `fpga_sv`. For an FPGA implementation you
write `user/<Component>/<Component>_core.sv`; the tool generates the AXI4-Lite register block, the
AXI4-Stream ports and the wrapper around it.

### Bare-metal domains

A domain of kind `baremetal` (os `none`) runs its components without an operating system: one
core, one stack, no threads. Each execution context becomes a cooperative run-to-completion task of
one superloop. The loop runs the highest-priority task that has a due timer or a queued event, one
bounded step at a time, and otherwise idles until the next timer. Give the implementation
`"target_kind": "baremetal"` and place it on such a domain. `examples/ref_waveform/baremetal` has
the reference waveform with `MacScheduler` as `baremetal_c`:

```
wf generate examples/ref_waveform/baremetal/model.json --deployment host_baremetal --out out/host_baremetal
wf test out/host_baremetal --strict      # MAC on the bare-metal simulator, linked over shm_ring
```

On the host, the executive runs as a process (`host_sim_baremetal` board). `host_baremetal_full`
also puts the PHY on the Verilated FPGA model. For `zcu102_baremetal`, `wf build` compiles the R5
sources with `arm-none-eabi-gcc -mcpu=cortex-r5` as a check; nothing is linked or run. The target
uses the weak port functions of `runtime/platform/baremetal` (tick timer, interrupts, idle,
console), which a board support package overrides. Nothing has run on an R5.

Rules for bare-metal processes:
- Handlers must not wait. One context per process may be marked `"blocking": true` if it must
  (E-BM-01).
- The compiler refuses an affinity across cores (E-BM-02).
- It refuses the `unix_socket` and `rpmsg` transports (E-BM-03); use `shm_ring`, or `axi_*` towards
  the FPGA.
- It refuses more contexts than the 64-slot task table (E-BM-04).
- All contexts share one stack, so size it for the deepest handler (note I-BM-01).

### FPGA parts: registers, commands and time

**64-bit registers.** A 64-bit property uses two registers, LO and HI. It is atomic for the core
when software keeps the order: write LO then HI (the HI write commits both words in one clock
cycle), and read LO then HI (the LO read captures the HI word). The generated `<Component>_regs.h`
accessors do this for you. Two software masters that use the same pair must still take turns.

**Bus responses.** Unmapped register addresses answer SLVERR. A write to a read-only register is
ignored and answers OKAY, or SLVERR if the board pack sets `"fpga": {"axi_lite_ro_write_response":
"slverr"}`; OKAY is the default because an Arm core turns an error response on a store into a fatal
abort. The two low address bits are ignored and WSTRB selects the bytes, as AXI4-Lite specifies.

**FIFO memory.** The library FIFO `hdl/wf_sync_fifo.sv` reads its memory combinationally (LUT RAM)
below 128 words, and through a register (block RAM: the first word one cycle later, still one word
per cycle) from 128 words on. Set `REG_READ` to 0 or 1 to choose.

**Control operations.** An operation bound to `axi_lite` whose largest message is at most 256 bytes
goes through the command mailbox of the instance's register block. Software writes the arguments,
op and length, then rings `MBOX_DOORBELL`. It reads a reply when `MBOX_STATUS.REP_VALID` is set, and
frees it by writing 1 to `REP_VALID`. The generated `<Component>_regs.h` accessors implement both
sequences, and `<Component>_regs.md` lists the ops. Larger messages fall back to an AXI4-Stream port,
with warning `W-LINK-02`.

**PL time.** An `fpga` implementation that declares `"fpga_time": {"input": true, "stamp_ports":
[...]}` gets the PL time counter as `time_ns[63:0]`. Its listed master streams carry the time of
each packet's first beat on TUSER. In the Verilated simulation the counter follows the platform
terminal time; the `WF_RESULT` line shows `time_coupling` and `time_source`. Software reads the
counter through `gen/fpga/include/wf_pl_time_regs.h`. Every 64-bit value (time, PPS capture, strobe
capture) is read LO then HI. Do not rewrite the alarm while it is armed.

All of this runs in Verilator on the host. Nothing here has been synthesised, timed or run on an
FPGA; the Vivado script has not been run.

## 9. Target a board

```
wf pack list
wf pack show zcu102
wf generate examples/ref_waveform/model.json --deployment zcu102 --out out/zcu102
wf build out/zcu102                      # cross-compiles; nothing is run
```

To add a board, see [board-packs.md](board-packs.md). A board pack is a JSON file; the compiler
and runtime do not change.

## 10. Optional checks and the agent layer

```
wf agent check examples/ref_waveform/model.json --deployment zcu102   # deterministic analysers
wf agent rules                                                        # what they check
wf mcp examples/ref_waveform/model.json                               # tools for an MCP client
```

The analysers need no language model. The assistant (`wf agent ask`) is off unless you configure a
provider; it can propose changes but cannot apply them.

**Approving a proposal.** A proposal made by the assistant or an MCP client is never applied by
them. A person applies it, with the Studio's Apply button or on the command line:

```
wf agent proposals MODEL                                          # stored proposals
wf agent show MODEL ID                                            # operations, diff, content hash
wf agent apply MODEL ID --approve --content-sha256 HASH           # apply exactly what you reviewed
```

The approval is bound to the proposal's content hash. If the proposal changes afterwards, the
approval is stale and nothing is applied.

**Audit log.** Every agent action (provider requests as a digest, tool calls, proposals, approvals,
applies, refusals) is written to `<project>/.wf/audit.jsonl` as a hash chain. Keys and tokens are
redacted.

```
wf agent audit verify MODEL                       # prints "audit log intact" and the head hash
wf agent audit verify MODEL --expect-head HASH    # also detects a rewritten log
```

It reports modified, deleted, inserted, replayed or reordered records. Keep the printed head hash
outside the project to use `--expect-head`.

**Isolated runner.** The build, run and cppcheck steps the agent layer starts run in an isolated
runner: allow-listed programs only, no shell, a minimal environment without secrets, the project's
`out/` directory as the only working area, CPU, memory, file-size and process limits, a time limit,
and no network (a private network namespace). Where the kernel does not allow a network namespace
the step is refused; set `WF_AGENT_RUNNER_NETWORK=allow` to run it with network access.

## 11. Command reference

| Command | Purpose |
|---|---|
| `wf validate MODEL [--deployment D]` | Check a model |
| `wf deployments MODEL`, `wf packs` | List deployments and board packs |
| `wf plan MODEL --deployment D` | Print the resolved plan |
| `wf generate MODEL --deployment D --out OUT [--backends a,b] [--user-dir U] [--force]` | Generate |
| `wf build OUT [--strict]` | Build; `--strict` links the heap guard |
| `wf run OUT [--duration-ms N] [--set inst.prop=value] [--json]` | Run all processes of a host deployment |
| `wf run OUT --sca [--control-loss-ms MS] [--control-abandon-ms MS]` | Run the deployment under the SCA facade (section 6) |
| `wf run OUT --cycle-component INST`, `--cycle-connection CONN` | Stop and start one instance, or disconnect and connect one connection, under traffic |
| `wf test OUT [--strict] [--json]` | Build, component tests, system run |
| `wf migrate MODEL [--out F \| --in-place \| --check]` | Upgrade a schema 0.1 model |
| `wf library check MODEL`, `wf library list`, `wf library stamp` | Versioned library components |
| `wf studio MODEL` | The canvas |
| `wf pack ...` | Board packs |
| `wf agent ...`, `wf mcp MODEL` | Analysers, assistant, approvals, audit log, MCP server |

### Exit codes

Every `wf` command uses the same table.

| Code | Meaning |
|---|---|
| 0 | ok |
| 1 | the run or a test failed (a functional failure of the waveform) |
| 2 | the model, a pack, an argument or the output directory is not usable |
| 3 | incomplete: a tool, tool chain or capability is missing, or nothing could be judged |
| 4 | a generated file was edited by hand |
| 5 | internal error of WaveForge |
| 6 | build failed: a compile or link error in user or generated code |
| 130 / 143 | interrupted by Ctrl+C (SIGINT) / SIGTERM, after the processes were stopped |

### Stopping a run

Ctrl+C during `wf run` or `wf test` stops every process of the deployment in order (stop, then
release), removes the shared-memory objects and exits with 130. A second Ctrl+C cuts the wait
short: a process that has not finished its stop is then ended without clean-up.
