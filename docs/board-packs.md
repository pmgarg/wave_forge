# Board packs

A board pack tells WaveForge what a board is: which execution domains it has (Linux cores, RTOS
cores, FPGA fabric), which links exist between them, which transports each link offers and for
which traffic classes, where shared memory lives, and how much evidence stands behind all of that.

A board pack is data. Adding a board does not change the compiler, the generators or the runtime
core. The compiler reads `packs/boards/<id>.json` (or a directory given with `wf --packs DIR`) and
checks every deployment against it: placements must name domains the board has, and each
connection must be bound to a transport the board offers for that link and class.

Everything in this document is done with `wf pack ...`. The code is `host/wf/packsdk.py` and
`host/wf/commands/pack.py`.

## Status of this version

| Works and is tested | Not done, or not verified |
|---|---|
| `wf pack list`, `show`, `validate`, `rules`, `families`, `new`, `import`, `test` | `wf pack publish` (signing) is not implemented |
| Four packs: `host_sim`, `zcu102`, `zcu111`, `linux_fpga_generic` | No pack is `qualified`; nothing has run on hardware |
| Importers pass their tests on synthetic fixtures | **The importers have not been tested against a real Vivado export (`.xsa`, `.hwh`) or a real board device tree.** No such file was available when they were written |
| The acceptance suite runs validate, plan, generate, build and run | Target boards stop at the cross-compile: v0.2 has no emulation tier for them |

## The four-level split

The design separates board support into four pack types. Version 0.2 implements them as follows.

| Level | Holds | In v0.2 |
|---|---|---|
| SoC family | Processor clusters, architectures, the link structure between domains, default toolchains | **Data**: a template in `packs/soc/<family>.json`. `wf pack new` copies it into the board pack, and `wf pack validate` checks a pack's domains against it. The platform layer code a family will need (clock, interrupt, cache, doorbell, DMA) is planned, not written |
| Board | Part string, memory regions, and by import the address map and reserved memory | **Data**: the board pack file `packs/boards/<id>.json`, plus the hardware sidecar for imported facts |
| OS | Kernel and RTOS versions, configuration fragments, supported POSIX subset | **Inside the board pack** as the `os` field of each domain (`linux`, `freertos`, `zephyr`, `none`). A separate OS pack is planned |
| Toolchain | Compilers and pinned versions | **Inside the board pack** as each domain's `toolchain` (`cc`, `cxx`, `cflags`, `runner`). No version pinning yet; a separate toolchain pack is planned |

So one file carries the board, OS and toolchain levels today, and the SoC family level is a
template that is copied at scaffold time. A board pack stays valid on its own if the template
changes later; `wf pack validate` warns (P-031) when a pack's domains no longer fit its family.

## Board pack field reference

Schema: `schemas/board-pack.schema.json` (pack version `0.1.0`). Unknown fields are rejected.

| Field | Meaning |
|---|---|
| `pack_version` | Always `"0.1.0"` |
| `id` | Board id. Must equal the file name without `.json`; deployments name it in `board` |
| `name`, `description` | Free text shown by `wf pack list` and `wf pack show` |
| `soc_family` | Family id; `host` marks a host simulation board. Should name a template in `packs/soc` |
| `qualification` | `illustrative`, `experimental` or `qualified`: see the ladder below |
| `provenance` | Where the facts came from. `wf pack import` appends ` \| import:<kind> <file> sha256:<digest>` |
| `domains[]` | Execution domains |
| `domains[].id` | Domain id used by placements. Keeping `apu`, `rpu`, `pl` lets a deployment move between boards by changing only the board id |
| `domains[].kind` | `linux`, `rtos` or `fpga`. An implementation can only be placed on a domain of its kind |
| `domains[].os` | `linux`; `freertos` or `zephyr`; `none` for FPGA |
| `domains[].cluster`, `arch`, `cores` | Descriptive: processor cluster, architecture, core count. For an FPGA domain `arch` is the device name |
| `domains[].execution` | `target` (real hardware), or one of the host simulation modes `native_process`, `freertos_posix_sim`, `verilated_process` |
| `domains[].toolchain` | `cc`, `cxx`, `cflags`, `runner`. `cc` is required for software domains that run on the target |
| `memory_regions[]` | Shared memory: `id`, `size_bytes`, `base` (hex string or `null`), `cache_policy` (`noncached`, `cached_flush`, `host`), `shared_by` (domain ids) |
| `links[]` | One entry per domain pair, including each domain with itself: `a`, `b`, `transports[]` |
| `links[].transports[].id` | `direct`, `local_queue` (inside one process), `shm_ring`, `unix_socket`, `rpmsg`, `axi_lite`, `axi_stream` |
| `links[].transports[].classes` | Which traffic the transport carries: `control`, `data`, `event` |
| `links[].transports[].qualification` | Evidence level of this transport on this board; never above the pack's |
| `links[].transports[].max_payload_bytes` | Largest encoded message; the compiler rejects bigger messages (E-LINK-03) |
| `links[].transports[].implementation`, `scope` | Which runtime plugin serves it (for example `openamp`, `axi_dma`, `posix_shm`) and where it may be used |
| `fpga` | `part`, `clock_hz`, `axi_lite_addr_bits`, `axi_stream_data_bits`. Present exactly when there is an FPGA domain |
| `hardware` (optional) | Imported hardware facts: `device` and `address_map[]` (`instance`, `base`, `size_bytes`, `master_bus_interface`, `mem_type`). Contract request P-1; no generator reads it yet |
| `imports` (optional) | The vendor files those facts came from: `kind` (`hwh`, `xsa`, `dts`), `file`, `sha256`. P-1 |
| `memory_regions[].source` (optional) | The device-tree node a region's base was imported from. P-1 |
| `soc_family_version` (optional) | Version of the SoC family template the pack was made from. Contract request P-3: a record only, the compiler does not merge family packs |

