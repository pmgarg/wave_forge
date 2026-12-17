# FPGA-XCVR: AXI4-Lite command mailbox, PL time in the generated cores, FPGA Transceiver

Status: DONE (22:15 UTC); follow-up on the PL time counter's capture registers DONE (22:35 UTC). Gap analysis: `docs/review/07-winnf-facilities-gap-analysis.md`, rows T4, T9, S7,
S13, and contract request F-3 / warning `W-LINK-02` (`docs/review/04-requirements-and-claims.md` m9). Everything
here runs on the host: Verilator simulation, no FPGA hardware, no synthesis and no timing analysis.

## What was implemented

1. **AXI4-Lite command mailbox (F-3, `W-LINK-02`).** A request_reply or event operation bound to `axi_lite`
   whose largest message is at most 256 bytes is now carried by a command mailbox in the instance's register
   block. It is no longer an AXI4-Stream port with a warning.
   - RTL `hdl/wf_cmd_mailbox.sv`. Registers `MBOX_STATUS / DOORBELL / IRQ_EN / CMD_OP / CMD_LEN / REP_OP /
     REP_LEN / COUNT`, then `CMD_ARGi` and `REP_DATAi` (32-bit words). One doorbell write commits the whole
     command in one edge. A doorbell while busy is refused (`CMD_OVERFLOW`). A reply is held unchanged until
     software clears `REP_VALID` (W1C). `IRQ_EN` drives the instance's `irq` output.
   - Core interface `cmd_valid/ready/op/len/args`, `rep_valid/ready/op/len/data`; byte i of a message is in
     bits 8i+7:8i.
   - Software side: generated C accessors in `<C>_regs.h`, the register package and regmap JSON, `regs.md`
     and the README. The Verilated process (`pl_sim_main.cpp.j2`) bridges each mailbox connection to and from
     the runtime.
   - A larger message still falls back to a stream port with `W-LINK-02`. It is reported as
     `no_stream_bridge` and the README says why.
   - Conventions of FIX-FPGA (`docs/review/wp/FIX-FPGA.md`) checked:
     - The mailbox has no 64-bit registers, so the LO-shadow/HI-commit order does not apply. Its own
       atomicity rule (doorbell commit, held reply) is documented the same way, in the header, `regs.md` and
       the README.
     - `wf_axis_msg_out` pins `wf_sync_fifo` `REG_READ(0)` (small queues, combinational read).
2. **PL time in the generated cores (S13, S7 on the PL).**
   - A component implementation can ask for `fpga_time: {input, stamp_ports}` (small hook in
     `schemas/model.schema.json`).
   - The generated top instantiates `wf_axil_time_counter` (the WINNF-TIME counter behind AXI4-Lite) and
     gives cores a `time_ns[63:0]` input.
   - `hdl/wf_axis_stamp.sv` puts the time of each packet's first beat on TUSER of the listed master
     streams. The stamp is constant over the packet.
   - In the Verilated process the counter is coupled to the platform terminal time (`time_coupling:
     host_terminal`). The process reads `wf_time_now(WF_TB_TERMINAL)` and falls back to `wf_now_us()` when
     the runtime has no time service. The result line now names the source used (`time_source`).
   - Stamps are checked in every run: constant per packet, never decreasing, never later than the host
     time (`stamp_errors`).
3. **FPGA Transceiver (T4, T9 on the PL).**
   - `fpga_sv` implementation of the library Transceiver (`library/components/transceiver.json` 1.2.0) in
     `library/user/Transceiver/Transceiver_core.sv`, about 1800 lines of hand-written RTL. The example copy
     is byte-identical.
   - Burst create (now / relative / absolute / strobed) and stop, with late, overlap and half-duplex checks;
     tune with presets and pending tunings; gain lock and AGC; reset; radio silence; strobes and strobe
     timeouts; the error reaction policy; time query (T9) from the PL counter; events, errors and gain
     reports.
   - Sample blocks are held and released at air + loopback delay against `time_ns`, by the core's own hold
     table (32 blocks, earliest due first). (XCVR3 correction:) the core does not instantiate
     `hdl/wf_axis_time_gate.sv`. That gate releases one stream in arrival order (head of line), while the
     core holds blocks of several bursts and channels out of order and only starts rx0 once a block is due,
     so the gate would change the release order that the C model fixes and would never wait. The gate is
     tested on its own (`hdl/tb/tb_wf_axis_time_gate.cpp`) and is meant for a per-channel transmit path.
   - New library RTL: `hdl/wf_divu.sv` (sequential divider) and `hdl/wf_axis_msg_out.sv` (encoded message
     to an AXI4-Stream packet through a FIFO).
   - New deployment `host_fpga` in `examples/transceiver_loopback/model.json`. `xcvr` runs on the PL
     (`fpga_sv`) and `app` on the APU. burst / tuning / mgmt / time go over `axi_lite` (mailbox), the sample
     and report streams over `axi_stream`. The deployment passes `wf build --strict` and
     `wf test --strict` (heap guard 0).
   - Differential testbench `tests/fpga/xcvr/`. The RTL core and the C reference logic
     (`Transceiver_logic.h`, driven through its generated harness) get the same random requests at the same
     times. All 8 output streams are compared byte for byte, and 15 counters are compared. The testbench adds
     flood and full-table scenarios, a mid-run reset of both sides, and directed RTL-only checks: bad
     mailbox lengths, unknown ops, and tx packets of wrong length.
   - The testbench found two RTL differences, both fixed: a strobe with channel_mask > 15 was not refused,
     and the AGC used the peak of a block that a stop had trimmed. The core now re-measures the peak.
