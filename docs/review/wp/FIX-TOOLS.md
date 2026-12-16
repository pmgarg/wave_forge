# FIX-TOOLS: review notes n1, n6 (review 04) and R25 (review 02), host tooling

Status: done (quality pass after the time limit was lifted). Updated 20:55 UTC.

| Note | Was | Now | Closure |
|---|---|---|---|
| n1 schema migration | WONT FIX | FIXED | FULL for the v0.1 shape documented in baseline v0.2 (the v0.1 schema file itself is not in the repository) |
| n6 versioned components | WONT FIX | FIXED | FULL for library components (version, content hash, provenance record, drift check) |
| R25 shm leftovers hide leaks | WONT FIX | FIXED | FULL: a leak of the processes now fails `wf run` / `wf test`; runtime change not needed (see below) |

## n1: `wf migrate` (WF-MODEL-07)

What changed between 0.1 and 0.2: `git log` of `schemas/model.schema.json` starts at 0.2.0 (commit
12dacbc); the v0.1 `contracts/system.schema.json` was never committed. The differences are listed in
`baseline/WaveForge-v0.2/05-Metamodel.md` section 6 and `00-Changes-from-v0.1.md` section 4 (system
with profile -> standard; ports name messages -> interfaces; targets in the model -> board-pack
domains + placements; connection plugin -> deployment binding; component = definition + implementation
+ instance; one execution mode -> contexts/timers/handlers; static_bytes and target regions removed;
bare metal not in 0.2). The migration implements exactly that mapping.

- `host/wf/migrate.py` (new): `migrate_model()` is a pure function of the v0.1 document and the board
  pack it names; deterministic; never edits its input; keeps ids (a v0.1 component id becomes both the
  definition id and the instance id, so connection endpoints do not change); reports one line per
  change, including every default it had to insert (kind, priority, stack, overflow, class,
  transport). A connection that named no plugin gets a transport from the board pack's link between
  the two domains: `direct` into a passive receiver or `local_queue` on one target, else the first
  transport of the link that carries the class across processes (e.g. `axi_stream` apu->pl); no such
  transport stops the migration. What cannot be mapped without guessing stops it with an error (bare-metal targets,
  several boards, unknown keys/values/plugins, undefined messages). `migrate_and_validate()` runs the
  full `wf validate` on the result.
- `host/wf/commands/migrate.py` (new): `wf migrate <model> [--out FILE | --in-place] [--check] [--json]`.
  Default prints the migrated model on stdout and the report on stderr; the input is only overwritten
  with `--in-place` (`--out` naming the input is refused); nothing is written when the result does not
  validate. Exit 0 migrated/current, 1 `--check` and migration needed, 2 cannot migrate.
- `host/wf/model.py`: a 0.1.x model now gets ONE `E-SCHEMA-01` at `/schema_version` with the hint to
  run `wf migrate` (before: 30 structural schema errors).
- Fixture: `tests/compiler/fixtures/v01_loopback.model.json` (the v0.1 loopback shape: source,
  transform, passive loopback; regions, static_bytes, plugin, overflow `drop`).

## n6: versioned library components

- `library/components/*.json`: new top-level `"version": "1.0.0"` (semver) and `"hash": "sha256:..."`.
  `library_version` (the file-format version) is unchanged.
- `host/wf/library.py` (new): content hash = SHA-256 of the canonical JSON of the component (without
  its record) plus the interfaces its ports use and the messages they carry, sorted by id. Drift check,
  stamping.
- Provenance record in the model: optional `component.library = {name, version, hash}`
  (`schemas/model.schema.json`, marked FIX-TOOLS n6). Written when a component is copied from the
  library by the agent tool kernel (`host/wf/agent/catalogue.py`, `host/wf/agent/proposals.py`
  `add_component_from_library`) and by the Studio palette (`host/wf/service.py` serves library
  components with the record; the palette copies the component as served, no front-end change).
  Re-adding the same definition is not a conflict because the record is ignored in the comparison.
  `host/wf/agent/tools.manifest.json` re-pinned (`wf agent manifest --write`) for the two handler modules.
- `host/wf/commands/library.py` (new): `wf library check <model> [--library DIR] [--json]` (exit 1 on
  drift: library version or hash changed since the copy, entry gone, or a used library file whose
  stored hash is stale; local edits of the copy are reported but are not drift), `wf library list`,
  `wf library stamp [--check]`.
- Existing models stay valid (field optional); untracked components are listed as such.
- Studio front end: `studio/src/types.ts` (optional `library` on Component), `studio/src/modelOps.ts`
  (`mergeLibrary` ignores the record when it compares an existing definition), `studio/dist` rebuilt
  with `npm run build` (one line of studio.js changed). Tested by running modelOps.ts under node
  (`tests/studio/test_studio_library_record.py`).

## R25: shared-memory leftovers

