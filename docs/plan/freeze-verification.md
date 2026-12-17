# Freeze verification: `showcase-final`

The showcase freeze is the git tag `showcase-final` on commit **3972e70** (17 December 2026),
on `main` (first developed on branch `claude/clever-heisenberg-72ubqw`). To publish the tag from a
clone: `git tag showcase-final 3972e70 && git push origin showcase-final`.

3972e70 is 23b82ae plus one change to `.github/workflows/tests.yml` (a Maven cache for CI); no
source, test or generator file differs between the two.

## Checks

| Check | Commit | Result |
|---|---|---|
| Clean clone (`scripts/verify_clean_clone.sh 23b82ae`): fresh clone, new virtual environment, third-party fetch scripts, then the steps below | 23b82ae | see below |
| - complete test suite (`pytest tests`) | 23b82ae | **2978 passed, 10 skipped, 0 failed** (34 min 42 s) |
| - `scripts/demo.sh host_linux` | 23b82ae | PASS |
| - SCA showcase, `host_linux` and `host_split`: generate, `wf build --strict`, `wf test --strict` | 23b82ae | PASS, PASS |
| - `sca_demo` on the showcase | 23b82ae | PASS: `SCA_DEMO_RESULT` status ok, 125 steps, 0 failed, 0 heap violations |
| - CORBA server and client on the showcase (omniORB) | 23b82ae | PASS: `RESULT ok` |
| GitHub Actions, 8 parallel shards plus the aggregate `tests` job (workflow run 49989971140) | 3972e70 | **all green**, 7 min 18 s |
| Demo run sheet (`docs/showcase/demo-run-sheet.md`) dry run from a clean directory | f31bd8e | every step as written: `sca_demo` 125 steps, CORBA 65 steps and a clean server log, `sca_split_demo` 38 steps, `host_full` PASS, the agent's apply refused as intended |
| Showcase video recorded from the tag (`scripts/showcase_video/make_video.sh`), every command run for real | 3972e70 | see `docs/showcase/video.md` |

The ten skips are tools or opt-in suites that the clean clone does not have or enable (for
example `WF_PACK_E2E` for the board-pack acceptance suite, and the official SCA 4.1 DTDs, which
cannot be stored in the repository: the clean clone validates against the third-party copy). The
skip reasons are printed at the end of every run (`-rs`).

## Failures seen on the way to the freeze, and what was done

| Where | What | Done |
|---|---|---|
| CI, runtime shard (f5adff3) | `test_ctl` liveness under ThreadSanitizer: timed from the wrong moment | Test fixed (f31bd8e); 88 TSan runs, 0 failures |
| Clean clone of f31bd8e | CORBA domain client counted 3 of 4 events: the last one was still in flight | Client waits for each event in the step that causes it (23b82ae) |
| CI, CORBA shard (23b82ae) | `test_jacorb_interop`: Maven hung downloading from Maven Central until the 15-minute timeout | Maven repository cached in CI (3972e70); the same test passed in the clean clone |
| CI, runtime shard (90d353b, after the tag) | `test_log_lock_freertos`: one 20-line timing check failed when more than two lines were preempted inside the console write | Test compares median times (test-only change, product code unchanged); 380 local runs, 200 with every CPU busy, 0 failures |

None of the three was a fault of the generated code or the runtime. They are also listed as KB-02
in `docs/known-issues.md`.

## What the freeze does not include

Hardware runs (review finding M8), the licence (M9, the owner's decision) and everything in
`docs/known-issues.md`.