### Hardware sidecar

The pack schema now has optional fields for a subset of these facts (`hardware`, `imports`,
`memory_regions[].source`, see the table above), but `wf pack import` still stores the full record
next to the pack in `<pack directory>/hw/<id>.hw.json`:

```json
{
  "sidecar_version": "0.1.0",
  "board": "zcu102",
  "sources": [{"kind": "hwh", "file": "design_1.hwh", "sha256": "..."}],
  "hardware": {"device": "...", "package": "...", "speed_grade": "...", "part": "...",
               "address_map": [{"instance": "...", "base": "0x...", "high": "0x...", "size_bytes": 4096,
                                "master_bus_interface": "...", "slave_bus_interface": "...",
                                "mem_type": "...", "address_block": "...", "processor": "..."}]},
  "device_tree": {"address_cells": 2, "size_cells": 2, "memory": [], "reserved_memory": [],
                  "bindings": {"ipc_shm": "shm@..."}}
}
```

The compiler does not read the sidecar; `wf pack show` prints it and `wf pack validate` uses its
`bindings` as the import record for memory bases (rule P-034). It lives in the `hw/` subdirectory,
not beside the pack, because the compiler lists every `*.json` in a pack directory as a board.
A schema extension that would move these facts into the pack is requested in
`docs/contract-requests/packs.md`.

### SoC family template

Schema: `packs/soc/schema/soc-family.schema.json` (template version `0.1.0`). A template has
`soc_template_version`, `family`, `name`, `description`, `provenance`, `notes`, and the same
`domains`, `memory_regions`, `links` and `fpga` structure as a board pack with three deliberate
differences: a memory region has **no `base`**, a transport has **no `qualification`**, and `fpga`
has **no `part`** (only an optional `default_part` for families whose part is not silicon, such as
the host simulator). An FPGA domain may omit `arch`; it is then derived from the board's part.

Templates shipped: `zynqmp` (Zynq UltraScale+ MPSoC and RFSoC: four Cortex-A53, two Cortex-R5F,
programmable logic), `host` (host simulation), `linux_fpga` (one Linux cluster plus FPGA, no RTOS).
`wf pack families` lists them. A new chip family is a new template file; `wf pack --soc-dir DIR`
adds a directory to search.

## Commands

| Command | What it does |
|---|---|
| `wf pack list [--json]` | Every pack with family, qualification and validation state |
| `wf pack show ID [--json]` | Domains, links with transports, classes and qualification, memory regions, FPGA facts, provenance, imported hardware facts |
| `wf pack validate FILE_OR_ID [--json]` | Schema and rules P-001 to P-034. Exit code 2 on errors, 0 with warnings only |
| `wf pack rules [--json]` | The rule catalogue |
| `wf pack families [--json]` | The SoC family templates |
| `wf pack new ID --family F --name "..." [--part PART] [--toolchain DOMAIN=CC[,CXX]] [--description TEXT] [--out DIR]` | Scaffold an illustrative pack. Default output `packs/boards/ID.json`. Never overwrites |
| `wf pack import ID (--hwh FILE \| --xsa FILE \| --dts FILE) [--region REGION=NODE] [--hwh-member NAME] [--write] [--json]` | Read hardware facts from a vendor export, print the diff, write only with `--write` |
| `wf pack test ID [--model MODEL] [--retarget DEPLOYMENT] [--out DIR] [--timeout S] [--json]` | The acceptance suite |

