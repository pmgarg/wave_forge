# Responses to the independent reviews

This file answers every finding of four reviews:

- `01-new-user-walkthrough.md`: F-01 to F-38 and F-40 (the review has no F-39), the closing note,
  and the guide items collected in plan item REV-01-DOC.
- `02-runtime-and-generated-c.md`: R1 to R25 and G1 to G7.
- `04-requirements-and-claims.md`: B1, B2, M1 to M10, m1 to m13, and the notes n1 to n9.
- `05-sca-and-fpga.md`: S-01 to S-16, F-01 to F-13 (FPGA part), and R-1 to R-6 (found and fixed
  during that review).

Review 03 (security) is answered by plan items REV-S1 to REV-S6 and is not repeated here.

Statuses:

| Status | Meaning |
|---|---|
| FIXED | The behaviour or text the finding asked for is in the repository and a test or check shows it |
| PARTLY FIXED | Part of it is done; the row says what is missing |
| OPEN | Not done yet |
| WONT FIX | Not changed, for the reason given (this includes notes where the reviewer confirmed that the behaviour holds) |
| OWNER DECISION | Needs a decision by the product owner |

How the statuses were decided. Each status was checked against the code in the working tree
(grep and read), not taken from a commit message. The plan tracker
(`python3 scripts/verify_plan.py`, quick mode, output in `docs/plan/tracker.md`) maps findings to
plan items `REV-01-*`, `REV-02-*`, `REV-04-*` and `REV-05-*`; where a plan item groups several
findings ("MIN", "DOC") each finding was checked on its own. Where the tracker says DONE but
reading the code shows less, the row says so (S-02, S-03). Test names refer to the test package
runs of 16 December 2026, 18:00 to 18:40 UTC, one package at a time; the counts are in
`docs/status.md`.

Last update: 16 December 2026, 18:32 UTC.

## Summary

<!-- summary -->
| Review | FIXED | PARTLY FIXED | OPEN | WONT FIX | OWNER DECISION | Total |
|---|---|---|---|---|---|---|
| 01 | 37 | 2 | 0 | 1 | 0 | 40 |
| 02 | 24 | 3 | 1 | 4 | 0 | 32 |
| 04 (blockers and majors) | 6 | 2 | 2 | 1 | 1 | 12 |
| 04 (minors) | 11 | 1 | 1 | 0 | 0 | 13 |
| 04 (notes) | 0 | 0 | 0 | 9 | 0 | 9 |
| 05 (sca) | 8 | 4 | 6 | 4 | 0 | 22 |
| 05 (fpga) | 9 | 1 | 0 | 3 | 0 | 13 |
| all | 95 | 13 | 10 | 22 | 1 | 141 |
<!-- /summary -->

## Review 01: new user walkthrough

