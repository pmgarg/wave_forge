---
product: WaveForge
title: User Guide
author: Prateek Mohan Garg
---

# WaveForge User Guide

**Product:** WaveForge · **Author:** Prateek Mohan Garg

This is the illustrated edition of [the user guide](../user-guide.md). It takes you from an empty folder
to a running waveform on Linux, then shows the SCA 4.1-aligned output and its core framework, how to
move parts of a waveform to the RTOS, a bare-metal core and the FPGA, components written in C++ with
`std::pmr`, the transceiver and time facilities, how to build a waveform of your own in the Studio, and
what to do when something stops you.

Everything in this guide ran on a Linux host. The RTOS, bare-metal and FPGA domains are host
simulations: the FreeRTOS kernel in its POSIX port, the bare-metal superloop executive as a process,
and RTL in Verilator. Board deployments are cross-built only. Nothing here has run on hardware.

Every command in this guide was run while the guide was built, by `scripts/make_illustrated_guide.sh`
(except the clone and install commands of section 1, which set up the checkout the build ran in), and the
output under each command is the real output of that run ({{generated_at}}, `{{text version}}`),
shortened with "…" where it is long. Paths of the working copy are shown as `~/wave_forge`. Every Studio
picture was taken from the running Studio in headless Chromium; a red box marks the control the text
talks about.

## 0. WaveForge at a glance

You describe a waveform in one JSON model: messages, interfaces, components with ports and properties,
how instances are connected and where each instance runs (a deployment). `wf` checks the model and
generates the C plumbing, tests, SCA descriptors, a CORBA server and client and, for FPGA parts, the RTL
shell. You write only the logic of each component, in files that are never overwritten.

![The WaveForge system: the model, the compiler, generated code and your code, the Studio and the agent layer](images/diagram-01-system-overview.png)

![Architecture blocks of WaveForge](images/diagram-02-architecture-blocks.png)

The generation flow: `wf validate` checks the model, `wf generate` resolves it for one deployment and
writes the generated tree, `wf build` compiles it together with your user code, `wf run` starts every
process of the deployment and `wf test` runs the component tests and then the system run.

![What wf generate writes: the generated tree and your user tree](images/diagram-05-generated-structure.png)

![Deployment domains: Linux, RTOS and FPGA on the host simulator and on a board](images/diagram-03-deployment-domains.png)

An implementation of a component targets one kind of domain. What each kind is in this guide:

| Target kind | What runs | How it ran for this guide | Section |
|---|---|---|---|
| `linux` | POSIX threads in a Linux process | natively on the host | [2](#2-the-five-minute-tour) |
| `rtos` | FreeRTOS tasks | host simulation: the FreeRTOS POSIX port, as a process | [9.1](#91-the-rtos) |
| `baremetal` | cooperative run-to-completion tasks of one superloop, no OS | host simulation: the bare-metal executive, as a process | [9.3](#93-bare-metal) |
| `fpga` | your SystemVerilog core in a generated AXI shell | host simulation: RTL in Verilator, as a process | [9.2](#92-the-fpga), [10.4](#104-the-transceiver-as-rtl-and-the-pl-time) |
| a board (`zcu102`, ...) | the same code for the board's cores | cross-compiled only; nothing runs | [11](#11-target-a-board) |

What the guide covers beyond the basic flow:

| Feature | Section |
|---|---|
| SCA 4.1-aligned descriptors, IDL, adapters and the core-framework facade (`sca_demo`), CORBA | [6](#6-the-sca-output) |
| Two CPU domains (Linux and RTOS) under one core framework | [6.4](#64-two-cpu-domains-under-one-core-framework) |
| Framework services: deployment options, device capacity, factory parameters, events, log, files, time | [6.5](#65-the-framework-services-in-sca_demo) |
| C++ components whose containers live on a static `std::pmr` arena | [4.3](#43-c-components-with-stdpmr) |
| Bare-metal domains (superloop executive) | [9.3](#93-bare-metal) |
| Transceiver (TS-0008-aligned) with bursts at absolute times, packet length, events | [10](#10-transceiver-and-time-service) |
| Time service (TS-3004-aligned) and the PL time counter | [10.4](#104-the-transceiver-as-rtl-and-the-pl-time), [10.5](#105-the-time-service) |
| Stream interfaces (sample blocks) | [10.6](#106-stream-interfaces) |

## 1. Install

You need Python 3.11 or later, GCC or Clang, CMake 3.16 or later and Ninja. Verilator 5 is needed only
for FPGA parts, Node only to rebuild the studio.

```
git clone <repository> wave_forge && cd wave_forge
python3 -m venv .venv && . .venv/bin/activate      # optional, keeps the install separate
pip install -e .                                   # add ".[test]" for the test suite, ".[agent]" for MCP
wf --version
```

The last command prints the version:

{{run version}}

`wf` finds the runtime, schemas, board packs and templates in the checkout it was installed from, so an
editable install (`-e`) needs nothing else. If you install a copy instead (no `-e`), or run `wf` from
another checkout, point it at the checkout with `WF_HOME`:

```
export WF_HOME=/path/to/wave_forge
```

For the simulated RTOS domain, fetch the FreeRTOS kernel once. The script is safe to run again:

{{run fetch_freertos}}

## 2. The five-minute tour

Six commands take the reference waveform (an application source, a MAC scheduler and a PHY loopback)
from the model to a tested program:

{{cmds validate deployments gen_linux build_linux run_linux test_linux}}

### 2.1 Check the model

`wf validate` checks the model and every deployment in it. Notes (`INFO`) are not errors: here they say
that the board deployment `zcu102` is illustrative.

{{run validate}}

### 2.2 List the deployments

{{run deployments}}

### 2.3 Generate, build and run

{{run gen_linux}}

{{run build_linux}}

{{run run_linux}}

`wf run` prints a report. The run passes when `pdus_ok` equals `total_pdus`, no connection dropped a
message and the heap-violation count is zero: above, `pdus_ok=2000` of `total_pdus=2000`, `dropped 0` on
every connection and `heap violations 0`. The `scheduling` line says the threads did not get real-time
priorities; that is expected on a desktop where `WF_RT_SCHED` is not set.

### 2.4 Test

{{term test_linux | wf test --strict: component tests, then the system run, RESULT: PASS}}

### 2.5 The whole showcase in one go

`scripts/demo.sh` runs the same steps into a temporary directory and lists what was generated:

{{run demo head=14 tail=16}}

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

On the reference waveform, after the tour:

{{run tree}}

{{run user_files}}

If you edit a generated file by hand, the next `wf generate` stops and tells you which file, so the edit
is not lost silently. Move the change into your user file, or pass `--force` (see
[Troubleshooting](#15-troubleshooting)).

## 4. Write your logic

Open `user/MacScheduler/MacScheduler_linux_c.c`. The generated header
`gen/components/MacScheduler/MacScheduler.h` lists the hooks you implement and the calls you may make:

{{run hooks}}

The state struct is yours (`MacScheduler_state.h`); in the reference it holds a transmit FIFO `tx` with
`items`, `head` and `count`. A shortened version of the reference logic:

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

The other hooks of the component (`on_start`, `on_stop`, `on_release`, `on_configure`, `on_from_phy`) are
in the same file; the generated header lists every one.

In the Studio, select an instance and open the **Code** panel to read the same files: the generated API,
your code, the tests and the SCA adapter of that component.

![The Code panel: the generated API, your code, the tests and the SCA files of the selected component](images/studio-21-code-panel.png)

### 4.1 Logic shared by several implementations

There is one hook file per implementation of a component (`MacScheduler_linux_c.c`,
`MacScheduler_rtos_c.c`), so that what really differs between targets (a driver call, a section
attribute) has a place. Write the logic once, in `user/<Component>/<Component>_logic.h`: the template
creates it next to the first hook file, every hook file created from the template includes it, and
`wf generate` never overwrites it. Put `static inline` functions there that take the instance and call
them from the hooks of each implementation. In the reference waveform:

{{run logic_h}}

and the RTOS hook file only forwards to them:

{{run rtos_hooks}}

`examples/ref_waveform/user/MacScheduler/MacScheduler_logic.h` and
`examples/sca_showcase/user/Modem/Modem_logic.h` are complete examples. Larger shared code can go into
further `.c` files in `user/<Component>/`: the build compiles every `.c` file there into the component,
except `test_*.c` (tests) and the files of other implementations (those that define
`<Component>_on_initialize`).

### 4.2 Rules for hooks

- Do not allocate. Keep state in your state struct with fixed sizes.
- Do not block or sleep. Return quickly; use a timer for periodic work.
- Do not keep the `msg` pointer after the hook returns.
- Check the result of `loan`, `commit` and `send`. `WF_FULL` means the receiver's queue is full.
- Everything that runs in one execution context is serialised, so the state of a component whose ports
  and timers share a context needs no lock.
- A component can be stopped on its own while the rest runs (SCA `Resource::stop`,
  `wf_app_component_stop`). `on_stop` is then called after its running handlers and timer hooks have
  returned, and none of them is called again until it is started; messages that arrive in between are
  dropped and counted (`refused_while_stopped` in the run report). If `on_stop` returns an error the
  component stays started and keeps working. `wf run OUT --cycle-component <instance>` tries this on the
  running deployment. Messages sent to a stopped component are lost unless the sender retries, so a
  waveform whose logic counts every message fails such a run. On the reference waveform the `mac`
  cycles correctly (the `component test` line passes), but `AppSource` does not send again what `mac`
  dropped while it was stopped, so the run fails with exit code {{exit cycle}}:

{{run cycle skip=connection\sc_|scheduling cut=200}}

The SCA showcase of section 6.1 passes, because its modem sends a frame again until it comes back; the
`component test` line counts the rounds and the calls kept out while the radio was stopped:

{{run cycle_radio skip=connection\sc_|scheduling cut=200}}

Whether `to_phy` is a function call, a queue to another thread, a shared-memory ring to the RTOS or an
AXI stream to the FPGA is decided by the deployment, not by your code.

When a change would put two handlers that share state on different contexts, the analysers flag it
(rule A-CODE-11). In the Studio such a proposal shows the shared state and is applied only after you
tick "I have made this state safe or accept the risk"; see [section 12](#12-optional-checks-and-the-agent-layer).

### 4.3 C++ components with std::pmr

A component can also be a C++ class whose standard containers live on a static arena instead of the
heap. Set this on the implementation:

```
"language": "cpp", "cpp_api": "class", "memory": {"pmr_bytes": 16384, "pmr_resource": "pool"}
```

`pmr_resource` is `pool` (freed blocks are reused) or `monotonic`. `wf generate` writes a base class
`wf_gen::<Component>_base` in `gen/components/<Component>/<Component>.hpp` and, once, your class in
`user/<Component>/<Component>_<impl>.cpp`, which ends with `<COMPONENT>_COMPONENT(<YourClass>);`.

- One object per instance is built at initialise and destroyed at release, without heap.
- `mr()` is a `std::pmr::memory_resource` over a static buffer of `pmr_bytes`. Give it to every
  container and reserve the capacity in `on_initialize`.
- A plain `std::vector`, `std::string` or `new` uses the global heap; `wf test --strict` counts it as a
  heap violation after start-up. A pmr container without a resource is refused.
- C++ is compiled without exceptions and RTTI. An exhausted arena logs the instance and aborts.

In the Studio, the implementation card of a C++ implementation has the C++ API (`hooks` or `class`), the
arena size and the resource, and shows the static memory each instance takes:

![The component editor of the C++ component Stats: a 16384-byte pool arena on Linux, an 8192-byte monotonic arena on the RTOS](images/studio-28-pmr-cpp-editor.png)

`examples/cpp_pmr_demo` has a `Sensor` written in C and a `Stats` class that keeps a sliding window in a
`std::pmr::vector`, computes the median and the mean and writes a label into a `std::pmr::string`. Its
logic, shared by the Linux and the RTOS class:

{{run pmr_logic}}

On Linux:

{{run gen_pmr skip=^0\serror}}

{{run test_pmr cut=200}}

`test_Stats` is a C++ test (`user/Stats/test_Stats.cpp`); it also checks that the handler allocates
nothing. The property `heap_probe` makes `Stats` copy its window into a plain `std::vector` on purpose. The heap guard counts every such allocation
({{text pmr_probe_violations}} here) and the run fails with exit code {{exit pmr_probe}}:

{{run pmr_probe skip=scheduling|connection\sc_ cut=200}}

With `host_split`, `Stats` runs on the FreeRTOS simulator, on its 8192-byte monotonic arena. (The
`zcu102_r5` deployment of the example is a Cortex-R5 cross-compile check only; on a target there is no
heap guard.)

{{run gen_pmr_split skip=^0\serror}}

{{run test_pmr_split cut=200}}

## 5. Test

Each component gets a generated test that checks what can be checked without knowing your logic:
lifecycle order, property configure and query, read-only properties, every input port accepting the
smallest and largest message, codec round trips and, in a strict build, no allocator use.

Your own tests go in `user/<Component>/test_<Component>.c` and use the generated harness: inject a
message on an input port, fire a timer at a chosen time, read what the component sent on each output
port, get and set properties. No threads are involved, so the tests are deterministic.

```
wf test out/host_linux --strict          # component tests, then the system run
wf test out/host_linux --strict --json   # the same as a machine-readable report
```

{{run test_linux}}

The JSON report starts like this:

{{run test_linux_json head=24}}

## 6. The SCA output

With `"standard": {"name": "sca", "version": "4.1", "profile": "lightweight"}` in the model, `gen/sca/`
contains:

| Files | Content |
|---|---|
| `<Component>.spd.xml`, `.scd.xml`, `.prf.xml` | Software package, software component and properties descriptors |
| `<Model>.sad.xml` | Software assembly descriptor: instances, connections, assembly controller |
| `*.dcd.xml` | Device configuration descriptors for device components |
| `idl/CF_base.idl`, `idl/<Interface>.idl` | The SCA base application interfaces and your port interfaces as IDL |
| `include/CF/` | The base interfaces as C++ abstract classes, without heap or exceptions |
| `components/<Component>/<Component>_sca.hpp/.cpp` | An adapter per component that implements LifeCycle, ControllableInterface, PropertySet, TestableInterface, PortAccessor and ComponentIdentifier on top of the generated component |
| `sca_mapping.md`, `traceability.csv` | How the model maps to SCA, and a traceability matrix to fill for an assessment |

{{run sca_files}}

This output is SCA 4.1-aligned. The descriptors are checked against a third-party copy of the SCA 4.1
DTDs and CF IDL (fetched by `third_party/fetch_sca41_reference.sh`; it is not the official JTNC
distribution), and nothing here is a statement of compliance. `gen/sca/README.md` lists the known limits.

{{run fetch_sca}}

The script fetches once; the SCA tests then validate every descriptor.

![How the model maps to SCA](images/diagram-06-sca-mapping.png)

### 6.1 The SCA showcase

`examples/sca_showcase` is a three-component waveform written to exercise the SCA features:
`RadioDevice` (a device with allocation properties), `Modem` and `Controller`; the three interface styles
`push`, `request_reply` and `operations`; and string, struct and sequence properties with kinds
(configure, query, allocation, test, ...). It has two deployments, `host_linux` (one process) and
`host_split` (two processes).

{{run gen_showcase}}

{{run build_showcase}}

{{run test_showcase cut=220}}

### 6.2 sca_demo: the SCA sequence in the running program

For a deployment with one Linux process, `wf build` also builds `sca_demo` from `gen/sca/framework`. It
links the static core-framework facade (domain manager, device manager, application factory) into the
same process as the waveform and runs the SCA sequence through it: the device manager registers the
devices, the domain manager installs the application, `ApplicationFactory::create`, configure, start,
traffic with counters read through `query`, disconnect and reconnect of a connection, stop,
`releaseObject`, uninstall. Before the application starts, it also takes every component of the process
from the generated SCA assembly and calls it through its CF interfaces (`<Component>_Resource` or
`_Device`): `identifier`, `query` of every property, `configure`, `runTest`, and, on one component that is
not the assembly controller, `start`/`stop`/`start` and `disconnectPorts`/`connectUsesPorts`. The facade
itself still calls the C runtime directly; `gen/sca/framework/README.md` says exactly what is linked and
called. On the showcase that is {{text sca_demo_steps}} steps. The CORBA server below exposes the same
adapters over IIOP.

```
out/showcase/build/sca/framework/sca_demo                 # every step, then SCA_DEMO_RESULT
out/showcase/build/sca/framework/sca_demo --quiet         # steps only
```

{{term sca_demo_quiet head=26 tail=4 cut=110 | sca_demo --quiet: the SCA sequence through the core-framework facade (shortened)}}

The full run, with its result line:

{{run sca_demo head=6 tail=8 cut=200}}

The program exits 0 when every step passed. `gen/sca/framework/README.md` lists the options, including a
failure path where `create()` rolls back.

### 6.3 Over CORBA

The `sca_corba` backend (on by default) generates a server that exposes the same components as CORBA
objects and a client that runs the life cycle over IIOP. It needs omniORB 4.3 (`omniidl`, `omniORB4`,
`omniDynamic4`).

{{run corba_cmake tail=3}}

{{run corba_build tail=3}}

```
out/showcase/build-corba/scashowcase_corba_server --ior-file /tmp/ScaShowcase.ior &     # waits
out/showcase/build-corba/sca_corba_client --ior-file /tmp/ScaShowcase.ior --expect modem.frames_ok=400
```

The client prints one line per step and `RESULT ok`:

{{term corba_client cut=118 | sca_corba_client: the SCA life cycle over IIOP, RESULT ok}}

It then ends the server, which prints its own `WF_RESULT` line:

{{out corba_server cut=200}}

`gen/sca_corba/README.md` has the other scenarios and the naming-service variant.

### 6.4 Two CPU domains under one core framework

The showcase's `host_split` deployment puts the `Modem` on the RTOS (FreeRTOS tasks in a second process)
and keeps the radio and the controller in the Linux process. The same core framework drives both:

- The RTOS process runs with `--control` and waits for the framework. The framework attaches over a
  control link, a request/reply channel in the style of RPMsg, which on the host is a pair of
  shared-memory rings.
- One `RemoteResource` proxy per remote component stands in for it. `ApplicationFactory.create`
  initialises the remote component, configures it with the assembly's values and connects the
  connections that cross the two processes.
- One `ApplicationManager.start` starts the components of both processes in start order; `stop` and
  `releaseObject` stop and release them all. Each process's DeviceManager registers with the
  DomainManager it finds through its DCD.

This is a host simulation. On the ZCU102 the same messages would go over RPMsg/OpenAMP, which needs the
hardware and is not generated.

{{run gen_showcase_split tail=1}}

{{run test_showcase_split cut=200}}

`sca_split_demo` shows the steps one by one. Start the RTOS process first, under the same `WF_RUN_ID`
(any id; both processes must use the same one):

```
WF_RUN_ID=<id> out/showcase_split/build/wf_rpu_main --control &      # waits for the framework
WF_RUN_ID=<id> out/showcase_split/build/sca/framework/sca_split_demo
```

The run below used an id unique to this build. The demo takes {{text split_demo_steps}} steps, including configure and
query of a property of the remote `modem`, run-time connection requests across the two processes (refused:
between processes the data path is the SAD's) and the traffic counted over the link:

{{term split_demo | sca_split_demo: one core framework drives the Linux and the RTOS process}}

When the demo has released the application, the RTOS process ends and prints its own result:

{{run split_rpu cut=200}}

`wf run --sca` runs the whole deployment the same way, without the demo steps: the Linux process runs
as `wf_apu_main_sca` under the facade and the report says so (`under SCA`):

{{run run_showcase_split_sca skip=connection\sc_|scheduling cut=200}}

Limits: execute and factory parameters, and non-scalar configure properties, are not sent to a remote
component at create; the remote image is built with the same values. A new connection between the two
processes is refused at run time.

### 6.5 The framework services in sca_demo

The facade in `gen/sca/framework` provides the framework services below. Each is static: fixed tables,
no heap, usable after the freeze point. `sca_demo` (section 6.2) exercises every one; the excerpts
below are the steps of a real run whose title matches, each with its detail lines (`awk` keeps a
numbered step line when it matches and the indented lines that follow it).
`gen/sca/framework/README.md` gives the limits.

**Deployment options (SCA75, SCA226, SCA287, SCA288).** The SPD of a component carries the `stacksize`
and `priority` of its execution contexts. `ApplicationFactory::create` passes them as execute options
before any thread starts; devices get them as `STACK_SIZE` and `PRIORITY` qualifiers of the
DeviceManager's `createComponent`. Values outside the model's limits (priority 0 to 99, stack 1024 to
16777216 bytes) are refused. `ExecutableDevice::execute` checks the options first and then refuses
with `EXECUTE_FAIL`, because a static image has no program to start. Once the threads run, the values
cannot change:

{{run fw_exec cut=200}}

**Device capacity `wf.users`.** A device's built-in capacity `wf.users` and its allocated part
`wf.users.allocated` are read with `query` and refused by `configure`; `create()` refuses an
application that asks for more than the device has, before it allocates anything. On the reference
waveform's `phy` device:

{{run fw_users cut=200}}

**Struct and sequence factory parameters.** A property of kind `factoryparam` is written into the DCD
as `componentfactoryproperties` of the component's `componentfactoryref` (a struct as `structref`, a
sequence as `simplesequenceref`), and the DeviceManager passes it to the platform component factory as
a qualifier. The factory checks it member by member and element by element against the value the image
was built with. None of the examples declares one, so this run uses a copy of the showcase,
`my_factory/`, whose `RadioDevice` gets two:

```json
{ "id": "cal", "type": "struct", "access": "readonly", "kinds": ["factoryparam"],
  "fields": [ { "id": "gain", "type": "u8", "default": 3 },
              { "id": "mode", "type": "string", "max_length": 4, "default": "AUTO" } ] },
{ "id": "hops", "type": "sequence", "elem": "u16", "max_count": 3, "default": [5, 6],
  "access": "readonly", "kinds": ["factoryparam"], "range": { "min": 1, "max": 9 } }
```

{{run fw_factory_gen tail=1}}

{{run fw_factory_build tail=1}}

{{run fw_factory_dcd}}

{{run fw_factory cut=200}}

A sequence of structs (`structsequenceref`) is not written: the model has no such property type.

**Event channels and the log service.** Every process has the channels `IDM_Channel` and `ODM_Channel`
and a log service, a ring of 128 records. State changes are published as `StateChangeEventType` on
`IDM_Channel`; `create()`, `releaseObject()` and the installation publish `ComponentChangeEventType`
on `ODM_Channel` and write log records. A producer's `PRODUCER_LOG_LEVEL` chooses which levels are
kept; kept records of level 1 to 9 are also printed with a monotonic time stamp (the line that starts
with a time in seconds below). An `event` connection of the model can name an event channel of its own;
section 10.3 shows one.

{{run fw_events cut=200}}

**FileManager.** `DomainManager::fileMgr()` mounts `/domain`, a read-only file system over the
deployment's own descriptors compiled into the program, and each DeviceManager's directory. Names
follow the SCA limits (absolute paths up to 1024 characters, names up to 40); `.` and `..` are invalid
and symbolic links are never followed; at most 8 files are open per file system.

{{run fw_files cut=200}}

**Time service.** `wf_sca/TimeService.hpp` answers TS-3004-style queries over the runtime's timebases
(section 10.5): terminal time, TAI and UTC once a reference has been provided, and specific times:

{{run fw_time cut=200}}

Over CORBA, the application server publishes `fileManager`, `eventChannelRegistry` and `logConsumer`
next to `application`. Limits of the event service there: push model only, no typed channels, channels
cannot be created or destroyed at run time; the log over CORBA is a WaveForge interface, not CosLwLog.

## 7. Make your own waveform in the Studio

Start from an empty folder. Name a model file that does not exist yet:

```
mkdir my_waveform && cd my_waveform
wf studio model.json
```

`wf studio` serves the Studio on `http://127.0.0.1:8765/` (loopback only) and opens your browser. Here it
was started with `--no-browser --port 0` (any free port) and stopped with Ctrl+C after 4 seconds:

{{run studio}}

### 7.1 Pick a template

The Studio opens the template gallery: a Linux + RTOS + FPGA radio, a Linux chain, a dual-link router, a
Linux + FPGA accelerator, the SCA showcase and the transceiver bursts at absolute times (section 10). Pick one and the Studio writes `model.json` and, next to it,
a `user/` directory with the logic of the template's components, so the first Generate, Build and Run
work before you change anything.

![The template gallery of an empty folder; "Create model" on the Linux + RTOS + FPGA radio](images/studio-01-template-gallery.png)

The new model opens on the canvas with 0 errors:

![The canvas after Create model: three instances and four connections](images/studio-02-canvas.png)

The window has five areas:

![The areas of the Studio: the workflow bar, the palette and Types tab, the canvas, the Inspector, and the bottom panel with diagnostics, output, code and files](images/studio-03-layout.png)

### 7.2 Messages and interfaces (Types tab)

Define messages and interfaces in the **Types** tab. **Add message** adds a message with its fields:

![Types tab: two new messages](images/studio-04-types-messages.png)

An interface is `push` (one message one way), `request/reply` (a request and its reply) or `operations`
(named operations, each a request with an optional reply). Choose the style in the interface's picker;
a request/reply interface then asks for the request and the reply message:

![A push interface and a request/reply interface](images/studio-05-types-push-rr.png)

An `operations` interface lists its operations; **Add operation** adds one:

![An operations interface with two named operations](images/studio-06-types-operations.png)

### 7.3 Create a component

In the **Components** tab, **New component** opens the component editor:

![New component in the Components tab](images/studio-07-new-component.png)

Give it a name, a kind and its ports. Each port has a direction (`provides` for an input, `uses` for an
output) and an interface:

![Component editor: name and ports](images/studio-08-component-ports.png)

A property is a scalar, a `string` (max length), a `struct` (fields) or a `sequence` (element type, max
count), with optional kinds (configure, query, allocation, execparam, factoryparam, test, event), units
and range. Below, the first property is a `u32` with the kinds configure, query and allocation, units
`Hz` and the range 1 to 1000; the others are a string, a struct and a sequence:

![Component editor: properties with kinds, units, range, string, struct and sequence](images/studio-09-component-properties.png)

Each implementation (one per target kind) has its threads (contexts), timers and which thread handles
each input port. A request/reply or operations port has one handler per operation
(`<port>_<operation>` where it is served, `<port>_<operation>_reply` where it is called), each with its
own context picker. The compiler checks the definition as you type; "accepts this definition" means it
can be applied:

![Component editor: one handler per served operation, and the compiler's check](images/studio-10-component-handlers.png)

A second component, `Client`, uses the same two interfaces (ports with direction `uses`).

### 7.4 Place and link the instances

Drag components from the palette onto the canvas:

![Client and Server dragged onto the canvas](images/studio-11-dragged.png)

Until their ports are connected, the **Diagnostics** panel lists what is open. Each row has a severity,
a rule id, where it is and the message; the counters at the top are errors, warnings and notes:

![The diagnostics panel before the new blocks are linked](images/studio-12-diagnostics.png)

Connect an output port to an input port by dragging from one handle to the other. A request/reply or
operations link is drawn with its style; the diagnostics go back to 0 errors:

![Client linked to Server: a request/reply link and an operations link](images/studio-13-linked.png)

### 7.5 Set instance values in the Inspector

Select a block to set its property values for that instance; values are checked against type and range
as you type. Here 5000 is outside the range 1 to 1000 of the first property, and the Inspector says so
({{text range_error}}); a struct is edited field by field and a sequence as a comma-separated list:

![The Inspector: a range error, a string, a struct and a sequence value](images/studio-14-inspector.png)

Press Escape to discard a value that is not accepted, then **Save**.

### 7.6 Deployment: placement and transports

In the **Deployment** tab pick a board, place each instance and choose transports. Choose the deployment
in the toolbar; the placement table says where each instance runs:

![Deployment tab: the placement of each instance (host_split: the MAC on the RTOS)](images/studio-15-deployment-placement.png)

Each connection gets a transport; **Options** shows the settings of one:

![Deployment tab: a transport per connection](images/studio-16-deployment-transports.png)

### 7.7 Generate, Build, Test and Run

Fix what the diagnostics panel reports, then Generate, Build, Test and Run, one by one or with **Run all**.
A run lasts 3000 ms unless you change "run for"; "heap guard" makes the build strict.

![The workflow bar: Generate, Build, Test, Run and Run all](images/studio-18-workflow-buttons.png)

**Test** runs `wf test` and shows its verdict in the **Output** panel ({{text test_verdict}}):

![Output panel: the wf test verdict](images/studio-19-test-output.png)

After **Run**, each link shows what was sent and delivered ({{text counters_app_mac}} on `c_app_mac`),
and the request/reply and operations links of the new blocks show their calls:

![Run results on the canvas](images/studio-20-run-results.png)

The **Files** panel lists the generated tree and your user files, and opens any of them:

![The Files panel](images/studio-22-files-panel.png)

### 7.8 A board deployment: Run is disabled

Run and Test are disabled for a deployment on a target board: the Studio cross-builds for it but nothing
runs on a board from here. The button says why ("{{text board_run_title}}"):

![zcu102 selected: Run and Test disabled, the board is illustrative](images/studio-17-board-cannot-run.png)

### 7.9 The SCA showcase template

The same gallery creates the SCA showcase:

![The SCA showcase in the template gallery](images/studio-23-gallery-showcase.png)

Its Modem has a struct property (`framing`) and a sequence property (`hop_set`) with values set on the
instance:

![The showcase: struct and sequence values in the Inspector](images/studio-24-showcase-inspector.png)

**Run all** generates, builds, tests and runs it; the request/reply and operations links carry calls and
replies ({{text showcase_verdict}}):

![The showcase after Run all](images/studio-25-showcase-run.png)

`docs/review/assets/studio/` has more screenshots of this walk, taken by
`tests/studio/test_studio_walkthrough.py`.

## 8. Make your own waveform by hand

The model is one JSON file. Start from `examples/ref_waveform/model.json` or a file of
`library/templates/`; the schema is `schemas/model.schema.json`. Check it with `wf validate`, which
checks every deployment unless you name one. Each diagnostic has a rule id, the path of the element and
a hint; see [Troubleshooting](#15-troubleshooting) for real examples.

`wf plan` prints what a deployment resolves to (the IR that build, run and test read):

{{run plan head=14}}

### 8.1 Changing a model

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

An example, on a copy of the reference waveform in `my_change/`: add a timer `stats` to the `linux_c`
implementation of `MacScheduler`:

```json
"timers": [
  { "id": "slot",  "period_us": 500,    "overrun": "coalesce", "context": "sched" },
  { "id": "stats", "period_us": 100000, "overrun": "coalesce", "context": "sched" }
]
```

`wf generate` writes the new plumbing and already says which hook is missing:

{{run t_hook_gen}}

`wf build` stops before compiling and names the missing hook and the file with its template text
(exit code {{exit t_hook_build}}):

{{run t_hook_build}}

Add the hook to your file (here an empty one) and build again:

{{run t_hook_fix}}

{{run t_hook_rebuild}}

## 9. Move parts to the RTOS, bare metal and the FPGA

Your logic does not change. Add or choose a deployment that places instances elsewhere. A component placed
on a target kind for the first time needs a hook file for that implementation: `wf generate` creates it
from the template and names it ("new user template"); it includes `<Component>_logic.h`, so with the logic
there (section 4.1) the new file only forwards the hooks.

### 9.1 The RTOS

`host_split`: the MAC runs as FreeRTOS tasks in a second process.

{{run gen_split}}

{{run test_split}}

### 9.2 The FPGA

`host_full`: the PHY runs as RTL in Verilator in a third process.

{{run gen_full}}

{{run test_full}}

A component needs an implementation for the target kind it is placed on: `MacScheduler` has `linux_c` and
`rtos_c`; `PhyLoopback` has `linux_c` and `fpga_sv`. For an FPGA implementation you write
`user/<Component>/<Component>_core.sv`; the tool generates the AXI4-Lite register block, the AXI4-Stream
ports and the wrapper around it.

![Runtime blocks: contexts, queues, transports and the lifecycle in each domain](images/diagram-04-runtime-blocks.png)

All of this runs in Verilator on the host. Nothing here has been synthesised, timed or run on an FPGA.

### 9.3 Bare metal

A domain of kind `baremetal` (os `none`) runs its components without an operating system: one core,
one stack, no threads. Each execution context becomes a cooperative run-to-completion task of one
superloop. The loop runs the highest-priority task that has a due timer or a queued event, one bounded
step at a time, and otherwise idles until the next timer. Give the implementation
`"target_kind": "baremetal"` and place it on such a domain.

`examples/ref_waveform/baremetal` is the reference waveform with `MacScheduler` as `baremetal_c`. Its
deployment `host_baremetal` keeps the application and the PHY in Linux and puts the MAC on the
bare-metal domain `rpu_bm` of the board `host_sim_baremetal`, linked over shared-memory rings. In the
Studio the MAC carries the "Bare metal" badge, the placement table puts it on `rpu_bm`, and the
diagnostics panel shows note `I-BM-01` about the shared stack:

![The bare-metal deployment in the Studio: the MAC on the bare-metal domain rpu_bm, its placement, and note I-BM-01](images/studio-29-baremetal-deployment.png)

This is a host simulation: on the host, the bare-metal executive (`runtime/platform/baremetal`) runs as a
process, with a POSIX clock as its tick source. `wf generate` already prints the note:

{{run gen_bm}}

{{run test_bm cut=200}}

The generated README says what a context is on this domain:

{{run bm_readme}}

`host_baremetal_full` also puts the PHY on the Verilated FPGA model, so three processes run: Linux, the
bare-metal executive and the RTL:

{{run gen_bm_full tail=1}}

{{run test_bm_full cut=200}}

Rules the compiler applies to a bare-metal process:

- Handlers must not wait. One context per process may be marked `"blocking": true` if it must (E-BM-01).
- An affinity across cores is refused (E-BM-02).
- The `unix_socket` and `rpmsg` transports are refused (E-BM-03); use `shm_ring`, or `axi_*` towards the
  FPGA.
- More contexts than the 64-slot task table are refused (E-BM-04).
- All contexts share one stack, so size it for the deepest handler (note I-BM-01).

For `zcu102_baremetal`, `wf build` only compiles the R5 sources with `arm-none-eabi-gcc -mcpu=cortex-r5`
as a check; a board support package would override the weak port functions of `runtime/platform/baremetal`
(tick timer, interrupts, idle, console). Nothing has run on an R5.

## 10. Transceiver and time service

WaveForge has a transceiver component and a time service whose design follows the WInnForum
Transceiver Facility (TS-0008) and Time Service Facility (TS-3004): they are TS-0008-aligned and
TS-3004-aligned. They use WaveForge's own names; no WInnForum interface is generated, and nothing here
has been assessed against either specification. Every run below is a host simulation: the transceiver is a digital loopback and
drives no RF hardware, and no PPS, GNSS or PTP source is used.

### 10.1 The transceiver loopback

The library component `Transceiver` is a transceiver device. It takes sample blocks stamped with a
burst id, the index of the first sample and a time; it starts bursts now, after the previous burst or
at an absolute transceiver time; it has tuning presets, gain lock, radio silence, reset and time access;
and it reports time-stamped events and errors (late start, underflow, overflow, overlap, late tuning).
A transmitted block comes back on `rx0`, stamped with its air time plus `loopback_delay_ns`; a request
to start earlier than now plus `min_lead_time_ns` is refused and reported.

`examples/transceiver_loopback` (Studio template "Transceiver bursts at absolute times") has an
application that sends bursts at absolute times and checks every stamp and every error report:

{{run gen_xcvr tail=1}}

{{run test_xcvr cut=200}}

The application's own verdict, from the log of the run:

{{run xcvr_app cut=200}}

### 10.2 Receive packet length at run time

`rx_packets.set_length` (1 to 256 samples, default 256) sets how a received block is cut on `rx0`, from
the next block on. A block of 256 samples at length 100 comes back as packets of 100, 100 and 56
samples, each with its own `first_sample` and `time_ns`; flag 8 marks the last packet of a block, and
I/Q pairs after `count` are zero. Other lengths are refused (status -1, error 8) and the length in force
stays; the read-only property `rx_packet_length` shows it. The example application sends
`set_length(100)`, which is accepted, and `set_length(0)`, which is refused, then checks every packet of
a 512-sample burst (`packets_ok`). The values after a run:

{{run xcvr_props}}

Limits: a new length applies from the next released block, where TS-0008 §3.1.10 applies it to receive
bursts created afterwards; one length serves every receive channel; the maximum is the block size (256
samples), fixed by the message range rather than by a capability property.

### 10.3 Events through an SCA event channel

The example's connection `c_events` names the SCA event channel `XcvrEventChannel`. The SAD carries
the consumer half (the application) and the DCD the supplier half (the transceiver). `create()` makes
the channel connections and creates the channel, and `releaseObject()` breaks them. In the example's
`sca_demo`:

{{run xcvr_channel cut=200}}

Limit: the facade makes and breaks the channel connection read from the SAD and the DCD, and a push
through the channel reaches the application's consumer, but the transceiver's `XcvrEvent` messages
still travel on the generated `c_events` transport (a local queue here, shared memory or AXI-Stream in
other deployments), not through the channel.

### 10.4 The transceiver as RTL and the PL time

In `host_fpga` the transceiver's `fpga_sv` implementation runs as RTL in Verilator and behaves as the C
implementation; a differential testbench checks this. Its control operations go through the command
mailbox of its register block. An FPGA implementation that declares
`"fpga_time": {"input": true, "stamp_ports": [...]}` gets the PL time counter as `time_ns[63:0]`, and its
listed master streams carry the time of each packet's first beat on TUSER.

{{run gen_xcvr_fpga tail=1}}

{{run test_xcvr_fpga cut=200}}

In the Verilated simulation the counter follows the platform terminal time; the `WF_RESULT` line of the
RTL process says so:

{{run xcvr_pl_time}}

Software reads the counter through `gen/fpga/include/wf_pl_time_regs.h`, each 64-bit value LO then HI.
Not synthesised or timed; no electrical strobe or PPS input; the PL clock-domain crossing of the counter
and reading it from the A53 and R5 need the board.

### 10.5 The time service

The runtime keeps several timebases: the domain's monotonic clock, terminal time (monotonic, never
stepped), TAI and UTC from one system-time estimate, 16 application-specific times and 16 transceiver
times.

- `wf_time_now(tb, &t)` reads a timebase with its uncertainty; `wf_time_convert` maps an instant from
  one timebase to another.
- `wf_time_provide` gives TAI, UTC or a specific time a reference. Until it has one, a timebase reads as
  unknown (`WF_UNAVAILABLE`).
- A timer can fire once (`"mode": "oneshot"`) or be armed at an absolute time with the generated
  `<Comp>_<timer>_start_at(self, &t)`.
- `"time": {"shared": true}` in a host deployment gives its processes one time table.

`sca_demo` exercises the TS-3004-style queries of `wf_sca/TimeService.hpp` (section 6.5, "Time
service"). Limits: no PPS, GNSS, PTP or NTP source; no PS–PL or APU–RPU time synchronisation; the shared
time table is host shared memory.

### 10.6 Stream interfaces

An interface can be a one-way sample stream:

```
{"id": "RxIq", "version": "1.0.0", "style": "stream", "sample_type": "ci16", "block_samples": 256, "rate_hz": 1.92e6}
```

WaveForge generates the message `<interface>Block` (here `RxIqBlock`) with the fields `channel`, `flags`,
`burst_id`, `block_seq`, `first_sample`, `time_ns`, `count` (1 to N) and `iq` (2N values), and the
interface becomes a push interface of that message. On a transceiver port, `rate_hz` is checked against
the board's RF front end (E-XCVR-01). The block size is fixed when the model is built; `count` says how
much of each block is used. In the Studio, pick the style `stream` in the Types tab, then set the sample
type, block size and rate; the link on the canvas shows them. The picture is the stream test model of
the repository (`tests/native/fixtures/stream/model.json`):

![A stream interface in the Types tab (samples, block, rate, the generated block message) and the stream link on the canvas](images/studio-30-stream-interface.png)

## 11. Target a board

{{run pack_list}}

{{run pack_show head=24}}

{{run gen_zcu102}}

`wf build` cross-compiles; nothing is run:

{{run build_zcu102}}

To add a board, see [board-packs.md](../board-packs.md). A board pack is a JSON file; the compiler and
runtime do not change.

## 12. Optional checks and the agent layer

```
wf agent check examples/ref_waveform/model.json --deployment zcu102   # deterministic analysers
wf agent rules                                                        # what they check
wf mcp examples/ref_waveform/model.json                               # tools for an MCP client
```

{{run agent_check cut=200}}

{{run agent_rules head=8}}

`wf mcp` serves the tools on stdio to an MCP client. Sent an `initialize` request, it answers with what it
serves:

{{run mcp cut=300}}

The analysers need no language model. The assistant (`wf agent ask`) is off unless you configure a
provider; it can propose changes but cannot apply them. You apply a proposal with
`wf agent apply MODEL ID --approve` or in the Studio's **Proposals** panel. A proposal that would put
callbacks that share user state on different contexts shows that state (rule A-CODE-11), and **Apply**
stays disabled until you tick "I have made this state safe or accept the risk":

![A proposal that needs the shared-state acknowledgement: Apply is disabled](images/studio-26-proposal-shared-state.png)

![After the tick-box: Apply is enabled](images/studio-27-proposal-acknowledged.png)

![The agent layer: what it may read, propose and never do](images/diagram-07-agent-security.png)

## 13. Command reference

| Command | Purpose |
|---|---|
| `wf validate MODEL [--deployment D]` | Check a model |
| `wf deployments MODEL`, `wf packs` | List deployments and board packs |
| `wf plan MODEL --deployment D` | Print the resolved plan |
| `wf generate MODEL --deployment D --out OUT [--backends a,b] [--user-dir U] [--force]` | Generate |
| `wf build OUT [--strict]` | Build; `--strict` links the heap guard |
| `wf run OUT [--duration-ms N] [--set inst.prop=value] [--json]` | Run all processes of a host deployment |
| `wf run OUT --sca` | Run it under the SCA core-framework facade (section 6.4) |
| `wf run OUT --cycle-component INST`, `--cycle-connection CONN` | Stop and start one component, or disconnect and connect one connection, under traffic |
| `wf test OUT [--strict] [--json]` | Build, component tests, system run |
| `wf studio MODEL` | The canvas |
| `wf pack ...` | Board packs |
| `wf library ...`, `wf migrate MODEL` | Versioned library components; upgrade an older model |
| `wf agent ...`, `wf mcp MODEL` | Analysers, assistant, MCP server |

`wf packs`:

{{run packs}}

`wf run` with a property value set for one run:

{{run run_set}}

### 13.1 Exit codes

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

## 14. Stopping a run

Ctrl+C during `wf run` or `wf test` stops every process of the deployment in order (stop, then release),
removes the shared-memory objects and exits with 130. A second Ctrl+C cuts the wait short: a process that
has not finished its stop is then ended without clean-up.

Below, `timeout` sends the Ctrl+C (SIGINT) after 1.5 s to a run that would otherwise last much longer;
`wf run` prints a partial report and exits with {{exit ctrl_c}}:

{{run ctrl_c skip=connection\sc_|scheduling cut=200}}

## 15. Troubleshooting

Real messages, with what to do about each.

**`wf validate` reports `E-SCHEMA-01`.** The model does not match `schemas/model.schema.json`. Each line
gives the JSON path of the element and what is allowed. Below, a port direction `inbound` (allowed:
`provides`, `uses`) and a property type `uint32` (allowed: `u32`, ...); `wf validate` exits with
{{exit t_schema}}:

{{run t_schema}}

**An unknown deployment.** The hint lists the deployments of the model (exit code {{exit t_unknown_deploy}}):

{{run t_unknown_deploy}}

**`wf generate` stops with "generation conflict" (exit code 4).** A generated file was edited by hand since
the last generation. Move the change into your user files, or discard it with `--force`:

{{run t_edit_change}}

{{run t_edit}}

{{run t_edit_force}}

**`wf build` stops with "hook(s) the model now requires are missing" (exit code 6).** The model gained a
port, timer or operation; copy the template text named in the message into your file. See
[section 8.1](#81-changing-a-model) for the whole example.

**`wf build` or `wf test` fails with exit code 6.** A compile or link error in your user code or in the
generated code. Below, a line that is not C was appended to the hook file of section 8.1; `wf build`
exits with {{exit t_compile}} and says where to look:

{{run t_compile_break}}

{{run t_compile cut=200}}

**Exit code 3.** A tool, tool chain or capability is missing or nothing could be judged; the message names
what is missing. (Every tool was installed while this guide was built, so no example is shown.)

**The Studio shows Run and Test disabled.** The selected deployment is on a target board; pick a
`host_sim` deployment ([section 7.8](#78-a-board-deployment-run-is-disabled)).

**The `scheduling` line of a run report.** The threads did not get the real-time priority or affinity the
model asks for, because `WF_RT_SCHED` is not set or the user may not use real-time scheduling. The run is
still valid; timing is then informational.

---

*Built by `scripts/make_illustrated_guide.sh` on {{generated_at}} with `{{text version}}`.
{{text command_count}} commands were run; {{text image_count}} pictures.*
