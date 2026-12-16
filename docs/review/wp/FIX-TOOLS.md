# FIX-TOOLS: review notes n1, n6 and R25 (host tooling)

Status: in progress (updated 20:30 UTC).

## n1: schema migration — FIXED (code + tests)

- `host/wf/migrate.py` (new): pure, deterministic migration of a 0.1.x model to the current schema
  (0.2.0). The v0.1 schema file is not in the repository; the v0.1 shape is taken from baseline v0.2
  `05-Metamodel.md` section 6 and `00-Changes-from-v0.1.md` section 4 and documented in the module.
- `host/wf/commands/migrate.py` (new): `wf migrate <model> [--out FILE | --in-place] [--check] [--json]`.
- `host/wf/model.py`: a 0.1.x model now gets one E-SCHEMA-01 error with the hint to run `wf migrate`.
- Tests: `tests/compiler/test_migrate.py`, fixture `tests/compiler/fixtures/v01_loopback.model.json`.