| id | status | what changed | evidence |
|---|---|---|---|
| F-01 | FIXED | `direct` is accepted only when it cannot break the one-context-serialised rule: the receiver must be passive (no timer, no other queued input), have one sender in one context, and no `direct` cycle. Rules in `host/wf/rules_deploy.py` (`E-LINK-04`, `E-LINK-05`, `E-LINK-06`) | REV-01-F01 DONE; `tests/core/test_review01_rules.py::test_direct_refused_when_receiver_has_a_timer`, `test_direct_cycle_is_refused`, `test_reviewer_direct_demo`; `wf validate docs/review/assets/01/models/direct_demo.json --deployment half` exits 2 |
| F-02 | FIXED | `wf test` and `wf run` judge drops by the declared policy: drops on a lossy link (`drop_new`, `drop_oldest`, `keep_latest`) do not fail acceptance; shutdown stops the senders first. `host/wf/buildsys.py` | REV-01-F02 (slow check); `tests/tooling/test_tooling_run.py::test_tacnet_split_deployments_pass_every_time`, `test_drops_are_judged_by_the_declared_policy` (tooling: 64 passed, 1 skipped) |
| F-03 | FIXED | Ids that collide by case or after name derivation (header guards, macros, `<C>_state`, context variables, CMake targets) are `E-NAME-*` errors in `wf validate`. `host/wf/rules_names.py` | REV-01-F03 DONE; `test_review01_rules.py::test_name_rules`, `test_process_id_equal_to_a_build_target`, `test_context_variables_of_two_instances_collide`, `test_instance_wf_with_context_io_and_an_inter_process_input` |
| F-04 | FIXED | `wf generate` compares each user file with the hooks the model now needs, lists missing and dead hooks per file and writes the new hook text next to the generated header. `host/wf/artifacts.py`, `host/wf/cli.py` | REV-01-F04 DONE; `tests/tooling/test_tooling_generate.py::test_renamed_port_is_reported_per_user_file`, `test_added_timer_is_reported_with_its_template`, `test_hook_detection_reads_c_not_text` |
| F-05 | FIXED | `wf run` and `wf test` catch SIGINT and SIGTERM, stop the processes in order, remove shared memory and print the report; children die with `wf`. `host/wf/buildsys.py` | REV-01-F05 DONE; `test_tooling_run.py::test_interrupted_run_stops_everything_and_reports`, `test_children_do_not_outlive_a_killed_wf`, `test_a_process_that_ignores_the_stop_request_is_ended_and_cleaned_up` |
| F-06 | FIXED | The generator's name rules moved into the resolver as `E-NAME-*` diagnostics with model paths, all reported in one pass. `host/wf/rules_names.py` | REV-01-F06 DONE; `test_review01_rules.py::test_every_generator_refusal_is_a_validation_error`, `test_all_name_errors_are_reported_in_one_pass`, `test_reserved_words_match_the_native_generator` |
| F-07 | FIXED | Fixed before the review ended; the residue is F-40. Descriptions are escaped at output (`c_string` and comment neutralisation in `host/wf/generators/native/view.py`) | REV-S1 (security review C-1); `tests/core/test_compiler.py` "frame size < 64" case; `wf validate docs/review/assets/03/poc_model_c_comment_injection.json` exits non-zero |
| F-08 | FIXED | `wf studio <new path>` opens the template gallery and creates the model from the choice; the guide describes it (`docs/user-guide.md`, "template gallery") | REV-01-DOC check on "template gallery"; REV-04-M2 DONE; tests/studio template tests |
| F-09 | FIXED | Fixed during the review (reviewer verified): `wf build` builds `build/sca/libwf_sca_adapters.a` | `tests/sca` adapter build tests; status `docs/status.md` |
| F-10 | FIXED | IDL parameter names cannot collide with type names; an interface id equal to a message id is refused or renamed. `host/wf/generators/sca/code.py` | REV-01-F10 DONE; `tests/sca/test_sca_code.py::test_idl_names_cannot_collide`, `test_all_generated_idl_compiles_with_omniidl` |
| F-11 | FIXED | The section 4 example of `docs/user-guide.md` now uses the reference state (`tx.items`, `tx.head`, `tx.count`) | Example extracted from the guide and compiled at 18:13 UTC with `gcc -std=c11 -Wall -Wextra -Wpedantic -Werror -fsyntax-only` against a freshly generated `host_linux` tree and `examples/ref_waveform/user/MacScheduler`: exit 0 |
| F-12 | FIXED | The generated CMake compiles every `.c` file in `user/<Component>/` into the component except tests and other implementations' hook files (`wf_shared_user_sources` in `host/wf/generators/native/templates/CMakeLists.txt.j2`); `wf generate` creates `user/<Component>/<Component>_logic.h` from `user_logic.h.j2`, included by every hook file; the guide subsection "Logic shared by several implementations" and `gen/README.md` document it | REV-01-F12; `tests/native/test_shared_user_sources_are_compiled_and_other_implementations_are_not`, `test_showcase_modem_shares_logic_between_linux_and_rtos` |
| F-13 | FIXED | One exit-code table, implemented and documented: 1 run or test failed, 6 build failed, 130/143 interrupted. `host/wf/buildsys.py`, `host/wf/cli.py`, `docs/user-guide.md` "Exit codes" | REV-01-F13; `test_tooling_run.py::test_exit_code_table_is_complete`, `test_compile_error_in_user_code_is_exit_6_with_a_hint`, `test_link_error_and_generated_code_error_are_told_apart` |
| F-14 | FIXED | `wf validate` without `--deployment` judges every deployment on its own and reports all errors | REV-01-F14 DONE; `test_review01_rules.py::test_validate_reports_every_deployment`, `test_validate_cli_reports_errors_of_all_deployments_f14` |
| F-15 | FIXED | `NaN`, `Infinity` and `-Infinity` are refused at parse (`parse_constant` in `host/wf/model.py`) | REV-01-F15 DONE; `test_review01_rules.py::test_nan_and_infinity_are_refused_at_parse`, `test_non_finite_value_in_a_model_built_in_memory` |
| F-16 | FIXED | Deep nesting is `E-PARSE-01`, exit 2, no traceback (`host/wf/model.py`) | REV-01-F15 DONE (second check: 100000 nested arrays exit 2); `test_review01_rules.py::test_deep_nesting_is_a_parse_error` |
| F-17 | FIXED | `--out` or `--user-dir` that is a file, an unwritable directory and a damaged manifest each get their own message and an argument-error exit code | REV-01-F17 DONE; `test_tooling_generate.py::test_output_that_is_a_file_is_an_argument_error`, `test_unwritable_output_directory_is_an_argument_error`, `test_damaged_manifest_has_its_own_message` |
| F-18 | FIXED | A backend subset leaves the files of the other backends alone; duplicates and blanks in `--backends` are argument errors that name the value | `test_tooling_generate.py::test_backend_subset_leaves_the_other_backends_alone`, `test_bad_backend_lists_are_argument_errors` |
| F-19 | FIXED | `generate` names each created template and each orphaned user file in its normal output | `test_tooling_generate.py::test_deleted_component_and_new_templates_are_named` |
| F-20 | FIXED | A symbolic link named `gen`, or a linked directory inside the trees, is never followed | `test_tooling_generate.py::test_a_symlinked_gen_is_never_followed`, `test_a_symlinked_directory_inside_the_trees_is_never_followed` |
| F-21 | PARTLY FIXED | A `gen/` without a manifest is not overwritten; stray files under `gen/` are mentioned and left. A deleted generated file is still restored without a word | `test_tooling_generate.py::test_gen_without_manifest_is_not_overwritten`, `test_stray_files_under_gen_are_mentioned_and_left` |
| F-22 | FIXED | A deployment with only FPGA instances gets a resolver diagnostic, and the FPGA model limits are resolver rules | REV-01-F22 DONE; `test_review01_rules.py::test_deployment_without_software_is_a_warning`, `test_fpga_rules_mirror_the_backend` |
| F-23 | FIXED | Option ranges and `--set` values are checked by `wf run` before any process starts, with the same rules as the generated parser | REV-01-F23 DONE; `test_tooling_run.py::test_out_of_range_options_are_refused_by_the_parser`, `test_bad_set_values_are_refused_before_anything_starts`, `test_value_rules_match_the_generated_parser` |
| F-24 | FIXED | `wf_app_report_result(app, ok, reason)` declares the verdict of a run; the generated life-cycle test no longer has to fail on it (`runtime/include/wf/wf.h`) | REV-01-F24 DONE; `test_tooling_run.py::test_a_component_can_declare_the_verdict_without_failing_its_lifecycle_test`; `runtime/tests/test_verdict.c` |
| F-25 | FIXED | A run in which no message crossed any connection is not reported as a pass | REV-01-F25 DONE; `test_tooling_run.py::test_untouched_templates_are_not_a_pass` |
| F-26 | FIXED | `wf_timer_call_missed()` tells a handler how many periods the current call stands for | REV-01-F26 DONE; `runtime/tests/test_context.c` (missed count seen by the handler) |
| F-27 | PARTLY FIXED | One definition of `sent`, `delivered`, `dropped`, `full` for every link kind, and the depth rule for remote links (three stages), in `runtime/README.md` "Stats". The same traffic now gives the same `sent` on local and remote links. Not yet in the user guide or the generated memory ledger | `runtime/README.md` lines 275 to 300; tests/runtime |
| F-28 | FIXED | Each context reports requested and effective scheduling in the run report (`sched`, `sched_as_requested`); an affinity outside the CPUs of the domain is a diagnostic | REV-01-F26 DONE (`wf_context_sched_str`); `test_review01_rules.py::test_affinity_outside_the_cpus_of_the_domain`; `WF_RESULT` of the showcase run in `docs/status.md` |
| F-29 | FIXED | No false positive on a send result used in a conditional; a rule for the `direct` transport | REV-01-F29 DONE; tests/agent "conditional" case |
| F-30 | FIXED | An unchanged generation touches no file | `test_tooling_generate.py::test_unchanged_generation_touches_no_file_and_manifest_stays_exact` |
| F-31 | FIXED | The manifest also stores the user directory relative to the output directory, so a tree with its user directory beside it can be moved | `test_tooling_generate.py::test_a_tree_with_its_user_directory_beside_it_can_be_moved`; `host/wf/artifacts.py::stored_user_dir` |
| F-32 | FIXED | Numeric path segments sort as numbers | `test_review01_rules.py::test_diagnostics_sort_numeric_path_segments_as_numbers` |
| F-33 | FIXED | A UTF-8 byte-order mark is accepted; missing files and directories get plain messages | `test_review01_rules.py::test_utf8_bom_is_accepted`, `test_plain_parse_messages`, `test_missing_file_and_directory` |
| F-34 | FIXED | `scripts/demo.sh` removes its temporary directory | `test_tooling_run.py::test_demo_script_leaves_no_temporary_directory` |
| F-35 | FIXED | The guide documents a virtual environment and `WF_HOME` for a second checkout | REV-01-DOC check on `WF_HOME`; `docs/user-guide.md` installation section |
| F-36 | FIXED | The section 3 tree of the guide now lists `gen/wf-ir.json`, `<Component>_internal.h`, `assembly.h`, `gen/sca/framework`, `gen/sca_corba`, `target_stubs/`, `build/` and `run/<run id>/` | `docs/user-guide.md` section 3, read at 18:13 UTC |
| F-37 | FIXED | Without `--strict` the report says "heap guard off: heap use not measured" instead of 0 | REV-04-M4 DONE; `test_tooling_run.py::test_heap_is_not_reported_when_it_was_not_measured`; `host/wf/buildsys.py` line 1242 |
| F-38 | FIXED | The conflict message lists every hand-edited generated file | `test_tooling_generate.py::test_every_hand_edited_file_is_listed` |
| F-40 | FIXED | Ordinary prose in descriptions is accepted again; text is escaped where it is written (C comments, strings, XML, Markdown) | REV-01-F40 DONE; `tests/core/test_compiler.py` "frame size < 64" case |
| closing note | WONT FIX | Reviewer found the diagnostics for an unknown deployment, a missing FreeRTOS checkout and `wf run` on a board deployment clear; nothing to change | review 01, section 3.4, last bullet |

