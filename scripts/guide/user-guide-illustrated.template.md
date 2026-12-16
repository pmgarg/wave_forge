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
[Troubleshooting](#14-troubleshooting)).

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
a hint; see [Troubleshooting](#14-troubleshooting) for real examples.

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

## 9. Move parts to the RTOS and the FPGA

Your logic does not change. Add or choose a deployment that places instances elsewhere. A component placed
on a target kind for the first time needs a hook file for that implementation: `wf generate` creates it
from the template and names it ("new user template"); it includes `<Component>_logic.h`, so with the logic
there (section 4.1) the new file only forwards the hooks.

`host_split`: the MAC runs as FreeRTOS tasks in a second process.

{{run gen_split}}

{{run test_split}}

`host_full`: the PHY runs as RTL in Verilator in a third process.

{{run gen_full}}

{{run test_full}}

A component needs an implementation for the target kind it is placed on: `MacScheduler` has `linux_c` and
`rtos_c`; `PhyLoopback` has `linux_c` and `fpga_sv`. For an FPGA implementation you write
`user/<Component>/<Component>_core.sv`; the tool generates the AXI4-Lite register block, the AXI4-Stream
ports and the wrapper around it.

![Runtime blocks: contexts, queues, transports and the lifecycle in each domain](images/diagram-04-runtime-blocks.png)

## 10. Target a board

{{run pack_list}}

{{run pack_show head=24}}

{{run gen_zcu102}}

`wf build` cross-compiles; nothing is run:

{{run build_zcu102}}

To add a board, see [board-packs.md](../board-packs.md). A board pack is a JSON file; the compiler and
runtime do not change.

## 11. Optional checks and the agent layer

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

{{run packs}}

`wf run` with a property value set for one run:

{{run run_set}}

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
`wf run` prints a partial report and exits with {{exit ctrl_c}}:

{{run ctrl_c skip=connection\sc_|scheduling cut=200}}

## 14. Troubleshooting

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
