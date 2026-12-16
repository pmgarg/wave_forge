# FIX-FPGA: review 05 findings F-10, F-11, F-13 (previously WONT FIX)

Status: DONE (20:45 UTC); edge cases and failure tests extended after the time limit was lifted (21:00 UTC). Review 05 = `docs/review/05-sca-and-fpga.md`, FPGA notes F-10, F-11 and F-13.

| Finding | Status | What |
|---|---|---|
| F-10 64-bit registers not atomic | FIXED | Shadow LO register, HI write commits both words in one cycle; LO read captures HI (read-only and read-write). C header, accessors, README, register map document the order. |
| F-13 asynchronous FIFO read | FIXED | `wf_sync_fifo` gets a registered-read (block RAM) variant: `REG_READ` = 0 / 1 / -1 (automatic, registered from 128 words). |
| F-11 register-access responses | PARTLY CHANGED + justified | New generation option `fpga.axi_lite_ro_write_response` = `okay` (default) / `slverr`. Unmapped = SLVERR and ignored low address bits kept, with the AXI4-Lite justification below. |

## F-10: atomic 64-bit properties

- RTL (`host/wf/generators/fpga/templates/regs.sv.j2`): for each 64-bit read-write property a
  `<sig>_lo_shadow_q` register (reset = LO of the default). The LO write (with WSTRB) goes to the
  shadow only; the HI write loads `<sig>_q[31:0] <= shadow` and the strobed HI bytes in the same
  edge. Reads: LO returns the committed LO and captures the committed HI into `<sig>_hi_q`; HI
  returns the capture (was already so for read-only properties, now also for read-write).
- Software: `<C>_regs.h` documents the protocol, defines `<C>_REGS_WIDE_ATOMIC`, and the get/set
  accessors keep LO-then-HI order (they already did; comments fixed). `regs.md`, the generated
  README, `wf_reg_io.h` and the regmap JSON (`bus.wide_registers`) say the same.
- The Verilated process (`pl_sim_main.cpp.j2`) and the WP-C `<C>_Device` adapter already use
  LO-then-HI order through the accessors; `tests/fpga/test_fpga_sca_device.py` passes unchanged.
- Generated testbench (`tb.cpp.j2`): register walk keeps the protocol (`rd_reg`/`wr_reg`), and a
  new check that a LO write alone changes nothing until the HI write.
- New Verilator test `tests/fpga/regs64/tb_regs64.cpp` (driven by `tests/fpga/test_fpga_regs64.py`):
  the core-side outputs of `Framer_regs` (synthetic model: u64, f64, i64 read-write; u64 read-only)
  are sampled EVERY cycle while software writes LO, waits 0..40 cycles (sometimes reading the
  property in between), writes HI. Seed 1: 2130 writes, 68780 cycles with a LO written and HI
  pending, 321579 core samples, torn=0. Reads of a counter whose HI word changes every cycle,
  with 0..40 cycles between LO and HI: 870 reads, no torn pair. Mutation checks: the old
  write-through block shows torn samples (FAIL); a HI read without capture FAILs.
- Edge cases in `tb_regs64` (seed 1: 429 strobed writes, 229 HI-only writes, 188 rst_n pulses
  between LO and HI): random WSTRB on both words (LO strobes merge into the shadow, HI strobes into
  the committed HI), HI written with no LO before it (commits the shadow = committed LO), and a one-
  or two-cycle rst_n pulse between LO and HI (core goes to the reset value, never the half-written
  one; the shadow resets too). Extra mutants: shadow not reset, HI strobes ignored -> both FAIL.
- Generated testbench mutation: the old write-through block fails `tb_Framer` with
  "PROP_EPOCH_LO: a LO write alone changed the value".

## F-13: registered-read FIFO

- `hdl/wf_sync_fifo.sv`: new parameter `REG_READ` (-1 automatic, 0 combinational, 1 registered);
  `AUTO_REG_READ_DEPTH` = 128. Registered variant: synchronous memory read with enable into an
  output register (`out_q`), fetch when the memory holds a word and the output is empty or popped,
  so back-to-back reads run at one word per cycle; first word offered 2 cycles after the write
  (1 for the combinational read). Same interface, level, full/empty and reset rules; a fetched
  address never equals the one written in the same cycle. Default instances (DEPTH 16 in the
  reference cores) keep the combinational read.