Plan item REV-01-DOC (compiling example, empty folder, install without repointing, complete
tree, model evolution, Ctrl+C) is covered by F-08, F-11, F-35, F-36 and the guide sections
"Changing a model" and "Exit codes"; its state is the tracker's.

## Review 02: runtime and generated C

| id | status | what changed | evidence |
|---|---|---|---|
| R1 | FIXED | `link_state` reads the peer state before the epoch; a mismatch seen while the generation changes is `WF_UNAVAILABLE`, not `WF_VERSION`. `runtime/transports/wf_shm_ring.c` | REV-02-R1 DONE; `runtime/tests/test_review02_transports.c::test_r1_first_attach_loses_nothing`, `test_r1_owner_never_sees_version_on_first_attach` |
| R2 | FIXED | A refused service token stays owed to a queued message; accounting is exact with an undersized context queue. `runtime/src/wf_mq.c` | REV-02-R2 DONE; `runtime/tests/test_review02_local.c::test_r2_return_full`, `test_r2_drop_new`, `test_r2_drop_oldest`, `test_r2_keep_latest`, `test_r2_refused_token_is_exact` |
| R3 | FIXED | A second sender on an attached, live ring is refused | REV-02-R3 DONE; `test_review02_transports.c::test_r3_second_sender_is_refused` |
| R4 | FIXED | A second owner of a live endpoint is refused; `release()` unlinks only its own object | REV-02-R3 DONE; `test_review02_transports.c::test_r4_second_owner_is_refused`, `test_r4_release_removes_only_its_own_object` |
| R5 | FIXED | Messages waiting when the destination context stops are returned to the pool and counted (`dropped`, `dropped_at_stop`); a restart delivers only new messages | REV-02-R5 DONE; `test_review02_local.c::test_r5_stop_accounts_and_restart_is_clean`; `runtime/README.md` "Stats" |
| G1 | FIXED | Generated `configure` validates the candidate value in the user hook before publishing it; a rejected value is never visible to other threads. `host/wf/generators/native/templates/component_gen.c.j2` | REV-02-G1 DONE; `tests/native/test_mutants.py`, `tests/native/test_showcase.py::test_showcase_rejected_overrides_fail_the_run`, `tests/native/test_end_to_end.py::test_host_linux_rejected_configuration_fails_the_run` |
| G2 | FIXED | Generated tests now include golden byte vectors per message, decode cases one above each bound and property descriptor checks; a mutant suite checks that they catch faults | REV-02-G2 DONE; `tests/native/test_codec.py::test_codec_golden_vectors`, `tests/native/test_mutants.py::test_generated_checks_catch_the_mutants_of_generated_code` |
| R6 | FIXED | Timer periods that could wrap are rejected at init and deadline arithmetic saturates | `test_review02_local.c::test_r6_huge_timer_period` |
| R7 | FIXED | `keep_latest` and `drop_oldest` with depth 1 keep the newest value | `test_review02_local.c::test_r7_depth_one_and_two` |
| R8 | FIXED | An empty `unix_socket` record is counted as malformed and the connection is kept; the transport enforces one direction; `stop()` stays stopped | `test_review02_transports.c::test_r8_empty_record_keeps_the_connection`; `runtime/README.md` "wf_transport_unix_socket" |
| R9 | FIXED | Values read from the shared ring header are checked; an impossible `head - tail` is counted and contained | `test_review02_transports.c::test_r9_damaged_header_is_contained`, `test_ring_wraps` |
| R10 | FIXED | `wf_app_stop_requested()` also returns true once a termination signal has arrived, so the generated `link_up` loop ends on SIGINT and SIGTERM. `runtime/src/wf_app.c`, `host/wf/generators/native/templates/assembly.c.j2` | `runtime/tests/test_signal.c::test_polite_program_stops_on_first_signal` |
| R11 | PARTLY FIXED | The blind spots of the heap guard are documented next to the counters (`runtime/include/wf/wf.h`, `runtime/README.md` "Heap guard"), `wf run` says "not measured" when the guard is off, and contexts get static stacks where the model sizes them. The `WF_RESULT` fields are still named `heap_allocs` and `heap_violations`, not `heap_calls_seen_by_guard`, and no `LD_PRELOAD` recorder is shipped | `runtime/README.md` lines 471 to 484; REV-04-M4 DONE |
| R12 | FIXED | A second SIGINT or SIGTERM ends a process that does not stop on the first | `runtime/tests/test_signal.c::test_deaf_program_ends_on_later_sigterm`, `test_deaf_program_ends_on_later_sigint`, `test_deaf_program_mixed_signals` |
| R13 | PARTLY FIXED | `seq_gaps` now counts backward as well as forward jumps, and the README states that replayed, older and flagged frames are delivered. Replay is still not rejected and there is no separate `seq_backwards` counter | `runtime/README.md` "Trust model", "Frame content"; `runtime/tests/test_ingress.c::test_seq_gaps` |
| R14 | WONT FIX | Documented instead of changed: block state belongs to the block, not to one loan; a late `cancel` or `release` of a re-loaned block takes it from the new holder. Handing out a per-loan tag would change the API | `runtime/README.md` lines 133 to 137 |
| R15 | PARTLY FIXED | `wf_osal.h` now lists the known exceptions to "a few instructions", and the README says that on a real target the connection lock would mean interrupts off for an encode and a send. The REMOTE path still holds the lock across encode and `try_send` | `runtime/include/wf/wf_osal.h` lines 40 to 50; `runtime/README.md` line 667 |
| R16 | FIXED | `wf.h` and the generated port comments say that `WF_FULL` from commit means the message was discarded and the block is gone | `runtime/include/wf/wf.h` lines 43 to 45 and 299 to 303 |
| R17 | FIXED | The COALESCE comment describes the real behaviour (an extra call, missed count through `wf_timer_call_missed()`) | `runtime/include/wf/wf.h` lines 162 to 165 |
| R18 | FIXED | Distinct endpoint names map to distinct objects | `test_review02_transports.c::test_r18_names_do_not_collide` |
| R19 | FIXED | Per-component stop gates the component's handlers and timers (messages are refused and counted as `refused_while_stopped`); a failed stop leaves the component running and usable; component state is read atomically | REV-05-S01; `runtime/tests/test_component_stop.c::test_failed_stop_keeps_the_component_usable`, `test_stop_start_under_traffic`; `tests/native/test_component_stop.py` |
| R20 | WONT FIX | Documented as the trust model: the transports detect mistakes between the processes of one deployment started by one user; they are not a boundary against a hostile local process. Peer liveness on the data path is not detected | `runtime/README.md` "Trust model" |
| R21 | FIXED | The event mutex uses priority inheritance like the lock; the join time-out and a handler that never returns are documented | `runtime/platform/posix/wf_osal_posix.c` lines 120 to 121; `runtime/README.md` lines 163 and 636 |
| R22 | FIXED | The free-list version is 48 bits or more; `wf_pool_init` checks the storage size by division, so a wrapped `WF_POOL_STORAGE_BYTES` is refused; uncleared blocks are documented | `runtime/README.md` lines 138 to 145; `runtime/tests/test_pool.c` |
| R23 | FIXED | The result buffer size now includes the length of the ids (`result_bytes` in `host/wf/generators/native/view.py`); a too-small buffer is still reported cleanly | `host/wf/generators/native/view.py` line 719 |
| R24 | OPEN | The newlib dependencies of generated code on the Cortex-R5 (`strtod`, floating-point `printf`) are not yet stated next to the zero-heap statement for targets | no target build with newlib exists yet (REQ-15 BLOCKED) |
| R25 | WONT FIX | Kept: `wf run` removes leftovers and reports `leftover_shm_removed`; a leak in the processes shows as a non-zero value there, which the tooling tests check after interrupted runs | `host/wf/buildsys.py` line 1224; `test_tooling_run.py::test_reference_three_process_run_stays_clean` |
| G3 | FIXED | The generated JSON writer replaces every byte outside printable ASCII, so `WF_RESULT` stays valid JSON | `tests/native/test_showcase.py::test_result_line_is_valid_json_for_any_run_id`; `host/wf/generators/native/templates/wf_support.c.j2` lines 70 to 80 |
| G4 | FIXED | `--set` and `--duration-ms` read decimal, or hex with `0x`; a leading `0` is decimal | `tests/native/test_showcase.py::test_numbers_are_decimal_or_explicit_hex`; `test_tooling_run.py::test_value_rules_match_the_generated_parser` |
| G5 | FIXED | `--help` prints the usage and exits 0 without a `WF_RESULT` line; the duration end is mapped explicitly | `tests/native/test_showcase.py::test_help_exits_zero_without_a_result_line`; `host/wf/generators/native/templates/wf_main.c.j2` lines 274 to 276 |
| G6 | WONT FIX | Reviewer confirmed `--set` parsing held up in 22 cases; nothing to change | review 02, G6 |
| G7 | FIXED | Reviewer confirmed a process whose peer never appears fails cleanly; that behaviour is kept, and since R10 the wait also ends on a signal | review 02, G7; `runtime/tests/test_signal.c` |

