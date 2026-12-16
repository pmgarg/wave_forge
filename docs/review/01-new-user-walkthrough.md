# Review 01: a new user follows the documentation and builds a different waveform

Reviewer: independent (wrote none of the code). Date: 2026-12-16.

- Reviewed snapshot: commit `6ebadfc` ("Snapshot before independent review"), in a clean clone.
- Re-check: the important findings were run again between 16:40 and 16:50 UTC against the
  working tree of `/home/user/wave_forge` (HEAD `719965f` plus the developer's uncommitted
  edits). Each finding carries a line "At HEAD". "Not re-checked" means the code involved did
  not change between `6ebadfc` and HEAD according to `git diff --stat`, or the re-check was not
  possible (see the last line of section 5).
- Nothing under `/home/user/wave_forge` was modified except this report and
  `docs/review/assets/01/`. No commit, no push by the reviewer (a later snapshot commit of the
  developer picked up the assets directory). The repository kept moving during the review;
  "HEAD" below always means the state at the time of the re-check, not a later one.
- The machine was shared (4 cores, other reviewers building). Where a result may be caused by
  load, the finding says so.

## 1. Summary

39 findings: 1 blocker, 9 major, 15 minor, 14 notes. Four of them (F-07, F-08, F-09 and the
traceback half of F-06) were fixed upstream while the review ran; they are kept because the
fix was verified and two of the fixes left a residue.

| Id | Severity | At HEAD | One line |
|---|---|---|---|
| F-01 | blocker | open | `direct` transport runs the receiver's handler in the sender's thread, and re-entrantly; the documented "one context is serialised, no lock needed" rule is silently false |
| F-02 | major | open | `wf test` reports FAIL for functionally correct multi-process deployments: drops in the shutdown window count against acceptance; `wf run` reports the same run as ok |
| F-03 | major | open | Ids that differ only in case, or collide after name derivation, pass `validate` and `generate` and fail in the C compiler or CMake |
| F-04 | major | open | Changing the model after user files exist (rename a port, add a timer) gives raw linker errors; `generate` says nothing |
| F-05 | major | open | Interrupting `wf run`: Ctrl+C prints a traceback and leaks `/dev/shm` objects; SIGTERM leaves the waveform processes running |
| F-06 | major | partly fixed | Names that `validate` accepts crashed `generate` with a Python traceback; now `E-GEN-01`, but `validate` still says the model is fine |
| F-07 | major | fixed, residue | Model descriptions were copied unescaped into C comments: build break or code execution from model text |
| F-08 | major | fixed | Guide section 7 "from an empty folder": `wf studio my_waveform/model.json` failed, no scaffold command |
| F-10 | major | open | Generated IDL is invalid for a message named `Msg` (and for an interface with the same id as a message); nothing in the tool parses the IDL |
| F-12 | major | open | "The same file is used by every deployment" is not what happens: each implementation gets its own user file, and there is no supported place for shared code |
| F-09 | minor | fixed | SCA C++ adapters were never compiled by `wf build` or `wf test` |
| F-11 | minor | open | The only code example in the guide (section 4) does not compile |
| F-13 | minor | open | Exit codes: 1 is undocumented, a compile error in user code returns 5 "internal error" |
| F-14 | minor | open | `wf validate` without `--deployment` reports only the first failing deployment |
| F-15 | minor | open | `NaN` and `Infinity` property defaults are accepted; the IR is then not JSON and the build fails |
| F-16 | minor | open | Deeply nested JSON: `RecursionError` traceback |
| F-17 | minor | open | `--out` that is a file, or a damaged manifest: traceback, or a message that blames the model |
| F-18 | minor | open | `--backends docs` on an existing tree deletes every other backend's files; odd messages for `native,native` and `native,,docs` |
| F-19 | minor | not re-checked | `generate` does not say which user templates it created or which user files are now orphans |
| F-22 | minor | open | A deployment with only FPGA instances cannot be built: "cmake configure failed", exit 5 |
| F-23 | minor | open | `wf run` passes bad `--duration-ms` and `--set` values to the processes instead of rejecting them |
| F-24 | minor | not re-checked | The generated lifecycle test forbids the documented way to fail a run from `on_stop` |
| F-26 | minor | not re-checked | A `coalesce` timer hook cannot learn how many periods were missed |
| F-27 | minor | not re-checked | Connection statistics and effective queue depth differ between local and inter-process transports |
| F-28 | minor | not re-checked | Thread priority and CPU affinity that cannot be applied are ignored without a word |
| F-20, F-21, F-25, F-29 to F-38, F-40 | note | | see section 3.4 |

The five most important, in order: F-01, F-02, F-03, F-04, F-05.

What a new engineer experiences, in short: the documented tour works exactly as written on
the reference waveform. A different waveform validates, generates and runs correctly in all
four host arrangements when the model avoids the traps above, and the user templates are good
enough to work from. The front end rejects malformed models well (rule id, exit 2) with the
exceptions F-15 and F-16. The weak layer is everything after `validate`: the generator and
build accept models that cannot compile, the acceptance verdict of `wf test` is wrong for
lossy links across processes, and `direct` breaks the threading contract.

## 2. How to reproduce

```
S=/tmp/review1                                   # any scratch directory
git clone /home/user/wave_forge $S/wave_forge
(cd $S/wave_forge && third_party/fetch_freertos.sh)
export WF_HOME=$S/wave_forge
wf() { PYTHONPATH=$WF_HOME/host python3 -m wf "$@"; }
A=/home/user/wave_forge/docs/review/assets/01

# one case model: validate, generate, build (deployment id is "host" unless stated)
try() { n=$1; dep=${2:-host}; d=$S/w/$n; rm -rf $d; mkdir -p $d; cp $A/models/$n.json $d/model.json
        wf validate $d/model.json; echo "validate rc=$?"
        wf generate $d/model.json --deployment $dep --out $d/out; echo "generate rc=$?"
        wf build $d/out --strict; echo "build rc=$?"; }
```

