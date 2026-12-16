---
product: WaveForge
title: User Guide
author: Prateek Mohan Garg
---

# WaveForge User Guide

**Product:** WaveForge · **Author:** Prateek Mohan Garg

This is the illustrated edition of [the user guide](../user-guide.md). It takes you from an empty folder
to a running waveform on Linux, then shows how to move parts of it to the RTOS and the FPGA, how to
build a waveform of your own in the Studio, and what to do when something stops you.

Every command in this guide was run while the guide was built, by `scripts/make_illustrated_guide.sh`
(except the clone and install commands of section 1, which set up the checkout the build ran in), and the
output under each command is the real output of that run (2026-12-16 18:58 UTC, `wf 0.2.0`),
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

```
$ wf --version
wf 0.2.0
```

`wf` finds the runtime, schemas, board packs and templates in the checkout it was installed from, so an
editable install (`-e`) needs nothing else. If you install a copy instead (no `-e`), or run `wf` from
another checkout, point it at the checkout with `WF_HOME`:

```
export WF_HOME=/path/to/wave_forge
```

For the simulated RTOS domain, fetch the FreeRTOS kernel once. The script is safe to run again:

```
$ third_party/fetch_freertos.sh
FreeRTOS-Kernel V11.2.0 already present in ~/wave_forge/third_party/freertos
```

## 2. The five-minute tour

Six commands take the reference waveform (an application source, a MAC scheduler and a PHY loopback)
from the model to a tested program:

```
$ wf validate examples/ref_waveform/model.json
$ wf deployments examples/ref_waveform/model.json
$ wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux
$ wf build out/host_linux --strict
$ wf run out/host_linux
$ wf test out/host_linux --strict
```

### 2.1 Check the model

`wf validate` checks the model and every deployment in it. Notes (`INFO`) are not errors: here they say
that the board deployment `zcu102` is illustrative.

```
$ wf validate examples/ref_waveform/model.json
INFO    I-QUAL-01  /deployments/3/bindings/0: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/1: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/2: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/3: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-02  /deployments/3: board pack 'zcu102' is illustrative: it has not been run on hardware
0 error(s), 0 warning(s), 5 note(s)
```

### 2.2 List the deployments

```
$ wf deployments examples/ref_waveform/model.json
host_linux       board=host_sim   Everything in one Linux process: four threads, in-process queues.
host_split       board=host_sim   Application and PHY software model on Linux, MAC on the RTOS simulator; shared-memory rings between the two processes.
host_full        board=host_sim   Three domains on the host: application on Linux, MAC on the RTOS simulator, PHY as a Verilated FPGA model.
zcu102           board=zcu102     Target split on a Zynq UltraScale+ board: application on the A53 cores, MAC on the R5 cores, PHY in the programmable logic. Generation and cross-compilation only; not run on hardware.
```

### 2.3 Generate, build and run

```
$ wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux
0 error(s), 0 warning(s), 0 note(s)
generated 108 file(s) (108 changed, 0 unchanged) with backends ['docs', 'native', 'sca', 'sca_corba']; kept 12 user file(s); removed 0
```

```
$ wf build out/host_linux --strict
[host] configuring with gcc in ~/wave_forge/out/host_linux/build
[host] building
wf build: RefWaveform / host_linux (strict: heap guard linked)
  host       built    1 executable(s)
```

```
$ wf run out/host_linux
run r72717921381c: RefWaveform / host_linux: ok in 0.508 s
  process apu_main     ok     exit 0, stopped by self
  instance phy         RELEASED    gain=1, loop_count=2000
  instance app         RELEASED    total_pdus=2000, payload_len=64, pdus_ok=2000
  instance mac         RELEASED    slot_budget=8, slots=1002
  connection c_app_mac    sent 2000, delivered 2000, full 0, dropped 0, deadline misses 0
  connection c_mac_phy    sent 2000, delivered 2000, full 0, dropped 0, deadline misses 0
  connection c_phy_mac    sent 2000, delivered 2000, full 0, dropped 0, deadline misses 0
  connection c_mac_app    sent 2000, delivered 2000, full 0, dropped 0, deadline misses 0
  scheduling: 4 of 4 context(s) did not get the priority or affinity the model requests, for example app.gen: requested FIFO 20, got OTHER 0 (WF_RT_SCHED not set); no affinity requested, runs on 4 cpu(s) (every context: --json, key "sched")
  heap guard on, heap violations 0
```

`wf run` prints a report. The run passes when `pdus_ok` equals `total_pdus`, no connection dropped a
message and the heap-violation count is zero: above, `pdus_ok=2000` of `total_pdus=2000`, `dropped 0` on
every connection and `heap violations 0`. The `scheduling` line says the threads did not get real-time
priorities; that is expected on a desktop where `WF_RT_SCHED` is not set.

### 2.4 Test

![wf test --strict: component tests, then the system run, RESULT: PASS](images/term-test_linux.png)

*Figure: wf test --strict: component tests, then the system run, RESULT: PASS.*

### 2.5 The whole showcase in one go

`scripts/demo.sh` runs the same steps into a temporary directory and lists what was generated:

```
$ scripts/demo.sh

== 1. Validate the model ==
INFO    I-QUAL-01  /deployments/3/bindings/0: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/1: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/2: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/3: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-02  /deployments/3: board pack 'zcu102' is illustrative: it has not been run on hardware
0 error(s), 0 warning(s), 5 note(s)

== 2. Deployments in this model ==
host_linux       board=host_sim   Everything in one Linux process: four threads, in-process queues.
host_split       board=host_sim   Application and PHY software model on Linux, MAC on the RTOS simulator; shared-memory rings between the two processes.
host_full        board=host_sim   Three domains on the host: application on Linux, MAC on the RTOS simulator, PHY as a Verilated FPGA model.
zcu102           board=zcu102     Target split on a Zynq UltraScale+ board: application on the A53 cores, MAC on the R5 cores, PHY in the programmable logic. Generation and cross-compilation only; not run on hardware.
…
running component tests (ctest)
running the deployment
WaveForge test summary: RefWaveform / host_linux (strict)
  build host           built     1 executable(s)
  component tests      passed    3 passed, 0 failed
    test_AppSource     passed    18 tests (9 yours), 250 checks, 0 failed, heap violations 0
    test_MacScheduler  passed    19 tests (8 yours), 334 checks, 0 failed, heap violations 0
    test_PhyLoopback   passed    12 tests (3 yours), 199 checks, 0 failed, heap violations 0
  system acceptance    passed    processes ok, dropped 0, deadline misses 0 (host timing, informational), 0.509 s
    properties                   phy.gain=1, phy.loop_count=2000, app.total_pdus=2000, app.payload_len=64, app.pdus_ok=2000, mac.slot_budget=8, mac.slots=1003
  heap violations      0         heap guard armed: allocator calls from strict contexts after start-up are counted
RESULT: PASS

== Done ==
Generated tree was in a temporary directory and is removed now.
To keep it: scripts/demo.sh host_linux <out-dir>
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

On the reference waveform, after the tour:

```
$ ls -C out/host_linux out/host_linux/gen out/host_linux/gen/components/MacScheduler
out/host_linux:
build  gen  run  wf-manifest.json

out/host_linux/gen:
CMakeLists.txt	README.md  common  components  docs  processes	sca  sca_corba	tests  wf-ir.json

out/host_linux/gen/components/MacScheduler:
MacScheduler.h	MacScheduler_gen.c  MacScheduler_internal.h
```

```
$ ls -C examples/ref_waveform/user/MacScheduler
MacScheduler_linux_c.c	MacScheduler_rtos_c.c  test_MacScheduler.c
MacScheduler_logic.h	MacScheduler_state.h
```

If you edit a generated file by hand, the next `wf generate` stops and tells you which file, so the edit
is not lost silently. Move the change into your user file, or pass `--force` (see
[Troubleshooting](#14-troubleshooting)).

## 4. Write your logic

Open `user/MacScheduler/MacScheduler_linux_c.c`. The generated header
`gen/components/MacScheduler/MacScheduler.h` lists the hooks you implement and the calls you may make:

```
$ grep -n 'MacScheduler_on_\|MacScheduler_to_phy\|MacScheduler_get_\|MacScheduler_state_of' out/host_linux/gen/components/MacScheduler/MacScheduler.h
22:MacScheduler_state *MacScheduler_state_of(MacScheduler *self);
28:wf_status MacScheduler_on_initialize(MacScheduler *self);
29:wf_status MacScheduler_on_start(MacScheduler *self);
30:wf_status MacScheduler_on_stop(MacScheduler *self);
31:wf_status MacScheduler_on_release(MacScheduler *self);
37:wf_status MacScheduler_on_configure(MacScheduler *self, uint32_t prop_index);
39:void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg);
41:void MacScheduler_on_from_phy(MacScheduler *self, const Burst *msg);
49:void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us);
59:wf_status MacScheduler_to_phy_loan(MacScheduler *self, Burst **msg);
60:wf_status MacScheduler_to_phy_commit(MacScheduler *self, Burst *msg);
61:wf_status MacScheduler_to_phy_cancel(MacScheduler *self, Burst *msg);
62:wf_status MacScheduler_to_phy_send(MacScheduler *self, const Burst *msg);
76:uint32_t MacScheduler_get_slot_budget(const MacScheduler *self);   /* Maximum bursts released per slot */
77:uint32_t MacScheduler_get_slots(const MacScheduler *self);
```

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

```
$ grep -n 'static inline' examples/ref_waveform/user/MacScheduler/MacScheduler_logic.h
27:static inline Pdu *mac_fifo_push(mac_fifo *f)
36:static inline const Pdu *mac_fifo_front(const mac_fifo *f)
41:static inline void mac_fifo_pop(mac_fifo *f)
50:static inline void mac_pdu_copy(Pdu *to, const Pdu *from)
60:static inline wf_status mac_initialize(MacScheduler *self)
67:static inline wf_status mac_stop(MacScheduler *self)
80:static inline wf_status mac_configure(MacScheduler *self, uint32_t prop_index)
91:static inline void mac_from_app(MacScheduler *self, const Pdu *pdu)
109:static inline void mac_drain_rx(MacScheduler *self)
127:static inline void mac_slot(MacScheduler *self, uint64_t now_us)
157:static inline void mac_burst_to_pdu(Pdu *pdu, const Burst *burst)
167:static inline void mac_from_phy(MacScheduler *self, const Burst *burst)
```

and the RTOS hook file only forwards to them:

```
$ grep -n 'MacScheduler_on_timer_slot' -A 4 examples/ref_waveform/user/MacScheduler/MacScheduler_rtos_c.c
48:void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us)
49-{
50-    mac_slot(self, now_us);
51-}
```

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
  running deployment. Messages sent to a stopped component are lost unless the sender retries, so a waveform whose logic counts every message fails such a run: the reference `AppSource` reports the PDUs that `mac` dropped while it was stopped. On the showcase, `--cycle-component radio` passes: three stop/start rounds, 24 frames refused while stopped and counted, and all 400 frames still returned because the modem sends them again.

Whether `to_phy` is a function call, a queue to another thread, a shared-memory ring to the RTOS or an
AXI stream to the FPGA is decided by the deployment, not by your code.

When a change would put two handlers that share state on different contexts, the analysers flag it
(rule A-CODE-11). In the Studio such a proposal shows the shared state and is applied only after you
tick "I have made this state safe or accept the risk"; see [section 10](#10-optional-checks-and-the-agent-layer).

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

```
$ wf test out/host_linux --strict
[host] configuring with gcc in ~/wave_forge/out/host_linux/build
[host] building
running component tests (ctest)
running the deployment
WaveForge test summary: RefWaveform / host_linux (strict)
  build host           built     1 executable(s)
  component tests      passed    3 passed, 0 failed
    test_AppSource     passed    18 tests (9 yours), 250 checks, 0 failed, heap violations 0
    test_MacScheduler  passed    19 tests (8 yours), 334 checks, 0 failed, heap violations 0
    test_PhyLoopback   passed    12 tests (3 yours), 199 checks, 0 failed, heap violations 0
  system acceptance    passed    processes ok, dropped 0, deadline misses 0 (host timing, informational), 0.507 s
    properties                   phy.gain=1, phy.loop_count=2000, app.total_pdus=2000, app.payload_len=64, app.pdus_ok=2000, mac.slot_budget=8, mac.slots=1002
  heap violations      0         heap guard armed: allocator calls from strict contexts after start-up are counted