REV-02-RUN (runtime suite in the normal and sanitizer builds) is a slow tracker check. Run alone
with `python3 scripts/verify_plan.py --full --only REV-02-RUN` at 18:30 UTC: DONE (tests/runtime
11 passed). REV-01-F02 (review 01 F-02, the two-process tacnet model under `wf test --strict`),
REV-S1 and SCA-05 were run the same way at the same time: DONE.

## Review 04: requirements and claims

### Blockers and majors

| id | status | what changed | evidence |
|---|---|---|---|
| B1 | PARTLY FIXED | Wording, fixed: `README.md` says "SCA 4.1-aligned (SCA-targeting)" and "not a compliance claim"; `docs/status.md` and `docs/design.md` section 10 say "not a compliance claim", "not validated against the official" DTDs, and name the third-party copy (Geontech/sca-jtnc, commit 9059fc29fb333d81d2e39a83995ff13c7460b431, fetched by `third_party/fetch_sca41_reference.sh`). SCA code in a running waveform, partly fixed: `wf build` builds `sca_demo` from `gen/sca/framework`. It links the framework facade and the generated per-component CF adapters into one process with the real components and user code (`nm -C`: 246 `wf_sca`/`CF::` symbols, 71 of them `_Resource::` or `wf_sca::ApplicationManager`). It runs 42 of 42 steps on `examples/sca_showcase`. Through the CF base classes it calls `identifier`, `query`, `configure` and `runTest` of every component, and `start`/`stop`/`start` and `disconnectPorts`/`connectUsesPorts` of one. `gen/sca_corba` (omniORB 4.3.2) runs the life cycle over CORBA through the same adapters (client `RESULT ok`, 24 steps). Why only partly: the application life cycle in `sca_demo` (create, start, stop, release) still goes from the facade to `wf_app` directly, not through the adapters. The adapter-level stop and start runs before traffic starts, not under live traffic. The ordinary process executable that `wf run` and `wf test` use (`wf_apu_main`) still holds no SCA symbol, which was the reviewer's measurement | REV-04-B1 DONE; `tests/sca_framework/test_fw_demo.py::test_ref_demo_drives_the_component_adapters`, `test_showcase_demo_drives_the_component_adapters`; `sca_demo` rebuilt and run, and `nm -C` counted, at 18:15 UTC (`docs/status.md`) |
| B2 | OPEN | The freeze is the tag `showcase-final`, verified on a clean checkout by the integrator in `docs/plan/freeze-verification.md`. The fallback state `4fa8028` is verified in `docs/plan/fallback-verification.md` (DEL-08 DONE) | REV-04-B2: `git tag -l showcase-final` and `docs/plan/freeze-verification.md`; both absent at the time of this update |
| M1 | FIXED | Run in the studio has a duration; a timeout says why; templates and library components carry working logic (`library/templates/**/*.c`) | REV-04-M1 DONE; tests/studio duration and template tests |
| M2 | FIXED | The empty-folder path opens the template gallery and is documented in the guide | REV-04-M2 DONE (`template gallery` in `docs/user-guide.md`); tests/studio |
| M3 | PARTLY FIXED | `verification/rtm.csv` is filled (no NOT_RUN row; DEL-04 DONE at 18:27 UTC): 121 rows, 83 PASS, 26 PARTIAL, 5 BLOCKED, 7 FAIL (not implemented, deferred), each with evidence; `check_package.py` PASS. The zip and the baseline `STATUS.md` are rebuilt by the integrator from the frozen tag | DEL-04; DEL-05 (`baseline/WaveForge_Engineering_Baseline_v0.2.zip` newer than `docs/status.md`) |
| M4 | FIXED | `wf run` prints "heap guard off: heap use not measured" without `--strict`; `docs/status.md` states that the `--wrap` guard does not see calls made inside shared libraries | REV-04-M4 DONE; `test_tooling_run.py::test_heap_is_not_reported_when_it_was_not_measured` |
| M5 | FIXED | Studio label says "C++", not "C++ (pmr)"; `docs/status.md` says PMR is not provided | REV-04-M5 DONE |
| M6 | WONT FIX | Bare metal is not in v0.2: the schema has no bare-metal target kind. Stated in `docs/status.md` and in the plan (REQ-02 DEFERRED) | REQ-02 DEFERRED; RTM row WF-RUN-04 |
| M7 | FIXED | `wf agent apply` keeps key order and layout ("layout kept"); token usage is reported; the OpenAI-compatible provider was run live (six runs, `docs/plan/live-assistant-test.md`). The Anthropic provider has not been run live | REV-04-M7 DONE; REQ-09 DONE; tests/agent key-order test |
| M8 | OPEN | Nothing runs on the Zynq: no board is attached. `docs/design.md` section 8 is written as design intent and `docs/status.md` says nothing ran on hardware | REQ-15 BLOCKED |
| M9 | OWNER DECISION | Choosing the licence is the owner's decision; nothing is added until the owner names one | REV-04-M9 BLOCKED |
| M10 | FIXED | `lxml` is declared as a test dependency in `pyproject.toml`; `docs/status.md` says that 26 of 27 pack-acceptance tests use fake backends and the real one needs `WF_PACK_E2E=1`, that tests skip when tools are missing, and that there is no CI | REV-04-M10 DONE |