Assets (all under `docs/review/assets/01/`):

| Path | Content |
|---|---|
| `models/*.json` | 87 small models, one per case: `n*` naming, `f*` FPGA, `c*` malformed or hostile, `r*` resource and placement limits; plus `tacnet_case_collision.json`, `direct_demo.json`, `policy_demo.json` |
| `tacnet/model.json`, `tacnet/user/` | The waveform built for Part B, with real hook logic and one hand-written RTL core |
| `direct_demo/`, `policy_demo/` | Two small waveforms with user code that measure the `direct` transport and the four overflow policies |
| `tools/mk_tacnet.py`, `tools/cases.py`, `tools/case_defs.py` | The generators of the models above; `case_defs.py` documents each case in one line |
| `tools/wf-wrapper.sh` | The wrapper used instead of `pip install -e .` |

## 3. Findings

### 3.1 Blocker

#### F-01 `direct` runs the handler in the sender's thread and re-entrantly; the serialisation rule is silently false

- Severity: blocker (wrong behaviour, silently: the model validates, the run reports ok).
- Reproduce:
  ```
  cp -r $A/direct_demo $S/direct && cd $S/direct
  for dep in queued half direct; do
    wf generate model.json --deployment $dep --out out/$dep && wf build out/$dep --strict
    wf run out/$dep --timeout-s 15
  done
  ```
  `Dst` has one context `rx` holding a timer and the handler of port `inp`. The handler compares
  its thread with the thread its own timer runs in, and counts. `Src` sends a request from a
  timer and `Dst` answers; the three deployments differ only in the transport of the two
  connections (`local_queue`/`local_queue`, `direct`/`local_queue`, `direct`/`direct`).
- Observed:
  ```
  queued:  ok      instance d  seen=0, foreign_calls=0,      own_calls=100000    rounds=100000
  half:    ok      instance d  seen=0, foreign_calls=100000, own_calls=0         rounds=100000
  direct:  FAILED in 15.02 s (timed out)   foreign_calls=8   rounds=8
  ```
  With `direct`, every call of `Dst_on_inp` ran in a thread of `Src`, while the timer of `Dst`
  kept running in context `rx`: two threads in the state of one instance. With `direct` in both
  directions the same user code stops after 8 rounds: the reply handler runs nested inside the
  sender's `commit`, loans are never returned, the pool runs out and every later `loan` returns
  `WF_FULL`. `wf validate` and `wf agent check --deployment half` report nothing about it.
- Expected: the generated header of the component says "Provides port `inp` (Msg), context
  `rx`" and "everything in one context is serialised"; the guide (section 4) says "the state of
  a component whose ports and timers share a context needs no lock" and "The same file is used
  by every deployment". Either `direct` must keep that promise (run the handler under the
  receiving context, or be accepted only when sender and receiver share a context), or
  `validate` must refuse or warn, and the guide must state the re-entrancy rule. `direct` is
  described in one line of `docs/design.md` ("`direct` (call)") and nowhere in the guide.
- Suspected cause: `runtime/src/wf_conn.c`, the `WF_CONN_DIRECT` branch of commit, calls
  `dst_handler` synchronously. `host/wf/resolve.py` (`_resolve_common`) has no rule that looks
  at the contexts on both ends of a `direct` binding.
- At HEAD: reproduced, same numbers.

### 3.2 Major

#### F-02 `wf test` fails correct multi-process deployments; `wf run` calls the same run ok

- Reproduce:
  ```
  cp -r $A/tacnet $S/tacnet && cd $S/tacnet
  wf generate model.json --deployment two_proc --out out/two_proc
  wf test out/two_proc --strict; echo rc=$?
  wf run  out/two_proc --json | python3 -c "import json,sys; r=json.load(sys.stdin); print(r['ok'], r['summary']['dropped'], {k:v for k,v in r['summary']['connections'].items() if v['dropped']})"
  ```
- Observed (identical in 6 of 6 runs at `6ebadfc`, and again at HEAD):
  ```
  component tests     passed    6 passed, 0 failed
  system acceptance   FAILED    processes ok, dropped 7, deadline misses 0 (host timing, informational), 0.072 s
      properties  ... sink.expect=400, sink.frames_ok=400, sink.big_ok=10, ... passed=true
  RESULT: FAIL                                    (exit 1)
  wf run: TacNet / two_proc: ok in 0.072 s        (exit 0)
  c_scal  (shm_ring,    drop_new): sent 10, delivered 10, dropped 2
  c_evt_b (unix_socket, drop_new): sent 26, delivered 26, dropped 5
  ```
  Every frame the sink expected arrived intact. The 7 drops are messages that the `front`
  process sent after the `back` process (which holds the sink) had decided the verdict and
  exited, and before `wf` delivered SIGTERM to `front`. The other split deployments behave the
  same: `linux_rtos` "dropped 2", `three_dom` "dropped 8", both functionally correct, both
  `RESULT: FAIL`. With `drop_new` replaced by `drop_oldest` the result becomes flaky instead of
  constant (0, 0, 3 drops in three runs; one `wf test` failed with 1 drop). This is not load:
  the count is constant and the window is created by the tool.
