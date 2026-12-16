# Contract requests from package P (board-pack SDK)

None of these blocks the pack SDK: each has a workaround that is in place and tested. They are
requests to the integrator, who owns the frozen files.

## P-1: a place in the pack schema for imported hardware facts (`schemas/board-pack.schema.json`)

**What.** Board-pack schema v0.1 has `additionalProperties: false` at the top level and no field
for facts read from a vendor export: the AXI address map of the hardware handoff, the
reserved-memory and memory nodes of the device tree, and a structured record of where each fact
came from.

**Why it matters.** `wf pack import` has to keep these facts somewhere. Generators will need them
too: the FPGA backend and the Linux-side AXI plugins cannot map a register block or a DMA without
the base address of the peripheral.

**Requested change.** Add optional top-level properties (existing packs stay valid):

```json
"hardware": {
  "type": "object", "additionalProperties": false,
  "properties": {
    "device": {"type": "string", "maxLength": 64},
    "address_map": {"type": "array", "maxItems": 4096, "items": {
      "type": "object", "additionalProperties": false,
      "required": ["instance", "base", "size_bytes"],
      "properties": {
        "instance": {"type": "string", "maxLength": 128},
        "base": {"type": "string", "pattern": "^0x[0-9A-Fa-f]{1,16}$"},
        "size_bytes": {"type": "integer", "minimum": 1},
        "master_bus_interface": {"type": "string", "maxLength": 128},
        "mem_type": {"type": "string", "maxLength": 32}}}}}},
"imports": {
  "type": "array", "maxItems": 16, "items": {
    "type": "object", "additionalProperties": false,
    "required": ["kind", "file", "sha256"],
    "properties": {
      "kind": {"enum": ["hwh", "xsa", "dts"]},
      "file": {"type": "string", "maxLength": 128},
      "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"}}}}
```

and, in `memory_regions[]`, an optional `"source": {"type": "string", "maxLength": 128}` naming the
device-tree node a base was imported from.

**Answer (integrator, 16 Dec 2026): accepted.** `schemas/board-pack.schema.json` has the optional
top-level `hardware` and `imports` objects exactly as requested (string fields also carry the
schema's text pattern) and the optional `memory_regions[].source`. Existing packs stay valid.
No generator reads them yet, and `wf pack import` still writes the sidecar below; moving the
importer onto the new fields is left to package P. Tests: `tests/packs/test_validate.py`
(`test_pack_schema_p1_p3_*`).

**Workaround in place.** A sidecar file `<pack directory>/hw/<id>.hw.json` holds the address map,
the device-tree facts, the region bindings and the source digests. The pack's free-text
`provenance` gets a note ` | import:<kind> <file> sha256:<digest>`. Rule P-034 uses the sidecar's
bindings as the import record of a memory base. Documented in `docs/board-packs.md`.

## P-2: `wf.model.list_packs` treats every `*.json` in a pack directory as a board pack (`host/wf/model.py`)

**What.** `list_packs` globs `*.json`, so a sidecar stored as `packs/boards/<id>.hw.json` (the
location the work-package brief suggested) would be listed by `wf packs` as a board `<id>.hw`
and shown as `INVALID`, and would reach any tool that lists boards through this function.

**Requested change (either one).** Skip names that contain a dot in the stem
(`if "." not in p.stem`), or state in the contract that only `<id>.json` with an id matching the
schema's id pattern is a pack.

**Workaround in place.** The sidecar lives one level down, in `packs/boards/hw/<id>.hw.json`,
which the glob does not reach. This is a deviation from the path named in the brief; the test
`test_import_hwh_write_updates_pack_and_sidecar` checks that the sidecar is not listed as a pack.

## P-3: the SoC family as a referenced, versioned pack (`schemas/board-pack.schema.json`)

**What.** A pack names its family only by the string `soc_family`. The design's four-level split
(SoC family, board, OS, toolchain) wants the family to be a versioned pack that the board pack
references, so that family-level facts (inter-core signalling, cache policy, platform layer) are
not copied into every board.

**Requested change.** When the split is implemented, add an optional
`"soc_family_version": {"type": "string"}` (or a `requires` block listing family, OS and toolchain
packs with versions) and let the compiler merge the family pack under the board pack.

**Answer (integrator, 16 Dec 2026): accepted in part.** The schema has an optional
`soc_family_version` (a version string), so a pack records which family template it came from.
The `requires` block and the compiler merging a family pack under the board pack are not done:
the four-level split is not scheduled, and the template workaround below stays the way to share
family facts.

**Workaround in place.** `packs/soc/<family>.json` is a template with its own small schema
(`packs/soc/schema/soc-family.schema.json`). `wf pack new` copies its structure into the board
pack and records the template digest in `provenance`; `wf pack validate` checks the pack's
domains against the template (P-030, P-031, warnings).

## P-4: a contract for what `wf build` does with a target board, and for the `wf run --json` report (`docs/contracts.md` section 7)

**What.** The acceptance suite calls `wf build OUT` and, for host simulation boards,
`wf run OUT --json`. The contract fixes the command lines but not (a) what `wf build` does and
returns for a deployment whose domains have execution `target`, and (b) which field of the
aggregated JSON report says pass or fail.

**Requested change.** State in section 7 that `wf build` cross-compiles (or compile-checks) target
domains and exits 0 on success and 3 when a required tool is missing, and that the `wf run --json`
report has a top-level `"status": "ok" | "failed"`.

**Workaround in place.** The suite treats exit code 0 of `wf build` as a passed cross-compile and
exit code 3 as not-available. For `wf run` it requires exit code 0 and, if the report has a
top-level boolean `passed`/`pass`/`ok`/`success` or a string `status`, that it is positive.