### Minors

| id | status | what changed | evidence |
|---|---|---|---|
| m1 | FIXED | Run and Test are disabled for a deployment whose domains execute on a target board, with the reason shown | `studio/src/components/Toolbar.tsx` lines 41, 114 and 128 |
| m2 | FIXED | "no full, dropped or late messages" is gone from `docs/status.md`; it now says late messages occur under load and deadline misses are host timing (26 in the 18:01 `host_split` run) | REV-04-MIN second check (text absent) |
| m3 | FIXED | Moving an instance to another domain re-binds its links automatically | `studio/src/components/DeploymentPanel.tsx` lines 194 to 199 |
| m4 | FIXED | Domain select in the placement table has a fixed 132 px column; "Add deployment" asks for the id (suggests `<board>_new`, refuses an id that exists); the component dialog shows a note when the id exists or is not applied, and a new component gets a unique id. The component-id note is checked by reading the code only (no browser step) | `studio/src/styles.css` `.placement-table`; `studio/src/components/DeploymentPanel.tsx` `startAdding`; `studio/src/components/ComponentDialog.tsx` lines 323 and 366 to 368; `tests/studio/browser_smoke.cjs` (domain select at least 60 px wide; "Audit m4" step), tests/studio 73 passed at 18:23 UTC |
| m5 | FIXED | The manifest stores the user directory relative to the output directory as well as absolute; build and run resolve it against the output directory | `host/wf/artifacts.py::stored_user_dir`; `test_tooling_generate.py::test_a_tree_with_its_user_directory_beside_it_can_be_moved` |
| m6 | FIXED | Exit code 1 (and 6, 130, 143) is in the guide table; `wf generate` names only backends that wrote files | `docs/user-guide.md` "Exit codes"; `test_tooling_generate.py::test_only_backends_that_wrote_files_are_named` |
| m7 | FIXED | `docs/design.md`: RPMsg on a data link is the error `E-LINK-01` with the delivered packs; all four packs listed; the manifest (not `gen/`) records the user directory; section 8 says "design intent, nothing has run on a board". `README.md` asks for CMake 3.16+ | REV-04-MIN check (`CMake 3.20` absent from `README.md`); `docs/design.md` sections 4, 3 and 8 |
| m8 | FIXED | `docs/contract-requests/fpga.md` F-1 is marked RESOLVED | `docs/contract-requests/fpga.md` line 6 |
| m9 | FIXED | The generated FPGA README says that no AXI4-Lite mailbox is generated for a message link | `host/wf/generators/fpga/templates/README.md.j2` lines 98 and 147 |
| m10 | FIXED | A-CODE-05 also finds a message pointer kept in a function-static variable | `tests/agent/test_agent_checks_code.py::test_code05_message_pointer_kept_in_a_function_static_variable` |
| m11 | FIXED | `docs/status.md` numbers were rerun on 16 December from 18:00 UTC | `docs/status.md` "Test runs" |
| m12 | OPEN | Builds still embed absolute paths; no `-ffile-prefix-map` yet | `host/wf/generators/native/templates/CMakeLists.txt.j2` (no prefix map) |
| m13 | PARTLY FIXED | Cost measured on the first live runs: about 2 US cents per question and 1.5 cents per draft with one hosted model through OpenRouter, about 0.18 dollars for seven runs (the seventh at 18:20 UTC: 3 steps, 33983 / 681 tokens, 0.0374). Prompt caching is not shown to work; the provider still uses `urllib` | `docs/plan/live-assistant-test.md` |