- `hdl/tb/tb_wf_sync_fifo.cpp`: checks the exact cycle each word becomes visible (catches bubbles
  and early data), counts back-to-back reads, pops when full, pushes when empty; parametrised by
  `-DTB_DEPTH -DTB_REG_READ -DTB_NAME`. `hdl/tb/Makefile`: two more runs, `tb_wf_sync_fifo_reg`
  (DEPTH 8, REG_READ=1) and `tb_wf_sync_fifo_auto` (DEPTH 128, automatic).
- `REG_READ` outside -1..1 is refused by Verilator, Icarus and Yosys (guard in the style of the
  DEPTH guard of F-05), tested for each tool.
- `tests/fpga/test_fpga_fifo.py`: lint -Wall of 7 configurations; both variants and the automatic
  choice at 64 (combinational) and 128 (registered) and DEPTH 2; 3 mutants of the registered read
  (bubble, fetch from empty, wrong level) all FAIL; Yosys 0.33 `synth_xilinx -family xcup`:
  automatic DEPTH 16 -> RAM32M16, 64 -> RAM64M8, 128 -> RAMB18E2, REG_READ=1 at 512 -> RAMB18E2,
  2048 -> RAMB36E2. (RAM-style evidence only; no Vivado run, no timing.)
- Note: Yosys also maps the combinational form to block RAM at DEPTH 1024, by absorbing the
  registered read pointer as the BRAM address register; the registered variant is the portable form.

## F-11: register-access responses

Re-checked against the AMBA AXI and ACE protocol specification (ARM IHI 0022), chapters on
unaligned transfers, write strobes, read/write response structure and the AXI4-Lite subset:

- Low address bits ignored: correct and kept. AXI4-Lite has no AxSIZE: every transfer is the
  full data-bus width, and an unaligned address is allowed; the bytes that are valid are given by
  the address within the aligned word and, for writes, by WSTRB (the master must not strobe bytes
  below the start address). So the slave decodes the aligned word, returns the whole word on a
  read and writes the strobed bytes. Returning SLVERR for an unaligned address would be a
  stricter local policy, not an AXI rule; Arm cores raise an alignment fault for unaligned
  Device-memory accesses before they reach the bus anyway.
