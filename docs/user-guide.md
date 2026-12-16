# WaveForge user guide

This guide takes you from an empty folder to a running waveform on Linux, then shows how to move
parts of it to the RTOS and the FPGA. Every command here was run against the reference waveform;
[status.md](status.md) lists the results.

## 1. Install

You need Python 3.11 or later, GCC or Clang, CMake 3.16 or later and Ninja. Verilator 5 is needed
only for FPGA parts, Node only to rebuild the studio.

```
git clone <repository> wave_forge && cd wave_forge
pip install -e .
wf --version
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

Or run the whole showcase in one go:

```
scripts/demo.sh
```

## 3. What you get

`wf generate` writes two trees.

```
out/host_linux/                  generated; delete it any time, never edit it
  wf-manifest.json               every generated file with its hash
  gen/
    README.md                    a description of this tree
    CMakeLists.txt               one executable per process, plus the tests
    common/                      message structs and codecs: Pdu.h, Pdu_codec.c, ...
    components/<Component>/      <Component>.h  the API between the tool and your code
                                 <Component>_gen.c  the plumbing
    processes/<process>/         assembly.c  every thread, queue, pool and connection, statically
                                 wf_main.c   lifecycle and the result report
    tests/<Component>/           generated component tests and the test harness
    sca/                         SCA descriptors, IDL, C++ SCA interfaces and adapters
    docs/                        architecture, interface control document, memory ledger
    fpga/                        RTL shell, register maps, simulation (only with FPGA parts)

examples/ref_waveform/user/      yours; created once from templates, never overwritten
  <Component>/<Component>_state.h        your state
  <Component>/<Component>_<impl>.c       your logic
  <Component>/test_<Component>.c         your tests
```

If you edit a generated file by hand, the next `wf generate` stops and tells you which file, so
the edit is not lost silently. Move the change into your user file, or pass `--force`.

## 4. Write your logic

Open `user/MacScheduler/MacScheduler_linux_c.c`. The generated header
`gen/components/MacScheduler/MacScheduler.h` lists the hooks you implement and the calls you may
make.

```c
#include "MacScheduler.h"

wf_status MacScheduler_on_initialize(MacScheduler *self)
{
    MacScheduler_state *st = MacScheduler_state_of(self);   /* your struct from MacScheduler_state.h */
    st->head = st->tail = st->count = 0;
    return WF_OK;
}

/* A PDU arrived from the application: queue it. */
void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg)
{
    /* copy what you need; msg is valid only during this call */
}

/* Slot tick: release up to slot_budget bursts. This is your scheduler. */
void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us)
{
    uint32_t budget = MacScheduler_get_slot_budget(self);
    Burst *b;
    if (budget > 0 && MacScheduler_to_phy_loan(self, &b) == WF_OK) {
        /* fill *b in place */
        (void)MacScheduler_to_phy_commit(self, b);
    }
    (void)now_us;
}
```

Rules for hooks:

- Do not allocate. Keep state in your state struct with fixed sizes.
- Do not block or sleep. Return quickly; use a timer for periodic work.
- Do not keep the `msg` pointer after the hook returns.
- Check the result of `loan`, `commit` and `send`. `WF_FULL` means the receiver's queue is full.
- Everything that runs in one execution context is serialised, so the state of a component whose
  ports and timers share a context needs no lock.

The same file is used by every deployment. Whether `to_phy` is a function call, a queue to another
thread, a shared-memory ring to the RTOS or an AXI stream to the FPGA is decided by the deployment.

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

This output is SCA-targeting. It has not been validated against the official SCA 4.1 DTDs or
requirement list and is not a statement of compliance. `gen/sca/README.md` lists the known limits.

## 7. Make your own waveform

### In the studio

```
wf studio my_waveform/model.json
```

1. Define messages and interfaces in the Types tab.
2. Create components: kind, ports, properties, and an implementation per target kind with its
   threads, timers and which thread handles each input port.
3. Drag components onto the canvas and connect output ports to input ports.
4. In the Deployment tab pick a board, place each instance and choose transports.
5. Fix what the diagnostics panel reports, then Generate, Build and Run.

### By hand

The model is one JSON file. Start from `examples/ref_waveform/model.json`; the schema is
`schemas/model.schema.json`. Check it with `wf validate`. Each diagnostic has a rule id, the path
of the element and a hint.

## 8. Move parts to the RTOS and the FPGA

Nothing in your code changes. Add or choose a deployment that places instances elsewhere.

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

## 11. Command reference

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

Exit codes: 0 success, 2 the model or pack has errors, 3 a tool or toolchain is missing, 4 a
generated file was edited by hand, 5 internal error.