### Notes

| id | status | what changed | evidence |
|---|---|---|---|
| n1 | WONT FIX | No migration from schema 0.1.0 in v0.2; planned with WF-MODEL-07 (gate 2) | RTM row WF-MODEL-07 |
| n2 | WONT FIX | No CI configuration in the repository; stated in `docs/status.md` | `docs/status.md` "Test runs" |
| n3 | WONT FIX | Linux only in practice (POSIX threads, POSIX shared memory, GNU `--wrap`); no Windows or macOS support planned for v0.2 | review 04, n3 |
| n4 | WONT FIX | Debugging user code: builds are `RelWithDebInfo` and `gdb OUT/build/wf_apu_main` works; a guide section is the integrator's | review 04, n4 |
| n5 | WONT FIX | Logging stays one bounded line per call without levels in v0.2 | review 04, n5 |
| n6 | WONT FIX | No versioned component package in v0.2; the library holds definitions copied into a model | review 04, n6 |
| n7 | WONT FIX | No performance numbers are claimed; host simulation shows function, not timing | `docs/status.md` "Limits of what is claimed"; RTM row WF-QUAL-02 |
| n8 | WONT FIX | IRSA has not started; stated in `docs/status.md` | REQ-13 DEFERRED |
| n9 | WONT FIX | Work after the review is answered in this file and tracked by the plan | `docs/plan/tracker.md` |

## Review 05: SCA output and FPGA shells

### SCA