`wf --packs DIR pack ...` adds a pack directory, as for every other `wf` command.

## Add a board in ten minutes

The example adds a second Zynq UltraScale+ board. These are the commands that created
`packs/boards/zcu111.json` in this repository.

**1. See what you can start from.**

```
$ wf pack families
host           Host simulation (Linux process + FreeRTOS POSIX simulator + Verilated FPGA)  [apu:linux/linux, rpu:rtos/freertos, pl:fpga/none]
linux_fpga     Generic SoC: one Linux cluster + programmable logic (no real-time cluster)  [apu:linux/linux, pl:fpga/none]
zynqmp         AMD Zynq UltraScale+ (MPSoC and RFSoC)  [apu:linux/linux, rpu:rtos/freertos, pl:fpga/none]
```

**2. Scaffold the pack.** Give the part string only if you know it; without `--part` the pack
gets the marked placeholder `UNSPECIFIED` and a warning (P-032) until an import sets it.

```
$ wf pack new zcu111 --family zynqmp --name "AMD ZCU111 (Zynq UltraScale+ RFSoC) - illustrative" \
      --part xczu28dr-ffvg1517-2-e
created /path/to/wave_forge/packs/boards/zcu111.json
  qualification: illustrative (structure only; memory bases are null)
  next: wf pack validate zcu111; wf pack import zcu111 --xsa/--hwh/--dts FILE; wf pack test zcu111
```

The new pack is `illustrative`, every transport is `illustrative`, and every memory base is `null`.

**3. Validate and look at it.**

```
$ wf pack validate zcu111
/path/to/wave_forge/packs/boards/zcu111.json: valid: 0 error(s), 0 warning(s), 0 note(s)
$ wf pack show zcu111
```

**4. Import the hardware facts** once you have the board's hardware export. Each import is a dry
run that prints a diff; add `--write` to apply it.

```
$ wf pack import zcu111 --xsa design_1_wrapper.xsa            # part and AXI address map
$ wf pack import zcu111 --dts system.dts                      # lists /memory and /reserved-memory
$ wf pack import zcu111 --dts system.dts --region ipc_shm=<label-or-node> --write
```

The last command sets `base` and `size_bytes` of the pack region `ipc_shm` from the named
reserved-memory node and records the file name and its SHA-256 in `provenance` and in the sidecar.
Skip this step and the pack still works for generation; it simply stays illustrative.

**5. Point a deployment at the board.** In the model, a deployment names its board:

```json
{"id": "zcu111", "board": "zcu111", "placements": [...], "bindings": [...]}
```

Because `zcu111` has the same domain ids and link structure as `zcu102`, the reference waveform's
`zcu102` deployment moves over by changing only that board id. `tests/packs/test_new.py` checks
exactly this: the resolved IR is identical apart from the board section and the FPGA device name.

**6. Run the acceptance suite.** `--retarget` re-targets an existing deployment in a temporary
copy of the model, so you can test a new board before writing a deployment for it.

```
$ wf pack test zcu111 --retarget zcu102
```

No file outside `packs/` was touched in these steps.

A board with a different structure works the same way. `packs/boards/linux_fpga_generic.json`
(one Linux domain, one FPGA domain, no RTOS) was created with
`wf pack new linux_fpga_generic --family linux_fpga --name "..."`. A deployment that places a
component on `rpu` is rejected for it with
`E-DEP-03 ... board 'linux_fpga_generic' has no domain 'rpu'`.

## The qualification ladder

| Level | Meaning | Evidence needed | Who sets it |
|---|---|---|---|
| `illustrative` | Structure only. Generated code for this board is not evidence of a working link | The pack validates | `wf pack new` |
| `experimental` | The pack passes the acceptance suite in simulation or emulation | Every deployment for the board passes validate, plan, generate, build **and run**, and the pack validates with real memory bases where a shared-memory link between domains needs one (P-021) | A person, by editing `qualification` after `wf pack test` reports that the evidence supports it |
| `qualified` | Hardware-in-the-loop evidence | Runs on the physical board. **Cannot be reached in this environment**; no tooling here produces or checks it | Not available yet |

Rules that keep the ladder honest:

- A transport's qualification is never above its pack's (P-020).
- `wf pack import` never changes a qualification. Importing addresses makes a higher level
  possible; it is not evidence that anything ran.
