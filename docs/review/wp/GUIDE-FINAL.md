# GUIDE-FINAL: illustrated user guide brought up to date (status)

**Status: done.** The guide now covers the features that landed in the last two days. Every new section
uses output captured live by the guide's build, and Studio pictures where the Studio shows the feature.
Everything in the guide is host simulation. Nothing has run on hardware, and the guide says so in its
introduction, in section 0 and in the sections on the RTOS, the FPGA, bare metal and the transceiver.

## Build

```
scripts/make_illustrated_guide.sh /tmp/claude-0/s/343991668916/scratchpad/guide_out
```

Result: exit 0 in 4 min 22 s, **77 pages** (PDF and HTML), 41 images (8.9 MB) in `docs/guide/images/`,
and `docs/guide/user-guide-illustrated.md` regenerated. Every capture is used ("captured but not shown"
is empty). Every exit code is as expected: the deliberate failures are `pmr_probe` 1, `cycle` 1 and
`ctrl_c` 130, and the troubleshooting `t_*` steps behave as designed. The CORBA server capture has no
omniORB errors and the CORBA build has no omniidl warning. No section link is broken.

There are no guide tests in the repository: nothing references `scripts/guide`, `build_guide` or
`make_illustrated_guide`.

## What was added (template `scripts/guide/user-guide-illustrated.template.md`)

| Section | Content | PDF page |
|---|---|---|
| Intro | Adds SCA, bare metal, C++ std::pmr, transceiver and time. Adds a paragraph: host simulation only, nothing ran on hardware | 1–4 |
| 0 | Table of target kinds (linux, rtos, baremetal, fpga, board: what runs and how this guide ran it) and a feature table that links to each new section | 5–9 |
| 4.2 | The hand-typed "24 frames" claim was stale. It is replaced by live `--cycle-component` captures (reference: exit 1; `radio` in the showcase) | 17 |
| 4.3 (new) | C++ components with std::pmr. Studio picture of the C++ editor (`studio-28`), the logic, generate/test on host_linux (heap violations 0), `stats.heap_probe=true` (live violation count, exit 1), generate/test on host_split | 18–20 |
| 6.4 (new) | Two CPU domains under one core framework. showcase host_split generate and `wf test --strict`, `wf_rpu_main --control &` + `sca_split_demo` under a WF_RUN_ID unique to the build (step count from `{{text split_demo_steps}}`), the RTOS process output, `wf run --sca`, limits | 29–31 |
| 6.5 (new) | The framework services in `sca_demo`, as grep'd excerpts of real output: SPD stacksize/priority (SCA75 and others), `wf.users` capacity, structured factory parameters (struct + sequence added to a copy of the showcase, generated, built `--strict`, DCD excerpt, sca_demo steps), event channels and the log service, FileManager, TimeService | 32–35 |
| 6.2 | The step count comes from `{{text sca_demo_steps}}` | 26 |
| 9 | Renamed "Move parts to the RTOS, bare metal and the FPGA". 9.1 RTOS; 9.2 FPGA (adds: Verilator only, nothing synthesised) | 59–60 |
| 9.3 (new) | Bare metal. Studio deployment picture (`studio-29`), host_baremetal generate + `wf test --strict`, the generated README rule, host_baremetal_full generate + test, rules E-BM-01..04 and I-BM-01, zcu102_baremetal named as cross-build only. Says plainly that it is host simulation of a superloop executive | 61–63 |
| 10 (new) | Transceiver (TS-0008-aligned) and time service (TS-3004-aligned). 10.1 loopback on host_linux; 10.2 run-time receive packet length (live property values, TS-0008 §3.1.10 limit); 10.3 events through `XcvrEventChannel` (sca_demo excerpt + the limit that XcvrEvent messages still use the generated transport); 10.4 RTL on host_fpga and the PL time counter (`time_coupling`/`time_source` from pl_sim); 10.5 time service limits; 10.6 stream interfaces (Studio picture `studio-30`) | 64–67 |
| 11–15 | Renumbered (board, agent layer, command reference, stopping, troubleshooting). Fixed anchors, including the agent-layer link that pointed at a wrong number before | 68–77 |
| 13 | Command table gains `wf run OUT --sca`, `--cycle-component/--cycle-connection`, `wf library`/`wf migrate` | 73 |
| 7.1 | Gallery text includes the transceiver template | 37 |

The limits are taken from `docs/known-issues.md` §4, `docs/review/wp/XCVR-LAST.md`, `BAREMETAL.md`,
`PMR.md` and `SCA-LAST.md`. Wording: "SCA 4.1-aligned", "TS-0008-aligned", "TS-3004-aligned", "host
simulation". Nothing from `third_party/sca41-official/` is quoted, only section numbers and SCAnnn ids.
The cover line is unchanged.

## Scripts changed

- `scripts/guide/capture.py`: about 40 new capture steps (cycle, fw_*, showcase_split, bm, pmr, xcvr).
  `setup_trouble` writes the factory-parameter copy. `run_split` starts `wf_rpu_main --control` and
  `sca_split_demo` with `WF_RUN_ID=guide<pid>`, then waits for the RTOS process and stops only that
  process if it hangs.
- `scripts/guide/build_guide.py`: `{{text}}` values for step counts (`sca_demo_steps`, `split_demo_steps`)
  and the last heap violation count (`pmr_probe_violations`). Code blocks of 32 lines or fewer are not
  split across pages, and a lead-in paragraph stays with its table or short code block.
- `scripts/guide/shots.py`: three more Studio services (cpp_pmr_demo, ref_waveform/baremetal and the
  stream fixture), each on a temporary copy.
- `scripts/guide/shots.cjs`: new pictures studio-28 (PMR C++ editor), studio-29 (bare-metal deployment)
  and studio-30 (stream interface style), plus a label mode that keeps labels off the UI text.

## Left undone / notes

1. The zcu102_baremetal cross-build is named but not shown: it needs the Arm toolchain, and nothing runs
   on a board.
2. Structured factory parameters are shown with struct and sequence. `structsequence` is not shown,
   because the showcase has no model type for it.
3. `docs/known-issues.md` says the R5 domain has no DeviceManager, but `sca_split_demo` registers
   `host_sim_rpu` over the control link. The guide shows the live output and makes no claim either way.
   The known-issues text may need a look.
4. CORBA still uses the fixed `/tmp/ScaShowcase.ior` path (unchanged, pre-existing).
5. Section 6 keeps the pre-existing sentence "nothing here is a statement of compliance". It is a
   negation and was left as is.
6. The stream-interface picture uses the test fixture `tests/native/fixtures/stream`, because no example
   uses a stream interface. The guide names the fixture.
7. The Studio's file panel in the pictures shows the temporary `/tmp/wf-guide.*` copy path.
8. Some Studio-image pages still end with a short lead-in sentence above an image on the next page
   (pre-existing layout of section 7).
9. A few new pages end with white space where a tall terminal picture moves to the next page (for
   example p30, before the `sca_split_demo` picture).