- Unmapped address -> SLVERR on read and write: kept. SLVERR is the response for "reached the
  slave, but error"; an access to an address no register exists at is a software bug that should
  be visible. (DECERR stays the interconnect's answer for addresses outside every slave.)
- Write to a read-only register: OKAY by default, SLVERR as an option. The spec makes neither
  mandatory. OKAY is the safe default: on the Zynq UltraScale+ cores an error response to a store
  to Device memory is reported as an asynchronous external abort (SError), which Linux treats as
  fatal, so a harmless stray write would take the system down. Systems that prefer to report it
  set board pack `fpga.axi_lite_ro_write_response: "slverr"` (schema: `schemas/board-pack.schema.json`,
  validation: `model.ro_write_response_of`). The RTL then answers SLVERR for every read-only
  register (ID, VERSION, STATUS, read-only properties), still ignores the data, and OKAY for the rest.
  `<C>_regs.h` defines `<C>_REGS_RO_WRITE_SLVERR`; regs JSON `bus.read_only_write_response`.
- The generated testbench now also checks unaligned accesses: each byte lane written through an
  address with non-zero low bits (only the strobed byte changes, an unaligned read returns the
  word), and unaligned unmapped accesses answer SLVERR. A mutant that answers SLVERR for an
  unaligned address fails it.
- Tests: default OKAY (JSON, header, RTL comment); option SLVERR: RTL decode list, generated
  testbench passes and checks BRESP of every read-only register; a mutant answering OKAY for
  ID/VERSION/STATUS fails it; an unknown value is refused by the schema and the generator.

## Files changed

- `host/wf/generators/fpga/templates/regs.sv.j2` (F-10 shadow/commit/capture, F-11 option)
- `host/wf/generators/fpga/model.py` (`ro_write_response_of`, component fields `ro_write_response`, `ro_write_slverr`)
- `host/wf/generators/fpga/__init__.py` (regmap JSON `bus` entries)
- `host/wf/generators/fpga/templates/regs.h.j2`, `regs.md.j2`, `README.md.j2`, `wf_reg_io.h.tmpl` (documentation, macros)
- `host/wf/generators/fpga/templates/tb.cpp.j2` (64-bit protocol in the register walk, LO-alone check, RO write response)
- `schemas/board-pack.schema.json` (one optional key `fpga.axi_lite_ro_write_response`)
- `hdl/wf_sync_fifo.sv`, `hdl/tb/tb_wf_sync_fifo.cpp`, `hdl/tb/Makefile` (two FIFO targets)
- `tests/fpga/test_fpga_generate.py` (expected regmap `bus` dict)
- NEW `tests/fpga/test_fpga_regs64.py`, `tests/fpga/regs64/tb_regs64.cpp`, `tests/fpga/test_fpga_fifo.py`

## Test commands and results

- `pytest tests/fpga -q` -> 120 passed in 212 s (before the last added test); then
  `pytest tests/fpga/test_fpga_regs64.py -q` -> 11 passed, `pytest tests/fpga/test_fpga_generate.py tests/fpga/test_fpga_sca_device.py -q` -> 37 passed.
- `pytest tests/packs/test_validate.py -q` -> 76 passed (schema change).
- `make -C hdl/tb OBJ_DIR=<scratch>` -> all six library testbenches PASS (fifo, fifo_reg, fifo_auto, register slice, time counter, time gate).
- `wf generate examples/ref_waveform/model.json --deployment host_full --out <scratch>` then
  `wf test <scratch> --strict` -> RESULT: PASS (component tests 2/2, system run ok, phy.loop_count=2000, heap violations 0).
- Verilator warnings stay fatal: generated `sim/Makefile` and `sim/CMakeLists.txt` unchanged
  (no -Wno-fatal); new library variants lint clean with -Wall; the stand-alone register-block
  build of `tb_regs64` waives only UNUSEDPARAM (stream constants used by the wrapper, not by the block).

## Work-arounds for other packages' in-flight changes (marked `FIX-FPGA hook`)

- `tests/fpga/twoproc/wf_standin_runtime.c`: the Verilated process now calls `wf_time_now`
  (FPGA-XCVR); the stand-in runtime got a stub that returns WF_UNAVAILABLE, so the process uses
  its `wf_now_us()` fallback. Without it 9 tests of `test_fpga_process.py` failed to link.
- `tests/fpga/test_fpga_sca_device.py`: the generated `host_sim_platform.cpp` now uses
  `ExecParams`/`ObjectReferences` (SCA-REST, `gen/sca/src/ExecParams.cpp`); that file is added to
  the test's link line when it exists.

## What remains

- Hardware: block-RAM inference shown with Yosys only; no Vivado synthesis, timing or board run.
- Two software masters interleaving the two words of the same 64-bit property must still be
  serialised by software (WF_REG_LOCK); the hardware makes the pair atomic for the core.

## User-guide text (for docs/user-guide.md, FPGA section)

64-bit properties use two registers, LO and HI, and are atomic for the core when software keeps
the order: write LO then HI (the LO write fills a shadow register; the HI write commits both
words in one clock cycle), read LO then HI (the LO read captures the HI word). The generated
`<Component>_regs.h` accessors do this for you. Unmapped register addresses answer SLVERR; a write
to a read-only register is ignored and answers OKAY, or SLVERR if the board pack sets
`"fpga": {"axi_lite_ro_write_response": "slverr"}` (OKAY is the default because an Arm core turns
an error response on a store into a fatal abort). The two low address bits are ignored and WSTRB
selects the bytes, as AXI4-Lite specifies. The library FIFO `wf_sync_fifo` reads its memory
combinationally (LUT RAM) below 128 words and through a register (block RAM, first word one
cycle later, still one word per cycle) from 128 words on; set `REG_READ` to 0 or 1 to choose.