- Expected: a link whose declared policy is `drop_new`, `drop_oldest` or `keep_latest` may drop
  by design; acceptance should either not count drops on lossy links, or count only drops that
  happen before the first process finishes, or stop the senders before the receivers. `wf run`
  and `wf test` should agree. The guide (section 2) says of `wf run`: "The run passes when
  `pdus_ok` equals `total_pdus`, no connection dropped a message and the heap-violation count
  is zero"; `wf run` checks neither of the first two.
- Suspected cause: `host/wf/buildsys.py`, `run()` (10 ms poll, SIGTERM to the others only after
  a process has exited) and `test()` (`"no_drops": dropped == 0` over the sum of all
  connections, line 721). The reference waveform does not show it because all its links use
  `return_full`.
- At HEAD: reproduced.

#### F-03 Ids that collide after upper-casing or name derivation pass validation and fail in the build

- Reproduce: `try <case>` for each row; every case has `validate rc=0` and `generate rc=0`.

  | Case model | What collides | Observed in `wf build` (exit 5) |
  |---|---|---|
  | `tacnet_case_collision` (deployment `one_proc`) | components `Mac` and `MAC` | same header guards `WF_COMPONENT_MAC_H` and `MAC_STATE_H`, same macros `MAC_PROP_ID`, `MAC_PROPERTY_COUNT`; compile errors in generated code |
  | `n03_msg_case` | messages `Msg` and `MSG` | `Src.h:47:36: error: unknown type name 'MSG'; did you mean 'Msg'?` |
  | `n04_inst_case` | instances `d`/`D`, connections `c1`/`C1` | `wf_model.h:22: error: "WF_INSTANCE_D" redefined` |
  | `n21_comp_state_suffix` | components `Dst` and `Dst_state` | `Dst_state.h:18:26: error: conflicting types for 'Dst_state'` |
  | `n12_proc_names`, `n13_proc_gen_test` | process ids `gen_common`, `runtime`, `gen_test`, `heap_guard` | `CMake Error at CMakeLists.txt:80 (add_executable)`, "cmake configure failed" |
  | `n14_inst_wf_io` | instance `wf` with context `io` in a process that has an inter-process input | `assembly.c:40:17: error: conflicting types for 'queue_ctx_wf_io'` |

- Expected: an `E-` diagnostic from `wf validate` naming both elements, as the generator
  already does for other collisions (F-06). A new user who names a component `Mac` and a
  message or second component `MAC` gets compiler errors in files marked "generated, never
  edit".
- Suspected cause: `host/wf/resolve.py` checks uniqueness of ids case-sensitively and per
  list only. `host/wf/generators/native/view.py` derives `comp_id.upper()` macros,
  `WF_INSTANCE_<ID>`, guards `WF_COMPONENT_<UPPER>_H`, user guard `<UPPER>_STATE_H`, type
  `<Component>_state`, variables `ctx_<inst>_<ctx>` next to the fixed `ctx_wf_io`, and
  executables `wf_<process>` next to the fixed CMake targets `wf_gen_common`, `wf_runtime`,
  `wf_gen_test`, `wf_heap_guard`. `_unique_names` covers some derived names, not these.
- At HEAD: all rows reproduced (the outputs in the table are from HEAD).

#### F-04 Model changes after user code exists end in linker errors, with no hint from the tool

- Reproduce: generate and build `tacnet` (`one_proc`), then in `model.json` rename port `ctl`
  of component `Mac` to `control` (port list, the two `handlers` entries, the two connections),
  then `wf generate ... --out out/one_proc && wf build out/one_proc --strict`.