| id | status | what changed | evidence |
|---|---|---|---|
| S-01 | FIXED | `wf_app_component_stop` gates the instance's handlers and timers (`wf_component_running`, messages refused and counted as `refused_while_stopped`); a failed stop leaves the component running and usable; stop and start repeat under traffic | REV-05-S01 DONE; `tests/native/test_component_stop.py::test_component_stop_under_traffic`, `test_component_stop_refused_by_on_stop_leaves_the_component_working`, `test_component_stop_under_traffic_host_split`; `runtime/tests/test_component_stop.c` |
| S-02 | FIXED | A `u64` / `i64` property stays `ulong` / `long` in the PRF (SCA 4.1 has no 64-bit simple type), and its description says so. A default, range bound, sequence element, struct field or instance value that does not fit that type is no longer written: the PRF description and a comment in the SAD say which value was left out and that the component starts with it and returns it as a 64-bit value. The CORBA servant's `configure` accepts the PRF type (`unsigned long` / `long`) as well as the 64-bit type. Not done: `wf validate` gives no warning for such a value (the review offered this as one of several fixes) | `host/wf/generators/sca/descriptors.py` `_simple` (`prf_fits`) and lines 82, 191, 407 to 426; `host/wf/generators/sca_corba/templates/servants.cpp.tmpl` lines 135 and 136; `host/wf/generators/sca_corba/readme.py` line 147; `tests/sca/test_sca_descriptors.py` (asserts `p_u64` has no value and the description "does not fit ulong"); tests/sca/test_sca_descriptors.py and tests/sca_corba 139 passed at 18:31 UTC |
| S-03 | PARTLY FIXED | The framework facade now describes the executable device and component factory roles (`framework/ExecutableDevice.spd.xml`, `framework/ComponentFactory.spd.xml`, `framework/README.md`). Still missing: no SAD has a `componentfactoryref`; a CPU domain that hosts only application components still has no DCD (for `zcu102` only `zcu102_rpu.dcd.xml` is written); the FPGA device `phy` still has no CPU-side object. The tracker marks REV-05-S03 DONE because "componentfactoryref" appears in the facade's reading code (`host/wf/generators/sca/framework/model.py`) | `wf generate` of `examples/ref_waveform` for `zcu102` at 18:32 UTC: `gen/sca` holds `RefWaveform.sad.xml` (no `componentfactoryref`) and `zcu102_rpu.dcd.xml` only; `gen/sca/components` holds AppSource and MacScheduler only |
| S-04 | PARTLY FIXED | `docs/status.md` no longer says the four 4.1 descriptors are not generated and now says "checked against a third-party copy". `CF::ControllableInterface` "Supported" now matches the code: `stop` stops the component's handlers and timers (S-01). The SAD notes in `sca_mapping.md` say that `hostcollocation` groups instances per CPU domain. Still wrong: `CF::ResourceComponent` per component is "Supported", but the component interface inherits the six base interfaces one by one (`CF_SUPPORTED`), and the Concepts table still says a CPU domain is "a node: `hostcollocation` in the SAD" | `host/wf/generators/sca/reports.py` lines 470, 516 to 519, 532 and 677; `host/wf/generators/sca/code.py` line 288 and `common.py` `CF_SUPPORTED` (read at 18:32 UTC) |
| S-05 | OPEN | Unit-of-functionality attributes are still written, not derived from what is generated (`corba_provider="false"` although `gen/sca_corba` is generated) | generated `ScaShowcase.dmd.xml` |
| S-06 | WONT FIX | Kept and disclosed for the static single-image deployment: `domainmanager/@type="in_process"`, the allocation property `wf.instance`. To be replaced before integration with a real core framework | `gen/sca/README.md` items 3 and 8 |
| S-07 | OPEN | `wf_sca_adapters` is still built with PRIVATE `-fno-exceptions -fno-rtti`; the restriction is commented in the generated CMake, not exported | `host/wf/generators/sca/code.py` lines 867 to 870 |
| S-08 | WONT FIX | Static PortAccessor kept: the set of connections is the model's; `query` and `runTest` before `initialize` are refused as documented. To be said in the presentation as "static PortAccessor" | `gen/sca/README.md`; `sca_demo` steps 13 and 14 |
| S-09 | OPEN | `runTest` still has only test id 0, which does nothing; the PRF has no `test` element | `host/wf/generators/native/templates/component_gen.c.j2` line 570 |
| S-10 | PARTLY FIXED | Operations without a reply are `oneway`; the missing `AggregateDeviceAttributes` is documented in the generated header. `push` is still not `oneway` and the transport overflow result has no IDL form | `host/wf/generators/sca/code.py` line 260; `cpp_text.py` lines 198 and 307 |
| S-11 | FIXED | The default test run validates every descriptor against the pinned DTD copy and compiles the IDL with omniidl | REV-05-S11 DONE; `tests/sca/test_sca_descriptors.py::test_descriptors_validate_against_the_sca_4_1_dtd_copy`, `tests/sca/test_sca_code.py::test_all_generated_idl_compiles_with_omniidl` |
| S-12 | WONT FIX | Adapters are called from one thread, as documented; the CORBA server serialises calls with one lock. The race that needed no second caller is S-01 (fixed) | `gen/sca/README.md`; `gen/sca_corba/README.md` |
| S-13 | WONT FIX | Identifier equals the instantiation id; acceptable for one static application image and stated so | review 05, S-13 |
| S-14 | OPEN | No independent CORBA client or second ORB was tried; the generated client passes (`RESULT ok`, 24 steps) | `docs/status.md` CORBA run |
| S-15 | OPEN | Needs the official text: DOCTYPE identifiers, `componenttype` vocabulary, composite interfaces. Listed as uncertain in `gen/sca/README.md` | official files not reachable |
| S-16 | OPEN | `traceability.csv` stays a starter: `official_tag` empty, every row `UNDETERMINED` / `NOT_RUN`, until the official requirement list is available | `host/wf/generators/sca/reports.py` line 938; RTM row WF-SCA-05 BLOCKED |
| R-1 | FIXED | Fixed during review 05: every descriptor valid against the 4.1 DTD copy | review 05, 1.6; S-11 tests |
| R-2 | FIXED | Fixed during review 05: `examples/sca_showcase` generates | review 05, 1.6; showcase run in `docs/status.md` |
| R-3 | FIXED | Fixed during review 05: device SCD lists nine interfaces | review 05, 1.6 |
| R-4 | FIXED | Fixed during review 05: all six DCD unit-of-functionality attributes written | review 05, 1.6; generated DCD |
| R-5 | PARTLY FIXED | Generated README fixed during review 05; `docs/status.md` fixed now (S-04) | `docs/status.md` |
| R-6 | FIXED | Fixed during review 05: `deploymentprefs`, `devicepkgfile`, `framework/DeviceManager.spd.xml` | review 05, 1.6 |

### FPGA