Re-check: the finding says wf's own clean-up is right for a tool but "a leak in the processes would
be hidden unless that field is checked". It does not ask for a runtime change. The runtime side was
checked anyway:
- the owner of a ring removes its object in release() (`runtime/transports/wf_shm_ring.c`), and
  SIGINT/SIGTERM become an orderly stop that runs release() (`wf.h`, termination signals); children of
  wf get SIGTERM through PR_SET_PDEATHSIG when wf dies (`test_children_do_not_outlive_a_killed_wf`);
- unlinking right after the peer has mapped the object is NOT safe here: a peer re-attaches by name
  after an owner restart and a new owner takes over a dead owner's name (header comment and
  owner_create in wf_shm_ring.c); removing the name would break both;
- what is left is SIGKILL, a second SIGTERM (documented "ends without clean-up") and death by a
  signal; no handler can run for SIGKILL, and an object from a run without WF_RUN_ID (fixed name) is
  replaced by the next owner. So wf's removal is only needed on those paths.

Fix (so a leak is no longer hidden): `host/wf/buildsys.py` `leaked_shm()`: when no process was killed
or force-ended and none died from a signal, everything wf had to remove is a leak of the processes:
the run report gets `shm_leaked`, `ok` becomes false (so `wf run` exits 1 and `wf test` fails), and
`wf run` / `wf test` print `SHARED MEMORY LEAK ...`. Leftovers after a kill are still removed and listed
as before (`leftover_shm_removed`). Tested with interrupted runs (SIGINT and SIGTERM to wf: the
processes cleaned up themselves, wf removed nothing), with an object planted during a run that then
ends cleanly (`wf run` and `wf test` fail and name it; it is still removed), and with a process killed
by SIGKILL (its objects are removed and not called a leak).

## Files changed

New: host/wf/migrate.py, host/wf/commands/migrate.py, host/wf/library.py, host/wf/commands/library.py,
tests/compiler/test_migrate.py, tests/compiler/test_library_versions.py,
tests/compiler/fixtures/v01_loopback.model.json, tests/tooling/test_tooling_shm_leak.py,
tests/studio/test_studio_library_record.py.
Edited: host/wf/model.py, schemas/model.schema.json, host/wf/agent/catalogue.py,
host/wf/agent/proposals.py, host/wf/agent/tools.manifest.json, host/wf/service.py, host/wf/buildsys.py,
library/components/*.json (10 files: version + hash), studio/src/types.ts, studio/src/modelOps.ts,
studio/dist/assets/studio.js.

Note: `tests/compiler` did not exist before; it now holds the n1 and n6 tests.

## Tests (final runs, 21:40-21:55 UTC)

- `pytest tests/compiler -q`: 64 passed (n1: 37 in test_migrate.py, n6: 27 in test_library_versions.py).
- `pytest tests/tooling/test_tooling_shm_leak.py -q`: 6 passed (R25: leak rule, SIGINT and SIGTERM
  interrupted runs, planted object fails `wf run` and `wf test`, SIGKILL is not a leak).
- `pytest tests/studio/test_studio_v2.py tests/tooling -q`: 99 passed, 1 skipped, 7 failed in one run
  where `wf build` exited 6 while other packages were editing the runtime; the failed tests
  (`-k "dragged or linux_chain or heap_guard"`) passed when re-run.
- `pytest tests/agent tests/compiler tests/docs -q`: 466 passed.
- `pytest tests/core tests/studio/test_studio_library.py tests/studio/test_studio_library_record.py
  tests/studio/test_studio_service.py -q`: 463 passed.
- Earlier full runs showed agent ManifestError failures while other packages were editing
  host/wf/agent/tools.py and its pinned manifest; they passed after those packages re-pinned.
- The transceiver package has since bumped library/components/transceiver.json to 1.1.0 and
  re-stamped it with `wf library stamp`, which is the intended workflow.

## User-guide text (for docs/user-guide.md)

```
### Upgrading an old model (wf migrate)
A model written for schema 0.1 is refused by `wf validate` with a hint. Upgrade it with
`wf migrate old.json --out new.json` (or `--in-place`; without either the result goes to standard
output). The migration is deterministic, validates the result and lists every change it made,
including every default it had to insert; review those lines. `wf migrate --check` writes nothing
and exits 1 when a migration is needed. Bare-metal targets and models that span several boards
cannot be migrated automatically; the error says what to change first.

### Library versions (wf library)
Every library component (library/components/*.json) has a `version` and a content `hash`. A
component copied from the library (Studio palette or the assistant) records them in the model as
`"library": {"name", "version", "hash"}`. `wf library check model.json` lists the components whose
library entry changed since they were copied and exits 1 when there is drift; edits you made to the
copy are reported but are not drift. After changing a library component, bump its `version` and
run `wf library stamp`.

### Shared memory after a run
`wf run` removes shared-memory objects a run left behind. When every process ended through its own
clean-up, anything left is a leak of the processes: the run fails with `SHARED MEMORY LEAK` and the
report lists it under `shm_leaked`.
```