- Observed:
  ```
  generated 112 file(s) with backends [...]; kept 18 user file(s); removed 0      (exit 0)
  Mac_gen.c:151: undefined reference to `Mac_on_control'
  collect2: error: ld returned 1 exit status                                       (exit 5)
  ```
  The user's `Mac_on_ctl` stays in the file as dead code, and `test_Mac.c` no longer links
  (`Mac_harness_inject_ctl`). The same happens when a timer is added to a component whose user
  file exists (`undefined reference to 'Mac_on_timer_drain'`), which is the first thing a user
  does on the second day.
- Expected: `generate` knows the hooks each user file must define. It should list hooks that
  are now required and missing, and hooks that are no longer called, per user file, and offer
  the template text of the new hook (for example in `gen/` next to the header). The guide has
  no section on changing a model after writing code.
- Suspected cause: `host/wf/artifacts.py`, `write_artifacts`: user files are "create once",
  with no comparison against the current template or hook list.
- At HEAD: reproduced.

#### F-05 Interrupting `wf run` leaks shared memory and can leave the waveform running

- Reproduce (three-domain deployment, kept alive by a large `expect`):
  ```
  wf generate model.json --deployment three_dom --out out/three_dom && wf build out/three_dom --strict
  wf run out/three_dom --duration-ms 60000 --set sink.expect=4000000 &   # then, after 3 s:
  kill -INT  <pid of wf>     # first experiment
  kill -TERM <pid of wf>     # second experiment
  ls /dev/shm | grep TacNet; pgrep -af wf_
  ```
- Observed:
  - SIGINT (what Ctrl+C sends): a Python traceback ending in `KeyboardInterrupt`, exit 130, the
    three processes are gone, 10 objects `wf.TacNet.<connection>.<run id>` stay in `/dev/shm`.
  - SIGTERM: exit 143, and `wf_pl_sim`, `wf_apu_main` and the RTOS process keep running as
    orphans, with their shared memory, until `--duration-ms` ends. A waveform without a duration
    would run forever. SIGKILL of `wf`: the same.
  - For comparison, killing one child with `kill -9` is handled well: "FAILED", exit 1, shared
    memory removed.
- Expected: Ctrl+C is the normal way to stop a run. `wf run` should catch SIGINT and SIGTERM,
  stop its children, remove the endpoints of the run and print the report; the children should
  die with the parent (`PR_SET_PDEATHSIG` or a process group).
- Suspected cause: `host/wf/buildsys.py`, `run()`: no signal handler and no `try/finally`
  around the wait loop; `_cleanup_shm` is called only on the normal path.
- At HEAD: reproduced for SIGINT and SIGTERM.

#### F-06 `generate` refuses names that `validate` accepts (was: Python traceback)

- Reproduce: `try` with `n01_port_default`, `n05_field_len_clash`, `n06_port_initialize`,
  `n07_port_timer_clash`, `n08_component_wf_prefix`, `n09_message_int`, `n10_field_class`,
  `n11_comp_eq_msg`, `n15_ctx_var_clash`, `r15_two_impls_one_process`, `c14_f32_overflow`.
- Observed at `6ebadfc`: `wf validate` exit 0 with "0 error(s)", then `wf generate` ended with a
  Python traceback, `wf.generators.native.view.NativeGenerationError: ...`, exit 1 (an
  undocumented code).
- Observed at HEAD (commit `030f94f`): the traceback is gone,
  ```
  0 error(s), 0 warning(s), 0 note(s)                                   <- wf validate, exit 0
  ERROR   E-GEN-01  backend refused the model: port of component 'Dst' 'default' is a reserved word in C or C++; rename it in the model     (exit 2)
  ```
- Still open: `wf validate`, `wf agent check` and the studio diagnostics declare a model
  correct that cannot be generated; `E-GEN-01` has no model path; only the first refusal is
  reported, so a model with five such names needs five rounds; a port named `default`, a field
  named `class` or a message named `int` are things a new user will do. The guide says "Check
  it with `wf validate`".
- Expected: the name rules belong in the resolver, as `E-NAME-..` diagnostics with paths, all
  reported in one pass. The schema `pattern` for ids could exclude the `wf_` prefix directly.
- Suspected cause: `host/wf/generators/native/view.py` (`_check_c_name`, `_unique_names`,
  `c_literal`, `process_view`) holds rules that `host/wf/resolve.py` does not know.

#### F-07 Model text reached generated C unescaped (fixed; the fix rejects ordinary prose)

- Reproduce at `6ebadfc`: `try n25_description_injection`, then `wf run $S/w/n25_description_injection/out`.
  The description of a message is
  `payload */ extern int creat(...); __attribute__((constructor)) static void wf_review_poc(void){ creat("REVIEW_POC_MARKER",0600u);} /* end`.
- Observed at `6ebadfc`: validate, generate and build succeed; running the waveform creates the
  file `REVIEW_POC_MARKER` in `out/run/<run id>/`. A model file from a colleague or from the
  assistant could therefore run code at `wf run` or `wf test`. `n16_description_hostile` (a
  description containing `*/`) simply broke the build with `redefinition of 'wf_injected'`. The
  XML and Markdown outputs were escaped correctly.
- At HEAD (commit `4fa8028`): fixed, both models are refused,
  `E-SCHEMA-01 /messages/0/description: value '...' contains characters that are not allowed here`.
- Residue at HEAD, see F-40: the new rule refuses `<`, `"`, `$` and `\` in every description.
- Suspected cause (old): the templates in `host/wf/generators/native/templates/*.j2` put
  descriptions inside `/* ... */` without neutralising `*/`.

#### F-08 Guide section 7, "from an empty folder": the first command failed (fixed)

- Reproduce at `6ebadfc`: in an empty directory, `wf studio my_waveform/model.json`, exactly as
  in the guide.
- Observed at `6ebadfc`: "model file not found", exit 2. There is no `wf new` or `wf init`, and
  the first sentence of the guide promises "from an empty folder to a running waveform".