| id | status | what changed | evidence |
|---|---|---|---|
| F-01 | FIXED | `rst_n` enters the core's reset directly (`core_rst_n = core_rst_n_q && rst_n && !soft_hold_q`), so the core, the register block and the slices start a reset in the same cycle however short the pulse; the core is held in reset `CORE_RST_HOLD` (4) cycles after release, and no handshake passes between a slice and the core while the core is in reset. The generated testbench runs 24 rounds of traffic cut by a one-cycle (some two-cycle) `rst_n` pulse and checks that nothing from before a reset comes out after it | REV-05-F01; `host/wf/generators/fpga/templates/wrapper.sv.j2` ("core reset"); `tb.cpp.j2` `test_short_resets`; `tests/fpga/test_fpga_sim.py::test_stream_loopback_testbench_passes` (`short_resets=25`), `test_one_cycle_reset_bug_of_review_05_is_detected` (the original shell and library, restored as a mutant, fail with "packet 1 differs") |
| F-02 | FIXED | `CONTROL.SOFT_RESET` is applied at a packet boundary: from the moment it is set no new input packet enters the core (a started one is finished), output continues, and the core is reset in the first cycle in which no packet is open on any of its stream ports; a request released before then still happens. Packets inside the core are lost whole, never spliced or truncated. Documented in the wrapper, `<Component>_regs.md`, the C header and the core skeleton, with the one limit (a core that needs a new input packet to finish an output packet keeps the soft reset waiting) | REV-05-F02 (check tightened, see below); `wrapper.sv.j2` ("soft reset at packet boundaries"); `tb.cpp.j2` `test_soft_resets` (16 rounds of soft reset set and released during traffic; every packet out must be one sent, whole); `tests/fpga/test_fpga_sim.py::test_soft_reset_during_traffic_never_splices_or_truncates`, `test_soft_reset_splice_of_review_05_is_detected` (the immediate soft reset, restored as a mutant, fails with "spliced or truncated") |
| F-03 | PARTLY FIXED | The bridge drains at stop (it keeps reading the receive rings and sending what comes out, about one second at most), then reconciles every link: rx `ring_left` (frames never read), `undelivered` (read, not completely accepted by the RTL), tx `unsent` (framed, ring full), `partial` (packet half out of the RTL), `abandoned` per link and in `sim`. Any abandoned frame makes the result `failed` at step `stop`, exit 1. rx `delivered` is documented as packets accepted at the TLAST handshake; the constant tx `deadline_miss` 0 is removed (the receiver counts it). `wf run` carries `abandoned` per connection and `abandoned_at_stop` in its summary. Missing: `wf run` does not compare one process's `sent` with the other process's `delivered` per link (frames left unread in a ring owned by the bridge are visible only on the receiving side) | REV-05-F03; `host/wf/generators/fpga/templates/pl_sim_main.cpp.j2` (header comment, `count_ring_left`, "reconcile"); `host/wf/buildsys.py` `_merge_summary`; `tests/fpga/test_fpga_process.py::test_frames_abandoned_at_stop_are_reconciled_and_not_ok_standin` (SIGTERM with frames stranded on both sides: status failed, every frame accounted for), `check_clean_round_trip` (abandoned 0 on clean runs), `test_reference_waveform_runs_end_to_end_with_the_verilated_fpga`; `tests/fpga/test_fpga_generate.py::test_wf_run_summary_surfaces_frames_abandoned_by_the_fpga_bridge` |
| F-04 | FIXED | FIFO `s_ready` and `m_valid`, slice `s_tready` and `m_tvalid` are low while `rst_n` is low (gated with `rst_n`), so nothing is accepted or offered during a reset of any length; the library testbenches run about 150 to 200 one-cycle resets each and check it | `hdl/wf_sync_fifo.sv`, `hdl/wf_axis_register_slice.sv`; `hdl/tb/*.cpp`; `tests/fpga/test_fpga_sim.py::test_library_testbenches_pass`, `test_library_testbench_detects_a_beat_accepted_in_reset` |
| F-05 | FIXED | A bad `DEPTH` or `DATA_W` instantiates a module that does not exist (inside the guard's generate block, skipped for Verilator, which honours `$error` but resolves modules even in an unelaborated block), so Icarus and Yosys stop too; the generator refuses a stream width that is not whole bytes (the board-pack schema refuses it first) | `hdl/wf_sync_fifo.sv`, `hdl/wf_axis_register_slice.sv`, `host/wf/generators/fpga/model.py`; `tests/fpga/test_fpga_generate.py::test_library_parameter_guards_stop_every_tool` (Icarus and Yosys, DEPTH 3, 12, 1, 0 and DATA_W 12, 4, 0 refused), `test_stream_width_that_is_not_whole_bytes_is_rejected_by_the_generator` |
| F-06 | FIXED | Generated modules use package-qualified names (`PhyLoopback_regs_pkg::ADDR_W`) instead of `import pkg::*;` in the module header; comments keep the short names | `host/wf/generators/fpga/__init__.py` `_qualify_package`; `tests/fpga/test_fpga_generate.py::test_generated_rtl_has_no_package_import_in_a_module_header`, `test_yosys_reads_and_elaborates_the_generated_rtl` (Yosys 0.33 `hierarchy -check`, `proc`, `check -assert`), `test_icarus_compiles_the_generated_rtl` |
| F-07 | FIXED | `vivado/create_project.tcl` is generated only for a board pack with a device part (not for `verilator` or `UNSPECIFIED`); the script says it creates a source project for packaging, not an implementable design, and what a block design still needs; the README says when no script is generated | `host/wf/generators/fpga/__init__.py`, `model.py` `has_device_part`, `create_project.tcl.j2`, `README.md.j2`; `tests/fpga/test_fpga_generate.py::test_artifact_set_host_full_and_zcu102`, `test_vivado_script_is_marked_untested_and_sets_the_part` |
| F-08 | FIXED | `wf_reg_io.h` and every `<Component>_regs.h` state the limits: register values, not bytes (the MMIO helper is right on a little-endian CPU only), and no lock; the accessors with more than one bus access (CONTROL read-modify-write, 64-bit properties) call `WF_REG_LOCK(io)` / `WF_REG_UNLOCK(io)`, no-ops unless the caller defines them | `wf_reg_io.h.tmpl`, `regs.h.j2`; `tests/fpga/test_fpga_generate.py::test_c_header_read_modify_write_calls_the_lock_hook` |
| F-09 | FIXED | `-Wno-fatal` is gone from the generated simulation builds: a Verilator warning stops the testbench and the bridge build; `VWARN` (Makefile) or `WF_VERILATOR_WARN` (CMake) lets a user relax it for a core in progress | `sim_Makefile.j2`, `sim_CMakeLists.txt.j2`; every simulation and bridge test in `tests/fpga` builds without it |
| F-10 | WONT FIX | 64-bit registers are written as two 32-bit writes; stated in the generated README and in the C header (the lock hook of F-08 serialises software, not the core) | `host/wf/generators/fpga/templates/README.md.j2` |
| F-11 | WONT FIX | Read-only writes return OKAY, unmapped addresses SLVERR, low address bits ignored: a consistent choice, documented in the register map | review 05, F-11 |
| F-12 | FIXED | The generated README and the bridge's result documentation say that `deadline_miss` of the Verilated process is a wall-clock check of host scheduling, not hardware timing; the meaningless tx `deadline_miss` 0 is removed | `README.md.j2` (deadline note), `pl_sim_main.cpp.j2` header comment; `tests/fpga/test_fpga_process.py::check_clean_round_trip` |
| F-13 | WONT FIX | The asynchronous FIFO read stays: distributed RAM is right at the generated depths; a deep FIFO would need a registered read, to be added with such a use | `hdl/wf_sync_fifo.sv` |

Plan check of REV-05-F02: it searched `tests/fpga/*.py` for "soft reset", which the register-map
tests already contained before any fix, so it passed without one. It now searches for the
splice and truncation check of the soft-reset test.

## Counting

The summary table at the top is counted from the status column of the tables in this file. A
row counts once; the review 05 table also holds R-1 to R-6, the findings that review found and
saw fixed while it ran.