4. **Stand-in runtime (taken over from FIX-FPGA's hook).**
   - `tests/fpga/twoproc/wf_standin_runtime.c` `wf_time_now` now returns CLOCK_MONOTONIC ns for
     MONOTONIC/TERMINAL, as the real runtime does. Other timebases return `WF_UNAVAILABLE`, and NULL returns
     `WF_INVALID`.
   - `WF_STANDIN_NO_TIME=1` forces `WF_UNAVAILABLE`, so the fallback path is tested explicitly.

5. **Follow-up: atomic PPS/STROBE capture pairs (`hdl/wf_time_counter.sv`, now owned here).**
   - Before, a PPS or strobe capture landing between the LO and the HI read of `PPS_CAP` / `STROBE_CAP`
     gave a torn value: the HI read returned the live capture.
   - Now, as in FIX-FPGA F-10, a read of `PPS_CAP_LO` / `STROBE_CAP_LO` latches the HI word of the same
     capture (`pps_hi_q` / `stb_hi_q`, reset to 0), and the HI read returns the latch.
   - A capture in the very cycle of the LO read gives the previous capture, whole. The next LO read gives the
     new one.
   - `VERSION` is now 0x5754_0002, because a HI read now means something else.
   - `LOAD` and `ALARM` are written by software only and take effect through `CTRL`. The header now says to
     write both words first, and never to rewrite `ALARM` while armed.
   - New software header `include/wf_pl_time_regs.h`, generated when a core uses the PL time. Template:
     `host/wf/generators/fpga/templates/wf_pl_time_regs.h.tmpl`. It has offsets, CTRL and STATUS bits,
     `VERSION`, and accessors:
     - `read_now` and the capture pair reads (LO then HI, under `WF_REG_LOCK`);
     - `load` (refused while running), `arm_alarm`, and the `incr` / `ctrl` / `status` accessors.
   - The Verilated process now uses these accessors instead of literal offsets.
   - The generated README has a new "PL time" section with the register table and the read rule. The
     comments in `pl_top.sv.j2` and `wf_axil_time_counter.sv` are updated.
   - Tests:
     - `tb_wf_time_counter`: 120 "capture tear" rounds, PPS and strobe, with a second capture (another HI
       word) between the LO and HI reads, in the LO read's cycle, or in the HI read's cycle. Also checks that
       the latches reset to 0.
     - `tb_wf_axil_time_counter`, both modes: 40 rounds through AXI4-Lite, with the second capture between
       the reads or in the LO read's AR cycle. This testbench also uses the header's accessors for pairs,
       load, alarm and status (the Makefile stages the header).
     - `tests/fpga/test_fpga_time_counter.py` (6 tests): the version 1 behaviour fails.
       - Mutant "PPS HI live": the register-port testbench fails, with PPS tears only.
       - Mutant "strobe HI live": it fails, with strobe tears only.
       - Mutant "LO latches nothing": it fails.
       - Through AXI4-Lite, version 1 fails exactly the 40 tear rounds and nothing else.
       - The header compiles alone as C99 and C++17 with `-Wall -Wextra -Werror -pedantic`. Its `VERSION` and
         its 14 offsets match the RTL.

## Rows closed

| Row | Before | Now | Notes |
|---|---|---|---|
| F-3 / `W-LINK-02` (also T14 "no mailbox") | worked around (stream + warning) | **FULL** for messages ≤ 256 bytes | larger messages keep the stream fallback with `W-LINK-02`; the `irq` output is not routed to an interrupt controller (no PS model) |
| S13 FPGA delivery of terminal time | PARTIAL (counter RTL only) | **FULL** (host simulation) | counter in the top, `time_ns` to cores, TUSER stamps, coupled to the terminal time and checked in every run |
| S7 stamps | PARTIAL / Covered in software (WINNF-TIME2) | **FULL on the PL side** | PL packets carry ns stamps on TUSER. Software frames already carry them (WINNF-TIME2). |
| T4 burst creation and termination | Covered (software) | **FULL** (software + PL simulation) | Bursts timed against the PL `time_ns` by the core's own hold table (not `wf_axis_time_gate.sv`; XCVR3 correction); same outcomes as the C model (differential test) |
| T9 transceiver time | Partial | **FULL** (host simulation) | time query answered from the PL counter, coupled to terminal time (coupling 2) |

"FULL" means implemented and tested in host simulation. Behaviour on silicon is not shown (see "What remains").

## Files changed

- New RTL: `hdl/wf_cmd_mailbox.sv`, `hdl/wf_axil_time_counter.sv`, `hdl/wf_axis_stamp.sv`, `hdl/wf_divu.sv`,
  `hdl/wf_axis_msg_out.sv`.
- Follow-up: `hdl/wf_time_counter.sv` (capture HI latches, VERSION 2), `hdl/tb/tb_wf_time_counter.cpp`,
  `hdl/tb/tb_wf_axil_time_counter.cpp`, `hdl/tb/Makefile` (header staging),
  `host/wf/generators/fpga/templates/wf_pl_time_regs.h.tmpl` (new), `host/wf/generators/fpga/__init__.py`
  (emits it), `pl_sim_main.cpp.j2`, `README.md.j2` (PL time section), `pl_top.sv.j2`,
  `tests/fpga/test_fpga_time_counter.py` (new), `tests/fpga/test_fpga_sim.py` (tear counts).
- New testbenches: `hdl/tb/tb_wf_cmd_mailbox.cpp`, `hdl/tb/tb_wf_axil_time_counter.cpp`,
  `hdl/tb/tb_wf_axis_stamp.cpp`, `hdl/tb/tb_wf_divu.cpp`, `hdl/tb/tb_wf_axis_msg_out.cpp`. `hdl/tb/Makefile`
  gets the targets.
- Generator: `host/wf/generators/fpga/model.py`, and templates `pl_top.sv.j2`, `wrapper.sv.j2`,
  `core.sv.j2`, `regs.sv.j2`, `regs_pkg.sv.j2`, `regs.h.j2`, `tb.cpp.j2`, `pl_sim_main.cpp.j2`,
  `regs.md.j2` (Command mailbox section), `README.md.j2` (mailbox connections table, W-LINK-02 text,
  limits).
- Shared hook: `schemas/model.schema.json` (`fpga_time`).
- Library and example: `library/components/transceiver.json` (fpga_sv, 1.1.0 → 1.2.0, restamped),
  `library/user/Transceiver/Transceiver_core.sv`, `examples/transceiver_loopback/model.json` (fpga_sv
  implementation, deployment `host_fpga`), `examples/transceiver_loopback/user/Transceiver/Transceiver_core.sv`.
- Tests:
  - new: `tests/fpga/test_fpga_mailbox.py`, `tests/fpga/mbox/`, `tests/fpga/test_transceiver_fpga.py`,
    `tests/fpga/xcvr/` (`tb_xcvr_diff.cpp`, `xcvr_ref.c`, `xcvr_ref.h`);
  - edited: `tests/fpga/test_fpga_sim.py` (lint and testbench cases for the new modules),
    `tests/fpga/twoproc/wf_standin_runtime.c`, `tests/core/test_compiler.py` (axi_lite cases).

## Tests (run 22:00–22:15 UTC, 4-core machine; follow-up rows 22:20–22:35 UTC)

| Command | Result |
|---|---|
| Follow-up: `python3 -m pytest tests/fpga -q -p no:cacheprovider` | **184 passed** in 488 s |
| Follow-up: `python3 -m pytest tests/fpga/test_fpga_time_counter.py -q` | 6 passed |
| Follow-up: `make -C hdl/tb -j2 OBJ_DIR=<scratch> test` | all 12 PASS, errors=0. `tb_wf_time_counter` capture_tear_checks=120; `tb_wf_axil_time_counter_coupled` and `_incr` capture_tear_checks=40 each. Against version 1 the same testbenches FAIL: 80 errors (direct) and 40 errors (AXI, each mode). |
| Follow-up: `python3 -m pytest tests/tooling/test_tooling_generate.py tests/core/test_compiler.py -q` | 73 passed, 1 skipped |
| `python3 -m pytest tests/fpga -q -p no:cacheprovider` | **178 passed** in 399 s |
| `python3 -m pytest tests/tooling/test_transceiver_loopback.py tests/compiler/test_library_versions.py tests/core/test_xcvr_rules.py tests/tooling/test_tooling_generate.py -q` | 79 passed, 1 skipped (see note) |
| `python3 -m pytest tests/core/test_compiler.py -k "axi_lite or mailbox" -q` | 2 passed |
| `python3 -m pytest tests/fpga/test_fpga_generate.py tests/compiler/test_library_versions.py tests/tooling/test_transceiver_loopback.py -k "not run" -q` | 66 passed |
| `make -C hdl/tb -j2 OBJ_DIR=<scratch> test` | all PASS, including `tb_wf_cmd_mailbox` (203 replies), `tb_wf_axis_stamp` (229231 checks), `tb_wf_axil_time_counter` coupled and incrementing, `tb_wf_divu` (20134 divisions, 905 by zero), `tb_wf_axis_msg_out` (9905 messages, resets); errors=0 everywhere |
| `wf library stamp --check` | clean |

Note: the first run of the second command gave 1 failed + 3 errors in `test_transceiver_loopback.py`
(`host_split` run tests). Two immediate re-runs passed: the file alone 12 passed, the whole set 79 passed.
The cause was most likely another agent building the same example output directory at the same time. It is
recorded here as a flake that could not be reproduced.

What `tests/fpga/test_transceiver_fpga.py` covers (12 test functions, 17 cases):

- **Static checks.** The library entry and the example; register package ops, replies and `MBOX_WORDS`=9;
  the wrapper stamps rx0, events, errors and gain but not tx0; the top contains the time counter. The core
  is lint-clean (`-Wall`) and the generated register testbench passes.
- **Differential test**, 6 seeds × 3000 steps over 2 property configurations, with every outcome reached:
  - error codes 1, 2, 3, 4, 5, 6, 8, 9, 10, 11;
  - event kinds 1..10;
  - create statuses 0, 1, 2, 3, 4, 7, 8.
- **Mutation check.** A changed C reference (underflow detail + 1) must fail.
- **End to end.** `host_fpga` passes `wf test --strict`, with:
  - heap 0;
  - all mailbox traffic delivered;
  - 0 stamp errors on 4 ports;
  - 263 tx beats per block;
  - the application's own checks.

`tests/fpga/test_fpga_mailbox.py` (21 tests) covers:

- register map, C header and compiler rules;
- refused configurations: too large, clock too slow;
- the MboxDemo fixture end to end;
- terminal-time coupling and the `wf_now_us` fallback.

## What remains

- **Hardware-dependent, not shown:**
  - synthesis, timing closure and resource use of the Transceiver core and the mailbox;
  - a real PS/PL system: no DMA engine for the stream ports, and the `irq` output is not routed to an
    interrupt controller;
  - PL clock domain crossing for the time counter.

  The Verilated process polls the mailbox over a simulated AXI4-Lite bus.
- Messages over 256 bytes on `axi_lite` still use the stream fallback (`W-LINK-02`).
- PPS/STROBE capture tearing: fixed in the follow-up (item 5). The `ALARM` and `LOAD` pairs are still plain
  registers that take effect through `CTRL`; rewriting `ALARM` while it is armed can compare against a
  half-written value. The header and README say not to do that, and `wf_pl_time_arm_alarm` disarms first.
  This was left as a documented rule rather than given a shadow register.
- Each 64-bit pair has one latch. Two masters that read the same pair interleaved can still mix values,
  which is the same rule as the generated register blocks.
- Differences of the RTL Transceiver from the C model, by design (listed in the core's header):
  - sequential engine, so decisions use the time a command is handled;
  - back-pressure instead of rx overflow;
  - readonly capabilities are constants;
  - AXI4-Stream width 32 only.

## User-guide text (to merge into docs/user-guide.md)

> **Control operations on the FPGA.** An operation bound to `axi_lite` whose largest message is at most
> 256 bytes is carried by the command mailbox of the instance's register block. Software writes the
> arguments, op and length, then rings `MBOX_DOORBELL`. It reads a reply when `MBOX_STATUS.REP_VALID` is set
> and frees it by writing 1 to `REP_VALID`. The generated `<C>_regs.h` accessors implement both sequences,
> and `regs.md` lists the ops. Larger messages fall back to an AXI4-Stream port with warning `W-LINK-02`.
>
> **PL time.** An `fpga` implementation that declares `"fpga_time": {"input": true, "stamp_ports": [...]}`
> gets the PL time counter as `time_ns[63:0]`, and its listed master streams carry the time of each packet's
> first beat on TUSER. In the Verilated simulation the counter follows the platform terminal time; the
> `WF_RESULT` line shows `time_coupling` and `time_source`. Software reads the counter through
> `include/wf_pl_time_regs.h`. Every 64-bit value (time, PPS capture, strobe capture) is read LO then HI;
> the LO read latches HI, so a capture between the two reads cannot tear it.
>
> **FPGA Transceiver.** The library Transceiver has an `fpga_sv` implementation. Try it with
> `wf build --strict` and `wf test --strict` on deployment `host_fpga` of `examples/transceiver_loopback`.
> It behaves as the C implementation, which a differential testbench checks. It is a host simulation: it is
> not synthesised or timed, and drives no RF hardware.