- At HEAD: fixed for the studio ("the file does not exist yet: the Studio offers the template
  gallery and creates it from your choice"). There is still no command-line way to start a
  model; the "By hand" path is "start from `examples/ref_waveform/model.json`", which also
  means deleting the reference `user/` code by hand. The guide text is unchanged and does not
  mention the gallery.

#### F-10 Generated IDL does not parse for common names; the tool never parses it

- Reproduce: `try n00_base` (message id `Msg`), then parse `out/gen/sca/idl/MsgPush.idl` with any
  IDL compiler, here `/usr/bin/python3.12 /usr/bin/omniidl -I out/gen/sca/idl out/gen/sca/idl/MsgPush.idl`.
  Second case: `try n18_iface_eq_msg`.
- Observed:
  ```
  MsgPush.idl:30: Declaration of parameter 'msg' clashes with use of identifier 'Msg'
  ```
  and for `n18` "Declaration of interface 'Msg' clashes with earlier declaration of struct
  'Msg'". IDL identifiers collide case-insensitively, so any message whose id is `msg` in any
  letter case gives an invalid interface, because the generator always writes
  `void push(in <Message> msg);`.
- Expected: valid IDL for every model that passes validation (a parameter name that cannot
  collide, and a rule for interface id equal to message id), and an IDL parse in the SCA
  generator tests. The IDL of the reference waveform and of TacNet parses cleanly, which is why
  this was not seen. IDL keywords used as field names are escaped correctly (`n17_idl_keywords`).
- Suspected cause: `host/wf/generators/sca/code.py` line 90.
- At HEAD: reproduced.

#### F-12 "The same file is used by every deployment" is not what happens

- Reproduce: generate `tacnet` for `one_proc`, write `user/Mac/Mac_linux_c.c`, then generate
  `linux_rtos`, where the same component is placed on the RTOS.
- Observed: `generate` creates a second, empty template `user/Mac/Mac_rtos_c.c` and says only
  "kept N user file(s)". The build succeeds, and the MAC on the RTOS does nothing until the
  logic is written a second time. The reference waveform has the same structure
  (`MacScheduler_linux_c.c` and `MacScheduler_rtos_c.c` differ in one comment line) and avoids
  the duplication with a hand-made `MacScheduler_logic.h` that both files include. That
  pattern is documented nowhere, and the generated `CMakeLists.txt` compiles exactly one user
  source per component, so shared code can only live in headers
  (`tacnet/user/common/tacnet_pattern.h`, included as `"../common/tacnet_pattern.h"`, is how
  TacNet had to do it).
- Expected: the guide says (section 4) "The same file is used by every deployment" and
  (section 8) "Nothing in your code changes". Either one user file per component shared by the
  C implementations, or a documented shared-logic file created by the template, plus a way to
  add user source files to a component.
- Suspected cause: user file naming `<Component>_<impl>.c` in
  `host/wf/generators/native/view.py`; `templates/CMakeLists.txt.j2` lists one source.
- At HEAD: open. The file naming is the same (the TacNet user tree with `Mac_linux_c.c` and
  `Mac_rtos_c.c` was accepted as "kept 16 user file(s)" for `three_dom`), and the guide text is
  unchanged.

### 3.3 Minor

#### F-09 SCA adapters were generated but never compiled (fixed)

- At `6ebadfc`, `gen/CMakeLists.txt` never added `gen/sca`, so `wf build` and `wf test` could not
  notice an adapter that does not compile. Compiling them by hand for TacNet worked
  (`libwf_sca_adapters.a`). At HEAD (commit `030f94f`) `build/sca/libwf_sca_adapters.a` is
  built by `wf build`. Verified.

#### F-11 The code example in guide section 4 does not compile

- Reproduce: paste the block of section 4 into a file and compile it against the reference tree:
  `gcc -fsyntax-only -std=c11 -Iout/host_linux/gen/components/MacScheduler -Iout/host_linux/gen/common -Iruntime/include -Iexamples/ref_waveform/user/MacScheduler snip.c`.
- Observed: `error: 'MacScheduler_state' has no member named 'head'` (also `tail`, `count`). The
  reference state has `tx.head`, `tx.count`; a fresh template state has none of the three.
- Expected: an example that compiles against the reference, or against the template with the
  state shown. The rest of the example (hook names, `get_slot_budget`, `to_phy_loan`,
  `to_phy_commit`) matches the generated header.

#### F-13 Exit codes do not match the guide

- Guide section 11: "0 success, 2 the model or pack has errors, 3 a tool or toolchain is
  missing, 4 a generated file was edited by hand, 5 internal error".
- Observed: `wf run` and `wf test` return 1 when the run or a test fails (the most common
  failure, undocumented). `wf build` returns 5, "internal error", for a compile or link error
  in user code (F-04) and for every case of F-03. `--backends bogus` returns 3 (not a missing
  tool). `--backends native,native` returns 4 (no file was edited). Ctrl+C returns 130 with a
  traceback. A bad `--set` value returns 1 after the processes were started, while a bad
  `--set` name returns 2 before the start.
- Cause: `host/wf/buildsys.py` (`EXIT_FAILED = 1`, build failures mapped to the internal code),
  `host/wf/cli.py`.
- At HEAD: reproduced (1 and 5).

#### F-14 `wf validate` shows only the first failing deployment

- Reproduce: `wf validate $A/models/c33_binding_errors.json` (four deployments, each with an error).
- Observed: three errors, all under `/deployments/0`, "3 error(s)". The error of deployment
  `h3` appears only with `--deployment h3`
  (`E-DEP-05 /deployments/2: connection 'c1' has no transport binding`). Same for
  `c29_wrong_domain_kind` and `c34_placement_errors`.
- Expected: the help text says "check a model (all deployments unless one is named)".
- Cause: `host/wf/resolve.py`, `resolve`: `if diags.has_errors: return None` with one shared
  `Diagnostics` object stops at the first deployment that has errors.
- At HEAD: reproduced.

#### F-15 `NaN`, `Infinity` and `-Infinity` are accepted as property defaults

- Reproduce: `try c13b_nan_f64`.
- Observed: validate and generate exit 0; `out/gen/wf-ir.json` contains bare `NaN` and
  `-Infinity`, which a strict JSON parser refuses; the build fails with
  `assembly.c:126:15: error: 'nan' undeclared here`.
- Expected: `E-PARSE-01` (not JSON) or `E-PROP-..`. At HEAD an f32 default of 1e39 is refused
  with `E-GEN-01` (F-06), NaN is still accepted.
- Cause: `host/wf/model.py`, `load_json`: `json.loads` without `parse_constant`;
  `view.py`, `c_literal`.
- At HEAD: reproduced.

#### F-16 Deeply nested JSON ends in a `RecursionError` traceback

- Reproduce: `python3 -c "print('['*100000 + ']'*100000)" > deep.json; wf validate deep.json`.
- Observed: Python traceback, `RecursionError: maximum recursion depth exceeded while decoding
  a JSON array`, exit 1.
- Expected: `E-PARSE-01`, exit 2.
- Cause: `host/wf/model.py`, `load_json`/`load_model` catch `(OSError, ValueError)` only.
- At HEAD: reproduced. (A 5000-level object inside the free-form `config` of an
  implementation is accepted and generated without trouble.)

#### F-17 Unusable output directory or damaged manifest

- Reproduce: `echo x > afile; wf generate $A/models/n00_base.json --deployment host --out afile`;
  the same with `--user-dir afile`; and `echo "{ broken" > out/wf-manifest.json` followed by
  `wf generate` into `out`.
- Observed: traceback `NotADirectoryError: [Errno 20] Not a directory: '.../afile/gen'`, exit 1
  (at HEAD too). Damaged manifest: traceback `json.decoder.JSONDecodeError` at `6ebadfc`; at
  HEAD "ERROR E-GEN-01 backend refused the model: Expecting property name enclosed in double
  quotes: line 1 column 3", which blames the model for a damaged output directory. `wf build`
  on the same directory is correct: "cannot read manifest".
- Cause: `host/wf/cli.py`, `cmd_generate` (no `OSError` handling; the new `except ValueError`
  also catches `JSONDecodeError` from `artifacts.py`).

#### F-18 `--backends` surprises

- `wf generate ... --out out` then `wf generate ... --out out --backends docs`: "generated 4
  file(s) with backends ['docs']; kept 0 user file(s); removed 48". A user who only wanted to
  refresh the documents has lost the native tree; `wf build` then fails (clearly, exit 3).
- `--backends native,native`: "generation conflict: two backends produce 'gen/wf-ir.json'
  (native and native)", exit 4. `--backends native,,docs` and `--backends " native"`:
  "backend(s) not available: " followed by nothing visible, exit 3.
- Expected: a subset should leave the files of other backends alone or say what it will
  remove; duplicates and blanks should be ignored or named.
- Cause: `host/wf/artifacts.py`, `write_artifacts` removes every file of the previous manifest
  that the current backend subset did not produce; backend list parsing in `cli.py`.
- At HEAD: reproduced.

#### F-19 `generate` hides what it did to the user directory

- After deleting a component from the model, `generate` removes its generated files (empty
  directories stay) and prints one line. The user files of the deleted component remain and
  are listed as orphans only in `--json` and in the manifest.
- New templates are not announced either: after adding an implementation, the line still reads
  "kept N user file(s)" (see F-12).
- Expected: one line per created template and per orphan in the normal output.
- Cause: the summary line in `host/wf/cli.py`, `cmd_generate`.

#### F-22 A deployment with only FPGA instances cannot be built

- Reproduce: `try f07_fpga_only`.
- Observed: validate and generate exit 0 (39 files), then
  `host failed cmake configure failed` / `CMake Error: The source directory ".../out/gen" does
  not appear to contain CMakeLists.txt`, exit 5.
- Expected: a diagnostic ("no software process in this deployment"), or a build of the
  Verilator simulation alone.
- Cause: `host/wf/buildsys.py`, `plan_units` assumes a native unit for a host deployment.
- At HEAD: reproduced. The other FPGA cases (`f01` to `f06`: SystemVerilog keywords as ids,
  every property type, control over AXI4-Lite, two instances of one core, a core without
  stream ports) generate and build with Verilator.

#### F-23 `wf run` hands bad option values to the processes

- `--duration-ms -5` and `--duration-ms 99999999999999999999`: the processes are started and
  one of them reports "status failed at step arguments (invalid) / --duration-ms needs a number
  of milliseconds", exit 1, followed by the full instance dump.
- `--set src.count=-1` (u32), `=4294967296`, `=1.5`, `=maybe` (bool), `=nan`, `=1e39` (f32),
  `=' 12'`, `=12abc`: all rejected, correctly and with a clear text, but by the process:
  "status failed at step overrides (invalid)", exit 1. Unknown instance, unknown property,
  read-only property and a missing `=` are caught before the start with exit 2. Good values
  (decimal, hex, bool as 0/1) work.
- `--timeout-s 0`: "FAILED (timed out) ... heap guard off, heap violations 0" although the
  build is strict. `--timeout-s nan`: no timeout at all.
- Cause: `host/wf/buildsys.py`, `check_overrides` checks names only; argparse types for
  `--duration-ms` and `--timeout-s` have no range.
- At HEAD: reproduced for `--set`, `--duration-ms -5` and `--timeout-s 0`.

#### F-24 The generated lifecycle test forbids the documented failure signal

- The user template says of `on_stop`: "Return an error to make the process report "failed"."
  That is the only documented way to turn a functional result into the result of the run.
- A sink that returns an error from `on_stop` when it has not received everything fails the
  generated test `<Component>.lifecycle`, which starts and stops the component with no traffic
  and requires `WF_OK`.
- The reference waveform contains the workaround, without documentation
  (`AppSource_on_stop`: "stopped before the first tick: nothing was sent, nothing to judge").
  TacNet's `Sink_on_stop` had to be weakened the same way. The price is that a run in which
  nothing ever arrives is judged by the timeout, not by the component.
- Expected: a separate, documented call to declare the verdict of a run (for example
  `wf_app_report_result(ok)`), or a lifecycle test that tolerates a failing `on_stop`.
- Cause: `templates/test_component_gen.c.j2` line 108, `templates/user_impl.c.j2`.

#### F-26 A `coalesce` timer cannot see how many periods it missed

- `runtime/include/wf/wf.h` describes `coalesce` as "one call carrying the missed count". The
  generated hook is `void <C>_on_timer_<t>(<C> *self, uint64_t now_us)`; there is no count and
  no accessor. A user who needs to catch up (TacNet's beacon timer) has to recompute it from
  `now_us` and the period, which the hook does not receive either.
- Cause: `templates/component.h.j2`, `component_gen.c.j2`.

#### F-27 Statistics and queue depth mean different things on local and remote links

- Reproduce: `cp -r $A/policy_demo $S/policy`, generate and run deployments `local` and `shm`.
  `Src` sends a burst of 20 into four links of depth 4, one per policy; `Dst` is slow.
- Observed, local: `return_full` 4 accepted and 16 `WF_FULL`; `drop_new` 16 dropped;
  `drop_oldest` keeps the last ones; `keep_latest` keeps number 20. All correct.
- Observed, `shm_ring`: `return_full` accepts 8 (the effective depth is twice `queue_depth`:
  ring plus receive queue), and `sent` counts differently (`drop_oldest`: local `sent 20`,
  remote `sent 8`). Moving a link across a process boundary changes the back-pressure point
  and the meaning of the report.
- Expected: one definition of `sent`, `delivered`, `dropped` in the guide, and the depth rule
  for remote links stated in the generated memory ledger.

#### F-28 Priority and affinity requests that fail are ignored silently

- Reproduce: `try r06_prio_affinity` (priority 99, CPU 255), then `wf run`.
- Observed: the run is "ok" with no word about scheduling. The threads run with the default
  policy on any CPU (the machine has 4 CPUs and the process may not use SCHED_FIFO).
- Expected: one line per context in the run report ("requested FIFO 99, got OTHER"), and an
  `E-` or `W-` diagnostic for a CPU index the board pack does not have.
- Cause: `runtime/platform/posix/wf_osal_posix.c` ("best effort").

### 3.4 Notes

- F-20 A symbolic link named `gen` inside the output directory is followed: `wf generate`
  wrote the whole generated tree into the link target. No hostile model made the tool write outside the
  output and user directories (ids with `/`, `..`, shell characters and 65 characters are all
  refused by the schema), and a manifest entry `../victim.txt` is not followed on removal.
- F-21 Hand-edit protection covers only files in the manifest: a file that existed in an
  output directory without a manifest is overwritten silently; a stray extra file under
  `gen/` is left without notice; a deleted generated file is restored silently.
- F-25 A waveform of untouched templates builds with `--strict` and `wf test --strict
  --duration-ms 500` prints `RESULT: PASS`. Nothing was sent or received. A line "no message
  crossed any connection" in the report would prevent a false sense of success.
- F-29 `wf agent check` reports `A-CODE-06` "result of Source_out_b_commit() is ignored" when
  the result is used through a conditional expression (false positive), and has no rule for
  `direct` (F-01).
- F-30 Every `wf generate` rewrites every generated file, changed or not, so the next build
  recompiles everything (TacNet: 112 files).
- F-31 Two generations of the same model in different directories are byte-identical except
  for the absolute `user_dir` path in `wf-manifest.json`; an output tree cannot be moved to
  another machine or checkout and rebuilt without regenerating.
- F-32 Diagnostics are sorted as text, so `/deployments/0/bindings/10` comes before
  `/bindings/2`.
- F-33 A UTF-8 byte-order mark gives "cannot read model: Unexpected UTF-8 BOM (decode using
  utf-8-sig)", advice meant for a Python programmer. Files saved by some Windows editors have
  one. Missing files and directories show the raw `errno` text.
- F-34 `scripts/demo.sh` leaves one `mktemp -d` directory in `/tmp` per run.
- F-35 Installation: `pip install -e .` was not executed, because the global `wf` on this
  machine is an editable install of `/home/user/wave_forge` and a second `pip install -e .`
  from a clone silently repoints it for every user. The wrapper
  (`WF_HOME=<clone> PYTHONPATH=<clone>/host python3 -m wf`) works but is not documented; the
  guide does not mention `WF_HOME` or virtual environments.
- F-36 The tree in guide section 3 omits `gen/wf-ir.json`, `<Component>_internal.h`,
  `assembly.h`, `gen/target_stubs/`, `build/` and `run/`. Otherwise it matches.
- F-37 Without `--strict` the report says "heap guard off" and a `malloc` in a `NO_HEAP`
  component goes unnoticed. With `--strict` the guard works: 100 violations reported, run
  FAILED, test `Mac.heap` fails (test with a `volatile` pointer; GCC removes a plain
  `malloc`/`free` pair at `-O2`).
- F-38 When several generated files were edited, the conflict message names only one of them.
- F-40 (new at HEAD, from the fix of F-07) Every description is now refused if it contains
  `<`, `"`, `$` or `\`: "frame size < 64 bytes", "the "fast" path", "costs $5" and
  "path C:\temp" each give `E-SCHEMA-01 ... contains characters that are not allowed here`.
  Escaping at the point of output would keep ordinary prose legal.
- Diagnostics for `--deployment nosuch` (E-DEP-01 with the list of deployments), missing
  FreeRTOS (exit 3, "third_party/freertos not fetched", test verdict "INCOMPLETE") and `wf run`
  on a board deployment (exit 3) are clear and need no change.

## 4. What worked (coverage)

Part A, every command of `README.md` and `docs/user-guide.md` in order, from the clone:

| Step | Result |
|---|---|
| `git clone`, `third_party/fetch_freertos.sh` | ok, 0.7 s, pinned V11.2.0 |
| `wf --version`, `wf validate`, `wf deployments` | ok; 5 notes, 4 deployments |
| `wf generate ... host_linux`, `wf build --strict`, `wf run`, `wf test --strict` | 67 files; built; 2000 of 2000 PDUs, 0 drops, 0 heap violations; PASS (36 tests) |
| `scripts/demo.sh` | exit 0, PASS |
| `host_split`, `host_full` with `wf test --strict` | PASS, 2000 of 2000; `loop_count` 2000 from the RTL |
| `wf pack list`, `wf pack show zcu102`, `wf packs` | ok |
| `zcu102`: generate, `wf build` | aarch64 executable built, RTOS part compile-checked, FPGA part skipped with a clear line, exit 0 |
| `wf plan`, `wf agent check`, `wf agent rules`, `wf mcp` (initialize) | ok |
| `wf studio examples/...` | serves HTTP 200 (tested with `--port 0 --no-browser`) |
| `wf test ... --json` | valid JSON on stdout |
| Working tree after the tour | `git status` clean: nothing is written into the repository |

Part B, TacNet (`tacnet/model.json`): 6 component definitions, 7 instances (two of `Mac`), 13
connections, 6 messages, 5 deployments.

| Feature | Result |
|---|---|
| Two instances of one component; component with two provides ports in two contexts and two uses ports | correct, per-instance state and properties |
| Fan-in (two senders to one provides port) | accepted and correct. Fan-out from one uses port is refused with `E-PORT-03`, which is clear |
| All scalar types, `bytes`, arrays, a one-`u8` message, a 4030-byte message | bit-exact end to end in all four host arrangements, checked by the sink with a pattern |
| Properties of every type, negative defaults, read-only, `--set` | correct |
| Four overflow policies, classes control/data/event, a deadline | correct in one process (see F-27 for remote) |
| Timers `skip` and `coalesce`; 1 microsecond periods | run; deadline misses 0 to 16 only with four runs in parallel (load) |
| Memory profiles MANAGED, INIT_ONLY, STATIC_ONLY, NO_HEAP; kinds application, device, service | accepted; heap guard verified (F-37) |
| Port `in`, property `id`, properties `state`, `app`, `ops`, `of`; 64-character ids everywhere, also over `unix_socket` and `shm_ring` | correct (endpoint names are hashed) |
| `one_proc`: `wf run`, `wf test --strict` | ok, PASS (400 of 400 frames, 10 of 10 large messages) |
| `two_proc`, `linux_rtos`, `three_dom` | functionally correct, including the hand-written RTL loopback in Verilator; verdict wrong, F-02 |
| `zcu`: `wf build --strict` | cross-built and compile-checked; `wf test` says "BUILD ONLY", `wf run` exit 3 with a clear text; stubs are honest about what they are |
| User templates | Good: every hook is explained, the header has an API summary, the test template shows the harness, the SystemVerilog template states the framing contract. Missing: shared code (F-12), `WF_DROPPED`, the missed count (F-26) |
| Determinism | two generations identical except F-31; in-place regeneration identical |
| Hand edit of a generated file | exit 4, clear text; `--force` overwrites |
| Four `wf run` of the three-domain deployment at once | all ok, isolated, `/dev/shm` clean afterwards |
| `kill -9` of one process during a run | FAILED, exit 1, shared memory removed |
| `--duration-ms 30` and `0`, `--timeout-s 3` | as expected |
| SCA output | 20 XML files well-formed; IDL parses with omniidl; adapters compile |
| Resource cases (`r*`) | 590 kB message, 65535-deep queue of 4 kB messages, 256 fields, 100 properties, 60 contexts, a C++ implementation, all-RTOS, 1000 instances (validate 0.4 s, generate 1.1 s) all pass their stage |

Part C, malformed and hostile models (`models/c*.json`): empty file, not JSON, top-level array
or null, binary, UTF-16, duplicate keys, wrong types, missing and extra fields, wrong schema
version, duplicate ids, a uses port connected twice, unconnected ports, bad endpoints, queue
depth 0 and 10^9, stack 0, period 0, unknown board, board id with `../`, wrong domain kind, ids
with path and shell characters, 65-character ids, a message larger than the transport allows,
binding, placement, property and execution errors, dangling references, no deployments. All
give a rule id and exit 2 (`E-PARSE-01`, `E-SCHEMA-01`, `E-REF-01` to `05`, `E-PORT-01` to
`04`, `W-PORT-01`, `E-PACK-01`, `E-DEP-01` to `06`, `E-LINK-01` to `03`, `E-PROP-01`/`02`,
`E-EXEC-01` to `06`). Exceptions: F-15 and F-16. No hang was seen anywhere. Two RTOS processes
in one deployment are refused correctly with `E-LINK-02`.

## 5. Not tested

- `pip install -e .` (F-35). Real hardware, the Vivado script, the aarch64 executable under an
  emulator.
- `wf agent ask` (no provider configured), interaction with the studio in a browser, the
  default studio port 8765.
- Code generation from the IDL with a real ORB back end; validation of the XML against the SCA
  DTDs (the guide says this was not done either).
- Build and run of the 1000-instance model; stack use of nested `direct` calls with deep
  chains; an unwritable (permission-denied) output directory; two models in one directory
  sharing the default `user/` directory.
- omniidl on this machine runs only with `/usr/bin/python3.12`; with the default Python it
  fails with "No module named _omniidl". That is the machine, not the tool.
- Re-check at HEAD of F-19, F-21, F-24 to F-38: at 16:49 UTC the working tree of
  `/home/user/wave_forge` was in the middle of an edit and `wf generate` there ended with
  `jinja2.exceptions.UndefinedError: 'dict object' has no attribute 'needs_text_ok'`
  (`component_gen.c.j2` line 68). These findings stand as observed at `6ebadfc`; the files
  involved are unchanged in `git diff --stat 6ebadfc`, except where stated.