RESULT: PASS
```

The JSON report starts like this:

```
$ wf test out/host_linux --strict --json
[host] configuring with gcc in ~/wave_forge/out/host_linux/build
[host] building
running component tests (ctest)
running the deployment
{
  "model": "RefWaveform",
  "deployment": "host_linux",
  "strict": true,
  "build": {
    "exit_code": 0,
    "units": [
      {
        "unit": "host",
        "kind": "cmake",
        "status": "built",
        "message": "1 executable(s)",
        "products": [
          "~/wave_forge/out/host_linux/build/wf_apu_main"
        ],
        "log_file": "~/wave_forge/out/host_linux/build/wf-build-host.log"
      }
    ]
  },
  "component_tests": {
…
```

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

```
$ ls -C out/host_linux/gen/sca out/host_linux/gen/sca/idl
out/host_linux/gen/sca:
AppSource.prf.xml     PhyLoopback.prf.xml  components			platform.md
AppSource.scd.xml     PhyLoopback.scd.xml  framework			processes
AppSource.spd.xml     PhyLoopback.spd.xml  host_sim.dpd.xml		sca_mapping.md
CMakeLists.txt	      README.md		   host_sim_apu.dcd.xml		src
MacScheduler.prf.xml  RefWaveform.add.xml  host_sim_host_linux.pdd.xml	traceability.csv
MacScheduler.scd.xml  RefWaveform.dmd.xml  idl				traceability.md
MacScheduler.spd.xml  RefWaveform.sad.xml  include

out/host_linux/gen/sca/idl:
BurstPush.idl	    CF_base.idl    PduPush.idl		       RefWaveform.devices.idl
CF_application.idl  CF_device.idl  RefWaveform.components.idl
```

This output is SCA 4.1-aligned. The descriptors are checked against a third-party copy of the SCA 4.1
DTDs and CF IDL (fetched by `third_party/fetch_sca41_reference.sh`; it is not the official JTNC
distribution), and nothing here is a statement of compliance. `gen/sca/README.md` lists the known limits.

```
$ third_party/fetch_sca41_reference.sh
SCA 4.1 reference copy already present in ~/wave_forge/third_party/sca41
```

The script fetches once; the SCA tests then validate every descriptor.

![How the model maps to SCA](images/diagram-06-sca-mapping.png)

### 6.1 The SCA showcase

`examples/sca_showcase` is a three-component waveform written to exercise the SCA features:
`RadioDevice` (a device with allocation properties), `Modem` and `Controller`; the three interface styles
`push`, `request_reply` and `operations`; and string, struct and sequence properties with kinds
(configure, query, allocation, test, ...). It has two deployments, `host_linux` (one process) and
`host_split` (two processes).

```
$ wf generate examples/sca_showcase/model.json --deployment host_linux --out out/showcase
0 error(s), 0 warning(s), 0 note(s)
generated 117 file(s) (117 changed, 0 unchanged) with backends ['docs', 'native', 'sca', 'sca_corba']; kept 12 user file(s); removed 0
```

```
$ wf build out/showcase --strict
[host] configuring with gcc in ~/wave_forge/out/showcase/build
[host] building
wf build: ScaShowcase / host_linux (strict: heap guard linked)
  host       built    1 executable(s)
```

```
$ wf test out/showcase --strict
[host] configuring with gcc in ~/wave_forge/out/showcase/build
[host] building
running component tests (ctest)
running the deployment
WaveForge test summary: ScaShowcase / host_linux (strict)
  build host          built     1 executable(s)
  component tests     passed    3 passed, 0 failed
    test_Controller   passed    21 tests (4 yours), 409 checks, 0 failed, heap violations 0
    test_Modem        passed    22 tests (7 yours), 491 checks, 0 failed, heap violations 0
    test_RadioDevice  passed    19 tests (6 yours), 359 checks, 0 failed, heap violations 0
  system acceptance   passed    processes ok, dropped 0, deadline misses 0 (host timing, informational), 0.116 s
    properties                  radio.tx_channels=2, radio.channel={"center_khz": 433920, "bandwidth_khz": 2000, "gain_db": -1.5, "label": "CH-A"}, radio.tx_power_dbm=14, radio.tuned_khz=433920, radio.frames_looped=400,…
  heap violations     0         heap guard armed: allocator calls from strict contexts after start-up are counted
RESULT: PASS
```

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
called. On the showcase that is 42 steps. The CORBA server below exposes the same
adapters over IIOP.

```
out/showcase/build/sca/framework/sca_demo                 # every step, then SCA_DEMO_RESULT
out/showcase/build/sca/framework/sca_demo --quiet         # steps only
```

![sca_demo --quiet: the SCA sequence through the core-framework facade (shortened)](images/term-sca_demo_quiet.png)

*Figure: sca_demo --quiet: the SCA sequence through the core-framework facade (shortened).*

The full run, with its result line:

```
$ out/showcase/build/sca/framework/sca_demo
SCA 4.1-aligned core framework facade: model ScaShowcase, deployment host_linux, process apu_main
domain ScaShowcase_host_linux (ScaShowcase.dmd.xml), 1 device manager(s), 3 component(s), 7 connection(s)
       - wire apu_main: ok (static objects and connections of the process)
       - link_up apu_main: ok (links to the other processes of the deployment)
[ 1] Node.boot: static assembly wired -> OK                                     OK
       - initialize radio: ok (RadioDevice)
…
       - releaseObject radio: ok
[38] DeviceManager(host_sim_apu).unregisterDevice(radio) -> OK: released        OK
       - unregisterComponent DCE:f809d484-cbb6-507f-970a-b210bc8dcd14: ok (device manager)
[39] DeviceManager(host_sim_apu).shutdown: 0 more component(s) released and unregistered -> OK OK
[40] DomainManager: managers=0, registered components=0                         OK
[41] Node.halt: links released -> OK                                            OK
[42] heap after the freeze point: 0 violation(s), heap guard active             OK
SCA_DEMO_RESULT {"status": "ok", "steps": 42, "failed": 0, "failed_step": "", "connection_switch": "ok", "verdict": "none", "heap_guard": true, "heap_violations": 0}
```

The program exits 0 when every step passed. `gen/sca/framework/README.md` lists the options, including a
failure path where `create()` rolls back.

### 6.3 Over CORBA

The `sca_corba` backend (on by default) generates a server that exposes the same components as CORBA
objects and a client that runs the life cycle over IIOP. It needs omniORB 4.3 (`omniidl`, `omniORB4`,
`omniDynamic4`).

```
$ cmake -S out/showcase/gen/sca_corba -B out/showcase/build-corba -G Ninja \
      -DWF_RUNTIME_DIR=$PWD/runtime -DWF_USER_DIR=$PWD/examples/sca_showcase/user -DWF_STRICT=ON
…
-- Configuring done (0.4s)
-- Generating done (0.0s)
-- Build files have been written to: ~/wave_forge/out/showcase/build-corba
```

```
$ cmake --build out/showcase/build-corba --target scashowcase_corba_server sca_corba_client
…
[77/79] Linking CXX executable scashowcase_corba_server
[78/79] Building CXX object CMakeFiles/sca_corba_client.dir/client/sca_corba_client.cpp.o
[79/79] Linking CXX executable sca_corba_client
```

```
out/showcase/build-corba/scashowcase_corba_server --ior-file /tmp/ScaShowcase.ior &     # waits
out/showcase/build-corba/sca_corba_client --ior-file /tmp/ScaShowcase.ior --expect modem.frames_ok=400
```

The client prints one line per step and `RESULT ok`:

![sca_corba_client: the SCA life cycle over IIOP, RESULT ok](images/term-corba_client.png)

*Figure: sca_corba_client: the SCA life cycle over IIOP, RESULT ok.*

It then ends the server, which prints its own `WF_RESULT` line:

```
wf: apu_main: model ScaShowcase, deployment host_linux, run 0, CORBA server
wf: apu_main: serving 4 CORBA object(s); references in /tmp/ScaShowcase.ior
modem: 400 of 400 frames returned intact, 0 corrupted; 0 sends refused while disconnected, 0 go-backs
radio: 400 frames looped at 433920 kHz; 0 before tuning, 0 not returned
WF_RESULT {"process": "apu_main", "status": "ok", "transfer": "corba", "heap_guard": true, "heap_violations": 0, "heap_allocs": 0, "model": "ScaShowcase", "deployment": "host_linux", "run_id": "0", "…
```

`gen/sca_corba/README.md` has the other scenarios and the naming-service variant.

## 7. Make your own waveform in the Studio

Start from an empty folder. Name a model file that does not exist yet:

```
mkdir my_waveform && cd my_waveform
wf studio model.json
```

`wf studio` serves the Studio on `http://127.0.0.1:8765/` (loopback only) and opens your browser. Here it
was started with `--no-browser --port 0` (any free port) and stopped with Ctrl+C after 4 seconds:

```
$ mkdir -p my_waveform && cd my_waveform && timeout --preserve-status -s INT 4 wf studio model.json --no-browser --port 0
WaveForge Studio for ~/wave_forge/my_waveform/model.json
  the file does not exist yet: the Studio offers the template gallery and creates it from your choice
  http://127.0.0.1:34423/   (Ctrl+C to stop)

stopping
```

### 7.1 Pick a template

The Studio opens the template gallery: a Linux + RTOS + FPGA radio, a Linux chain, a dual-link router, a
Linux + FPGA accelerator and the SCA showcase. Pick one and the Studio writes `model.json` and, next to it,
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
(above the range 1 to 1000); a struct is edited field by field and a sequence as a comma-separated list:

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

**Test** runs `wf test` and shows its verdict in the **Output** panel (PASS):

![Output panel: the wf test verdict](images/studio-19-test-output.png)

After **Run**, each link shows what was sent and delivered (2000 → 2000, drop 0, miss 0 on `c_app_mac`),
and the request/reply and operations links of the new blocks show their calls:

![Run results on the canvas](images/studio-20-run-results.png)

The **Files** panel lists the generated tree and your user files, and opens any of them:

![The Files panel](images/studio-22-files-panel.png)

### 7.8 A board deployment: Run is disabled

Run and Test are disabled for a deployment on a target board: the Studio cross-builds for it but nothing
runs on a board from here. The button says why ("cross-build only: nothing runs on a board from here"):

![zcu102 selected: Run and Test disabled, the board is illustrative](images/studio-17-board-cannot-run.png)

### 7.9 The SCA showcase template

The same gallery creates the SCA showcase:

![The SCA showcase in the template gallery](images/studio-23-gallery-showcase.png)

Its Modem has a struct property (`framing`) and a sequence property (`hop_set`) with values set on the
instance:

![The showcase: struct and sequence values in the Inspector](images/studio-24-showcase-inspector.png)

**Run all** generates, builds, tests and runs it; the request/reply and operations links carry calls and
replies (PASS):

![The showcase after Run all](images/studio-25-showcase-run.png)

`docs/review/assets/studio/` has more screenshots of this walk, taken by
`tests/studio/test_studio_walkthrough.py`.

## 8. Make your own waveform by hand

The model is one JSON file. Start from `examples/ref_waveform/model.json` or a file of
`library/templates/`; the schema is `schemas/model.schema.json`. Check it with `wf validate`, which
checks every deployment unless you name one. Each diagnostic has a rule id, the path of the element and
a hint; see [Troubleshooting](#14-troubleshooting) for real examples.

`wf plan` prints what a deployment resolves to (the IR that build, run and test read):

```
$ wf plan examples/ref_waveform/model.json --deployment host_linux
{
  "ir_version": "0.2.0",
  "tool_version": "0.2.0",
  "model_id": "RefWaveform",
  "model_description": "Reference digital loopback waveform: an application source, a MAC scheduler and a PHY loopback device. No RF and no real modem algorithm; the user logic is a placeholder.",
  "model_digest": "71088cb28f0ba024426e24385b12b8f96d62a15c7474c79ba358c2688453b532",
  "pack_digest": "2e56e5a9bcb4d5c0befa1028c210dde1183612d3b4bd339366a66d7988fdbe92",
  "deployment": "host_linux",
  "deployment_description": "Everything in one Linux process: four threads, in-process queues.",
  "standard": {
    "name": "sca",
    "version": "4.1",
    "profile": "lightweight"
  },
…
```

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

```
$ wf generate my_change/model.json --deployment host_linux --out out/my_change
0 error(s), 0 warning(s), 0 note(s)
generated 109 file(s) (109 changed, 0 unchanged) with backends ['docs', 'native', 'sca', 'sca_corba']; kept 12 user file(s); removed 0
  user code: ~/wave_forge/my_change/user/MacScheduler/MacScheduler_linux_c.c: 1 hook(s) the model now requires are missing: MacScheduler_on_timer_stats
  user code:     their template text is in ~/wave_forge/out/my_change/gen/components/MacScheduler/MacScheduler_linux_c_new_hooks.c.txt: copy it into your file
```

`wf build` stops before compiling and names the missing hook and the file with its template text
(exit code 6):

```
$ wf build out/my_change
wf build: RefWaveform / host_linux
  user code  failed   1 hook(s) that the model requires are not defined in your code (nothing was compiled; --no-hook-check skips this check)
      ~/wave_forge/my_change/user/MacScheduler/MacScheduler_linux_c.c: 1 hook(s) the model now requires are missing: MacScheduler_on_timer_stats
          their template text is in ~/wave_forge/out/my_change/gen/components/MacScheduler/MacScheduler_linux_c_new_hooks.c.txt: copy it into your file
    hint: add the hooks (their template text is in the file named above), or run `wf generate` again if the model changed since
wf build: failed in user or generated code (exit code 6)
```

Add the hook to your file (here an empty one) and build again:

```
$ cat >> my_change/user/MacScheduler/MacScheduler_linux_c.c <<'EOF'

void MacScheduler_on_timer_stats(MacScheduler *self, uint64_t now_us)
{
    (void)self;
    (void)now_us;
}
EOF
```

```
$ wf build out/my_change
[host] configuring with gcc in ~/wave_forge/out/my_change/build
[host] building
wf build: RefWaveform / host_linux
  host       built    1 executable(s)
```

## 9. Move parts to the RTOS and the FPGA

Your logic does not change. Add or choose a deployment that places instances elsewhere. A component placed
on a target kind for the first time needs a hook file for that implementation: `wf generate` creates it
from the template and names it ("new user template"); it includes `<Component>_logic.h`, so with the logic
there (section 4.1) the new file only forwards the hooks.

`host_split`: the MAC runs as FreeRTOS tasks in a second process.

```
$ wf generate examples/ref_waveform/model.json --deployment host_split --out out/host_split
0 error(s), 0 warning(s), 0 note(s)
generated 112 file(s) (112 changed, 0 unchanged) with backends ['docs', 'native', 'sca', 'sca_corba']; kept 12 user file(s); removed 0
```

```
$ wf test out/host_split --strict
[host] configuring with gcc in ~/wave_forge/out/host_split/build
[host] building
running component tests (ctest)
running the deployment
WaveForge test summary: RefWaveform / host_split (strict)
  build host           built     2 executable(s)
  component tests      passed    3 passed, 0 failed
    test_AppSource     passed    18 tests (9 yours), 250 checks, 0 failed, heap violations 0
    test_MacScheduler  passed    19 tests (8 yours), 334 checks, 0 failed, heap violations 0
    test_PhyLoopback   passed    12 tests (3 yours), 199 checks, 0 failed, heap violations 0
  system acceptance    passed    processes ok, dropped 0, deadline misses 0 (host timing, informational), 0.517 s
    properties                   phy.gain=1, phy.loop_count=2000, app.total_pdus=2000, app.payload_len=64, app.pdus_ok=2000, mac.slot_budget=8, mac.slots=503
  heap violations      0         heap guard armed: allocator calls from strict contexts after start-up are counted
RESULT: PASS
```

`host_full`: the PHY runs as RTL in Verilator in a third process.

```
$ wf generate examples/ref_waveform/model.json --deployment host_full --out out/host_full
0 error(s), 0 warning(s), 0 note(s)
generated 121 file(s) (121 changed, 0 unchanged) with backends ['docs', 'fpga', 'native', 'sca', 'sca_corba']; kept 9 user file(s); removed 0
```

```
$ wf test out/host_full --strict
[host] configuring with gcc in ~/wave_forge/out/host_full/build
[host] building
running component tests (ctest)
running the deployment
WaveForge test summary: RefWaveform / host_full (strict)
  build host           built     3 executable(s)
  component tests      passed    2 passed, 0 failed
    test_AppSource     passed    18 tests (9 yours), 250 checks, 0 failed, heap violations 0
    test_MacScheduler  passed    19 tests (8 yours), 334 checks, 0 failed, heap violations 0
  system acceptance    passed    processes ok, dropped 0, deadline misses 0 (host timing, informational), 0.527 s
    properties                   app.total_pdus=2000, app.payload_len=64, app.pdus_ok=2000, phy.gain=1, phy.loop_count=2000, mac.slot_budget=8, mac.slots=507
  heap violations      0         heap guard armed: allocator calls from strict contexts after start-up are counted
RESULT: PASS
```

A component needs an implementation for the target kind it is placed on: `MacScheduler` has `linux_c` and
`rtos_c`; `PhyLoopback` has `linux_c` and `fpga_sv`. For an FPGA implementation you write
`user/<Component>/<Component>_core.sv`; the tool generates the AXI4-Lite register block, the AXI4-Stream
ports and the wrapper around it.

![Runtime blocks: contexts, queues, transports and the lifecycle in each domain](images/diagram-04-runtime-blocks.png)

## 10. Target a board

```
$ wf pack list
host_sim               experimental  host        ok                     Host simulation board (Linux + FreeRTOS POSIX simulator + Verilated FPGA)
                       domains: apu:linux/linux, rpu:rtos/freertos, pl:fpga/none
linux_fpga_generic     illustrative  linux_fpga  ok, 1 warning(s)       Generic Linux + FPGA board (no RTOS) - illustrative
                       domains: apu:linux/linux, pl:fpga/none
zcu102                 illustrative  zynqmp      ok                     AMD ZCU102 (Zynq UltraScale+ MPSoC) - illustrative
                       domains: apu:linux/linux, rpu:rtos/freertos, pl:fpga/none
zcu111                 illustrative  zynqmp      ok                     AMD ZCU111 (Zynq UltraScale+ RFSoC) - illustrative
                       domains: apu:linux/linux, rpu:rtos/freertos, pl:fpga/none
```

```
$ wf pack show zcu102
zcu102: AMD ZCU102 (Zynq UltraScale+ MPSoC) - illustrative
  file           ~/wave_forge/packs/boards/zcu102.json
  SoC family     zynqmp
  qualification  illustrative
  provenance     Hand-written from public family structure (4x Cortex-A53, 2x Cortex-R5F, PL). No XSA or device tree imported.
  description    Illustrative pack: domain structure and link classes only. Memory bases are null because no hardware export has been imported; nothing here has run on a board. Use `wf pack import` with the vendor hardware export before any hardware build.
  validation     0 error(s), 0 warning(s)
domains:
  apu      linux  os=linux     cluster=cortex-a53   arch=aarch64      cores=4 execution=target cc=aarch64-linux-gnu-gcc
  rpu      rtos   os=freertos  cluster=cortex-r5f   arch=armv7-r      cores=2 execution=target cc=arm-none-eabi-gcc
  pl       fpga   os=none      cluster=pl           arch=xczu9eg      cores=0 execution=target cc=-
links:
  apu - apu
    direct       control,data,event   illustrative  scope same_process
    local_queue  control,data,event   illustrative  scope same_process
    shm_ring     control,data,event   illustrative  max 65536 bytes; scope any
    unix_socket  control,event        illustrative  max 65536 bytes; scope any
  rpu - rpu
    direct       control,data,event   illustrative  scope same_process
    local_queue  control,data,event   illustrative  scope same_process
  apu - rpu
    rpmsg        control,event        illustrative  max 496 bytes; impl openamp; scope any
    shm_ring     data,control,event   illustrative  max 4096 bytes; impl reserved_ddr_ipi; scope any
  apu - pl
…
```

```
$ wf generate examples/ref_waveform/model.json --deployment zcu102 --out out/zcu102
INFO    I-QUAL-01  /deployments/3/bindings/0: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/1: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/2: transport 'axi_stream' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-01  /deployments/3/bindings/3: transport 'shm_ring' is illustrative on board 'zcu102': generated code is not evidence of a working link
INFO    I-QUAL-02  /deployments/3: board pack 'zcu102' is illustrative: it has not been run on hardware
0 error(s), 0 warning(s), 5 note(s)
generated 102 file(s) (102 changed, 0 unchanged) with backends ['docs', 'fpga', 'native', 'sca', 'sca_corba']; kept 7 user file(s); removed 0
```

`wf build` cross-compiles; nothing is run:

```
$ wf build out/zcu102
[apu] configuring with aarch64-linux-gnu-gcc in ~/wave_forge/out/zcu102/build/apu
[apu] building
[rpu] compile check of 16 source(s) with arm-none-eabi-gcc -mcpu=cortex-r5 -mfloat-abi=hard -mfpu=vfpv3-d16
wf build: RefWaveform / zcu102
  apu        built    1 executable(s)
  rpu        checked  compile check only (7 generated, 1 user, 8 runtime core source(s) compiled to objects with arm-none-eabi-gcc); nothing was linked or run
  pl         skipped  FPGA target: built by the vendor FPGA flow from gen/fpga, not by wf build
```

To add a board, see [board-packs.md](../board-packs.md). A board pack is a JSON file; the compiler and
runtime do not change.

## 11. Optional checks and the agent layer

```
wf agent check examples/ref_waveform/model.json --deployment zcu102   # deterministic analysers
wf agent rules                                                        # what they check
wf mcp examples/ref_waveform/model.json                               # tools for an MCP client
```

```
$ wf agent check examples/ref_waveform/model.json --deployment zcu102
WARNING A-ARCH-09  board:zcu102 [zcu102]: board pack 'zcu102' is illustrative: structure only, never run on hardware
                   -> Treat the output as a starting point; import the vendor hardware description and qualify the pack before a hardware build.
NOTE    A-ARCH-03  connection:c_app_mac [zcu102]: data connection 'c_app_mac' crosses from domain 'apu' to 'rpu' with no deadline
                   -> Set deadline_us on the connection so late delivery is counted and reported.
NOTE    A-ARCH-03  connection:c_mac_app [zcu102]: data connection 'c_mac_app' crosses from domain 'rpu' to 'apu' with no deadline
                   -> Set deadline_us on the connection so late delivery is counted and reported.
NOTE    A-ARCH-03  connection:c_phy_mac [zcu102]: data connection 'c_phy_mac' crosses from domain 'pl' to 'rpu' with no deadline
                   -> Set deadline_us on the connection so late delivery is counted and reported.
NOTE    A-ARCH-06  context:mac.sched [zcu102]: 2 high-rate sources share context 'mac.sched': timer 'slot' (1000 us), port 'from_app' (1000 us)
                   -> Give each high-rate source its own context in MacScheduler/rtos_c (from_app -> from_app_ctx; tools set_handler_context, see evidence.proposal), or confirm the worst-case sum of …
NOTE    A-ARCH-09  board:zcu102/transports [zcu102]: 4 connection(s) use illustrative transport(s): axi_stream, shm_ring
                   -> Treat the output as a starting point; import the vendor hardware description and qualify the pack before a hardware build.
code scan: 14 user file(s), 75 function(s), cppcheck ran
AEP check (A-CODE-10): 11 file(s), 110 call(s) against SCA 4.1 Lightweight AEP, SCA 4.1 AEP; SCA 4.1 Appendix B profile function lists (AEP, LwAEP, ULwAEP): MAN functions are allowed, NRQ and unlisted functions are not
0 error(s), 1 warning(s), 5 note(s)
```

```
$ wf agent rules
RULE        SEVERITY SCOPE         RATIONALE
A-ARCH-01   warning  architecture  RPMsg bound to a data link
                                   RPMsg is a small-message control channel with variable latency; data links need a bounded path.
A-ARCH-02   warning  architecture  Deadline shorter than the receiver's timer period
                                   A context that also runs a slower periodic timer cannot promise a shorter reaction time on the same thread.
A-ARCH-03   note     architecture  Cross-domain data link without a deadline
                                   A data link that crosses a domain boundary has no late-message policy unless a deadline is declared.
A-ARCH-04   warning  architecture  Queue too shallow for the declared rates
…
```

`wf mcp` serves the tools on stdio to an MCP client. Sent an `initialize` request, it answers with what it
serves:

```
$ printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"guide","version":"1"}}}' \
  | wf mcp examples/ref_waveform/model.json
wf mcp: serving 29 tools (read and propose) for project ~/wave_forge/examples/ref_waveform on stdio; apply, generate, build and run are not served
{"jsonrpc":"2.0","id":1,"result":{"capabilities":{"resources":{"listChanged":false,"subscribe":false},"tools":{"listChanged":false}},"instructions":"WaveForge project tools. The compiler and the analysers decide what is correct: call validate and run_checks rather than judging the model yourself. S…
```

The analysers need no language model. The assistant (`wf agent ask`) is off unless you configure a
provider; it can propose changes but cannot apply them. You apply a proposal with
`wf agent apply MODEL ID --approve` or in the Studio's **Proposals** panel. A proposal that would put
callbacks that share user state on different contexts shows that state (rule A-CODE-11), and **Apply**
stays disabled until you tick "I have made this state safe or accept the risk":

![A proposal that needs the shared-state acknowledgement: Apply is disabled](images/studio-26-proposal-shared-state.png)

![After the tick-box: Apply is enabled](images/studio-27-proposal-acknowledged.png)

![The agent layer: what it may read, propose and never do](images/diagram-07-agent-security.png)

## 12. Command reference

| Command | Purpose |
|---|---|
| `wf validate MODEL [--deployment D]` | Check a model |
| `wf deployments MODEL`, `wf packs` | List deployments and board packs |
| `wf plan MODEL --deployment D` | Print the resolved plan |
| `wf generate MODEL --deployment D --out OUT [--backends a,b] [--user-dir U] [--force]` | Generate |
| `wf build OUT [--strict]` | Build; `--strict` links the heap guard |
| `wf run OUT [--duration-ms N] [--set inst.prop=value] [--json]` | Run all processes of a host deployment |
| `wf test OUT [--strict] [--json]` | Build, component tests, system run |
| `wf studio MODEL` | The canvas |
| `wf pack ...` | Board packs |
| `wf agent ...`, `wf mcp MODEL` | Analysers, assistant, MCP server |

`wf packs`:

```
$ wf packs
host_sim     experimental  Host simulation board (Linux + FreeRTOS POSIX simulator + Verilated FPGA)  [apu:linux/linux, rpu:rtos/freertos, pl:fpga/none]
linux_fpga_generic illustrative  Generic Linux + FPGA board (no RTOS) - illustrative  [apu:linux/linux, pl:fpga/none]
zcu102       illustrative  AMD ZCU102 (Zynq UltraScale+ MPSoC) - illustrative  [apu:linux/linux, rpu:rtos/freertos, pl:fpga/none]
zcu111       illustrative  AMD ZCU111 (Zynq UltraScale+ RFSoC) - illustrative  [apu:linux/linux, rpu:rtos/freertos, pl:fpga/none]
```

`wf run` with a property value set for one run:

```
$ wf run out/host_linux --duration-ms 1000 --set app.total_pdus=500
run r6769405864ea: RefWaveform / host_linux: ok in 0.133 s
  process apu_main     ok     exit 0, stopped by self
  instance phy         RELEASED    gain=1, loop_count=500
  instance app         RELEASED    total_pdus=500, payload_len=64, pdus_ok=500
  instance mac         RELEASED    slot_budget=8, slots=254
  connection c_app_mac    sent 500, delivered 500, full 0, dropped 0, deadline misses 0
  connection c_mac_phy    sent 500, delivered 500, full 0, dropped 0, deadline misses 0
  connection c_phy_mac    sent 500, delivered 500, full 0, dropped 0, deadline misses 0
  connection c_mac_app    sent 500, delivered 500, full 0, dropped 0, deadline misses 0
  scheduling: 4 of 4 context(s) did not get the priority or affinity the model requests, for example app.gen: requested FIFO 20, got OTHER 0 (WF_RT_SCHED not set); no affinity requested, runs on 4 cpu(s) (every context: --json, key "sched")
  heap guard on, heap violations 0
```

### 12.1 Exit codes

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

## 13. Stopping a run

Ctrl+C during `wf run` or `wf test` stops every process of the deployment in order (stop, then release),
removes the shared-memory objects and exits with 130. A second Ctrl+C cuts the wait short: a process that
has not finished its stop is then ended without clean-up.

Below, `timeout` sends the Ctrl+C (SIGINT) after 1.5 s to a run that would otherwise last much longer;
`wf run` prints a partial report and exits with 130:

```
$ timeout --preserve-status -s INT 1.5 wf run out/host_linux --duration-ms 30000 --set app.total_pdus=50000000
run r79343659611c: RefWaveform / host_linux: INTERRUPTED by SIGINT (partial report) in 1.411 s
  process apu_main     FAILED exit 1, stopped by sigterm: status failed at step stop (timeout)
      app: 5616 of 50000000 PDUs returned intact; 0 lost, 0 duplicated, 0 corrupted; sent 5616, 0 full-queue retries
  instance phy         RELEASED    gain=1, loop_count=5616
  instance app         RELEASED    total_pdus=50000000, payload_len=64, pdus_ok=5616
  instance mac         RELEASED    slot_budget=8, slots=2811
  scheduling: 4 of 4 context(s) did not get the priority or affinity the model requests, for example app.gen: requested FIFO 20, got OTHER 0 (WF_RT_SCHED not set); no affinity requested, runs on 4 cpu(s) (every context: --json, key "sched")
  heap guard on, heap violations 0
wf run: interrupted by SIGINT: every process was stopped and the shared memory of the run was removed; the report above is partial
```

## 14. Troubleshooting

Real messages, with what to do about each.

**`wf validate` reports `E-SCHEMA-01`.** The model does not match `schemas/model.schema.json`. Each line
gives the JSON path of the element and what is allowed. Below, a port direction `inbound` (allowed:
`provides`, `uses`) and a property type `uint32` (allowed: `u32`, ...); `wf validate` exits with
2:

```
$ wf validate broken/model.json
ERROR   E-SCHEMA-01 /components/1/ports/0/direction: 'inbound' is not one of ['uses', 'provides']
ERROR   E-SCHEMA-01 /components/1/properties/0/type: 'uint32' is not one of ['u8', 'u16', 'u32', 'u64', 'i8', 'i16', 'i32', 'i64', 'bool', 'f32', 'f64', 'string', 'struct', 'sequence']
2 error(s), 0 warning(s), 0 note(s)
```

**An unknown deployment.** The hint lists the deployments of the model (exit code 2):

```
$ wf generate examples/ref_waveform/model.json --deployment host_linx --out out/x
ERROR   E-DEP-01   /deployments: unknown deployment 'host_linx' (hint: available: host_linux, host_split, host_full, zcu102)
1 error(s), 0 warning(s), 0 note(s)
```

**`wf generate` stops with "generation conflict" (exit code 4).** A generated file was edited by hand since
the last generation. Move the change into your user files, or discard it with `--force`:

```
$ echo '/* quick fix */' >> out/host_linux/gen/common/Pdu.h
```

```
$ wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux
0 error(s), 0 warning(s), 0 note(s)
generation conflict: 1 generated file(s) were edited by hand since the last generation:
  gen/common/Pdu.h
move the changes into user files, or re-run with --force to discard them
```

```
$ wf generate examples/ref_waveform/model.json --deployment host_linux --out out/host_linux --force
0 error(s), 0 warning(s), 0 note(s)
generated 108 file(s) (1 changed, 107 unchanged) with backends ['docs', 'native', 'sca', 'sca_corba']; kept 12 user file(s); removed 0
```

**`wf build` stops with "hook(s) the model now requires are missing" (exit code 6).** The model gained a
port, timer or operation; copy the template text named in the message into your file. See
[section 8.1](#81-changing-a-model) for the whole example.

**`wf build` or `wf test` fails with exit code 6.** A compile or link error in your user code or in the
generated code. Below, a line that is not C was appended to the hook file of section 8.1; `wf build`
exits with 6 and says where to look:

```
$ echo 'this is not C;' >> my_change/user/MacScheduler/MacScheduler_linux_c.c
```

```
$ wf build out/my_change
[host] configuring with gcc in ~/wave_forge/out/my_change/build
[host] building
wf build: RefWaveform / host_linux
  host       failed   build failed
      ~/wave_forge/my_change/user/MacScheduler/MacScheduler_linux_c.c:58:1: error: unknown type name ‘this’
      ~/wave_forge/my_change/user/MacScheduler/MacScheduler_linux_c.c:58:9: error: expected ‘=’, ‘,’, ‘;’, ‘asm’ or ‘__attribute__’ before ‘not’
      ~/wave_forge/my_change/user/MacScheduler/MacScheduler_linux_c.c:58:9: error: unknown type name ‘not’
    hint: the error is in your code under ~/wave_forge/my_change/user: fix it there
    full log: ~/wave_forge/out/my_change/build/wf-build-host.log
wf build: failed in user or generated code (exit code 6)
```

**Exit code 3.** A tool, tool chain or capability is missing or nothing could be judged; the message names
what is missing. (Every tool was installed while this guide was built, so no example is shown.)

**The Studio shows Run and Test disabled.** The selected deployment is on a target board; pick a
`host_sim` deployment ([section 7.8](#78-a-board-deployment-run-is-disabled)).

**The `scheduling` line of a run report.** The threads did not get the real-time priority or affinity the
model asks for, because `WF_RT_SCHED` is not set or the user may not use real-time scheduling. The run is
still valid; timing is then informational.

---

*Built by `scripts/make_illustrated_guide.sh` on 2026-12-16 18:58 UTC with `wf 0.2.0`.
54 commands were run; 37 pictures.*