- `wf pack test` never reports more than `experimental`.
- A pack that declares more than the evidence supports is flagged as an **over-claim** (exit
  code 2) when a step failed, when it declares `qualified`, or when it declares `experimental`
  for a board with target-execution domains (v0.2 cannot emulate those, so no such evidence can
  exist yet).
- When `wf build` or `wf run` is not installed, the suite says so: the steps are `not-available`,
  the declared level is reported as **not verified**, and the exit code reflects only the steps
  that exist.

In this repository `host_sim` is `experimental` and `zcu102`, `zcu111` and `linux_fpga_generic`
are `illustrative`.

## The acceptance suite

`wf pack test ID` validates the pack, then for every deployment in the model that targets the
board (default model `examples/ref_waveform/model.json`):

| Step | What runs | Notes |
|---|---|---|
| validate | The model compiler's checks for this deployment | |
| plan | Resolution to the IR | |
| generate | Every installed generator backend, into a temporary directory or `--out DIR` | The user code directory is copied first, so `examples/` is never modified |
| build | `wf build OUT`, if that command is installed | For a target board this is the cross-compile or compile check |
| run | `wf run OUT --json`, host simulation boards only | Needs exit code 0 and a report that does not say failed |

Each step is `pass`, `fail` or `not-available`, with the reason. The suite then reports which
transports a passing step exercised, the highest qualification the evidence supports, and how that
compares with what the pack declares.

Exit codes: 0 every step that exists passed and nothing is over-claimed; 2 the pack or a
deployment does not validate, or an over-claim; 3 no deployment targets the board (only the pack
structure was checked); 5 generate, build or run failed.

Limits: the suite exercises only the transports the model's deployments bind. Transports that no
passing run used are listed as not exercised; their declared level is not confirmed by the run.

## Importer limits

**None of the three importers has been tested against a real vendor file.** They were written from
the documented structure of the formats and are tested on small hand-written fixtures in
`tests/packs/fixtures/` (each marked `SYNTHETIC FIXTURE`). Review every imported value. The
command prints this caveat on every run.

| Source | What is read | Limits |
|---|---|---|
| `--hwh FILE` | `SYSTEMINFO` (`DEVICE`, `PACKAGE`, `SPEEDGRADE`, `ARCH`, `NAME`); every `MEMRANGE` under the `MEMORYMAP` of a `MODULE` with `MODCLASS="PROCESSOR"` (`INSTANCE`, `BASEVALUE`, `HIGHVALUE`, `MASTERBUSINTERFACE`, `SLAVEBUSINTERFACE`, `MEMTYPE`, `ADDRESSBLOCK`) | Sets `fpga.part` to `device-package-speedgrade` and the FPGA domain's `arch`. The temperature grade is not in the handoff as far as we know, so an existing part string that the export does not contradict is kept. The address map goes to the sidecar as information; nothing in the generators uses it yet. Files over 64 MiB are refused |
| `--xsa FILE` | The `.hwh` inside the archive, then as `--hwh` | With several `.hwh` files the one marked `DEFAULT_BD` in `sysdef.xml` is used, else name one with `--hwh-member`. Members are read into memory, never extracted to disk; an archive with an unsafe `.hwh` member path (absolute, `..`, drive letter) is refused; the expanded size is limited to 64 MiB. Bitstreams and other members are ignored |
| `--dts FILE` | `/memory` nodes and the children of `/reserved-memory`: `reg`, `size`, `no-map`, `reusable`, `compatible`, labels. `#address-cells` and `#size-cells` of 1 or 2 | A reader for this subset only, not a device tree compiler. It handles comments, labels, nested nodes, hex and decimal cells, parenthesised integer expressions, `/bits/`, strings, byte strings, `&label { }` blocks, `/delete-node/` and `/delete-property/`. It does **not** run the C preprocessor and does **not** read included files: import the preprocessed source or a decompiled blob (`dtc -I dtb -O dts`). A non-empty `ranges` translation in `/reserved-memory` is not applied. A `.dtb` is refused |

XML is parsed with a parser that refuses any `DOCTYPE` or entity declaration, so external
entities and entity-expansion attacks are rejected rather than processed. Text taken from vendor
files is stripped of non-printable characters and length-limited before it is printed or stored.

An import refuses to write when the updated pack would fail validation (for example when two
regions would overlap), and it changes nothing without `--write`.

For AMD parts the design names the System Device Tree generator and Lopper as the eventual import
path. This version reads the handoff and a device tree source directly instead; it does not call
either tool.

## The rule against invented addresses

A pack never contains a hardware address that was not read from a file the user supplied.

- `wf pack new` writes `null` for every memory base, and SoC family templates have no field that
  could hold one.
- The only way a base enters a pack is `wf pack import --dts ... --region REGION=NODE --write`,
  which records the source file and its SHA-256.
- `wf pack validate` enforces it: outside host simulation, a non-null base must match a
  reserved-memory node recorded in the sidecar's bindings (P-034). A base typed or edited by hand
  fails validation.
- A pack above `illustrative` needs a base for every region behind a shared-memory link between
  different domains (P-021). Host simulation boards are exempt because their shared memory is
  POSIX shared memory with no fixed address.

Part strings are not addresses, but the same care applies. `zcu102` and `zcu111` carry part
strings written by hand from public board documentation (the ZCU111 carries an XCZU28DR-2FFVG1517E
device, written `xczu28dr-ffvg1517-2-e` in tool notation); neither was imported from an export,
and each pack's provenance says so. `linux_fpga_generic` describes no real board and keeps the
placeholder `UNSPECIFIED`.

## Validation rules

`wf pack rules` prints this list.

| Rule | Severity | Statement |
|---|---|---|
| P-001 | error | The pack matches `schemas/board-pack.schema.json` |
| P-002 | error | The pack id equals the file name without `.json` |
| P-003 | error | The pack file is readable JSON without duplicate keys |
| P-010 | error | Domain ids are unique |
| P-011 | error | Link endpoints reference existing domains |
| P-012 | error | At most one link per domain pair |
| P-013 | error | Every software domain has a self link offering an in-process transport |
| P-014 | error | In-process transports (`direct`, `local_queue`) appear only on self links |
| P-015 | error | AXI transports need exactly one FPGA endpoint (`axi_stream` also FPGA to FPGA) |
| P-016 | error | `rpmsg` links one linux domain and one rtos domain |
| P-017 | error | The `fpga` section exists exactly when an FPGA domain exists |
| P-018 | error | Memory regions reference existing domains |
| P-019 | error | Memory regions with known bases do not overlap |
| P-020 | error | A transport's qualification is not higher than the pack's |
| P-021 | error | Outside host simulation, a pack above illustrative has a base for every region behind an inter-domain `shm_ring` link |
| P-022 | error | Software domains with execution `target` name a C compiler |
| P-023 | warning | `rpmsg` should not be offered for the data class |
| P-024 | warning | `rpmsg` `max_payload_bytes` above 496 needs non-default RPMsg buffers |
| P-025 | error | A link offers each transport at most once |
| P-026 | error | Memory region ids are unique |
| P-027 | error | A domain's `os` fits its `kind` |
| P-028 | error | Outside host simulation, an inter-domain `shm_ring` link has a memory region shared by both domains |
| P-029 | warning | A memory region lists each domain once and is shared by a software domain |
| P-030 | warning | The pack's `soc_family` has a template under `packs/soc` |
| P-031 | warning | The pack's domains fit the SoC family template (kind and cluster) |
| P-032 | warning | `fpga.part` is a real part string, not the placeholder |
| P-033 | info | `qualified` needs hardware evidence that this tool cannot check |
| P-034 | error | Outside host simulation, a memory base is backed by an import record in the hardware sidecar |

Rules P-025 to P-034 go beyond the minimum set in the work-package brief; they were added because
the compiler or the honesty rules depend on them.

## Tests

`python3 -m pytest tests/packs -q` covers the schema and every rule with a passing and a failing
pack, scaffolding, the importers (including archive path and size attacks, XML entities, 1- and
2-cell device trees, dry run versus `--write`, and the diff), the acceptance suite with build and
run present, absent and failing, over-claim detection, and all packs in `packs/boards`. The tests
replace `wf build`, `wf run` and the generator backends with fakes, so they do not depend on the
other packages. `WF_PACK_E2E=1` enables one test that runs the real tool chain.

## Trust: a board pack is code you run

A board pack names the compiler and the flags that `wf build` executes (`toolchain.cc`, `cxx`,
`cflags`) and the program that `wf run` uses to start a cross-built executable (`runner`). Loading
a pack from someone else and building with it runs the tools it names, with your permissions.
Review a pack before you use it, as you would a build script.

The schema limits the damage a careless or hostile pack can do through text: tool names, flags,
transport implementation names and the FPGA part accept only letters, digits and a small set of
punctuation, and free text (name, description, provenance) cannot contain control characters,
`<`, `\`, `$`, `"` or comment delimiters. The same text rule applies to descriptions in a model.
These limits keep pack and model text from being emitted as C, CMake, TCL or HTML. They do not
make an untrusted compiler safe to run.
