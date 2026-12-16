# Contract requests from package F (FPGA backend)

None of these blocks package F: the backend, the Verilated process and their tests work with the
contract and the other packages as they are. Each request says what was done in the meantime.

## F-1: `wf run --set` for an instance in a Verilated FPGA process (RESOLVED: `wf run OUT --set phy.gain=3` works)

**What.** The process contract (section 7) gives every process `--set <instance>.<property>=<value>`.
`wf_<process>` of a `verilated_process` implements it: the value is range checked and written to
the property register before CONTROL.ENABLE is set (`wf_pl_sim --set phy.gain=77` works and is
tested in `tests/fpga/test_fpga_process.py`). `wf run` rejects the same override before it starts
anything: `instance 'phy' is an FPGA block; its properties are registers, not process arguments`
(`host/wf/buildsys.py`, `check_overrides`).

**Requested.** Either let `wf run` accept `--set` for an FPGA instance whose process has
`execution: verilated_process` (the process does the register write), or state in section 7 that
overrides do not apply to FPGA instances. For a real board the first variant needs the software
side to do the write through `gen/fpga/include/<Component>_regs.h`; nothing generates that call today.

**Meanwhile.** `wf_<process>` keeps the argument. It ignores `--set` for instances of other
processes, and fails with `failed_step: "configure"` for an unknown or read-only property or a bad
value of one of its own instances.

## F-2: model rules that only the FPGA backend checks

**What.** `wf.generators.fpga.plan(ir)` raises `FpgaBackendError` (a `ValueError`) for models the
resolver accepts:

1. the register map of a component (16 bytes of standard registers plus 4 or 8 bytes per property)
   does not fit in `2^board.fpga.axi_lite_addr_bits` bytes;
2. two connections end at the same `provides` port of an FPGA instance (no merge logic is generated);
3. FPGA instances of one deployment are placed in more than one process (one PL top level only);
4. two property ids, or two port ids, of an FPGA component differ only in case (the generated C
   macros and SystemVerilog parameters are upper case);
5. a board has FPGA instances but its pack has no `fpga.axi_lite_addr_bits` or
   `fpga.axi_stream_data_bits`.

`wf generate` catches `GenerationConflict` only, so these reach the user as a Python traceback.

**Requested.** Report these as resolver diagnostics with a model path (preferred), or let
`wf generate` print any backend `ValueError` as `error: ...` and exit non-zero.

**Meanwhile.** The messages name the instance, port or component and say what to change.

## F-3: binding a message connection to `axi_lite`

**What.** The board packs offer `axi_lite` and `axi_stream` as transports for a CPU-to-FPGA
connection. The FPGA backend carries messages on AXI4-Stream only; AXI4-Lite carries the property
registers. A connection bound to `axi_lite` still gets a stream port on the wrapper and no bridge.

**Requested.** Decide whether `axi_lite` is a valid binding for a message connection. If it stays,
it needs a defined register mailbox (not designed, not generated).

**Meanwhile.** `gen/fpga/README.md` lists "no mailbox bridge" under the limits of this version. The
reference waveform uses `axi_stream` for both FPGA connections.

## F-4: names and behaviour the FPGA process shares with other packages

For the record, so that section 5 and 7 can name them. All of this is implemented and tested.

- `gen/fpga/sim/CMakeLists.txt` defines the target `wf_<process>`; it expects the targets
  `wf_runtime` and `wf_platform_posix` and the variables `WF_USER_DIR` and (optionally) `WF_STRICT`.
  The executable is placed in `${CMAKE_BINARY_DIR}`. It defines `wf_main()` only; `main()` comes
  from `wf_platform_posix`. With `WF_STRICT` it links `wf_heap_guard` so that the merged report of
  `wf run` (`heap_guard` is true only when every process says so) is not turned off by the FPGA
  process. That process is a model of hardware and uses the C++ heap; it has no strict context.
- Ring endpoint: `<model id>.<connection id>`; the runtime appends `WF_RUN_ID`. Geometry:
  `queue_depth` of the connection, `max_frame_bytes = 24 + max_wire_bytes` of the message. The
  sending side owns the ring.
- `WF_RESULT` of the FPGA process: the keys of the native processes, plus per connection
  `"role": "rx"|"tx"`, `"link": "up"|"down"|"mismatch"`, `beats`, and the stop reconciliation
  (review 05, F-03): rx `undelivered`, `ring_left`, `abandoned`; tx `unsent`, `partial`,
  `abandoned`; plus per instance `status_register`, plus
  `"sim": {cycles, idle_sleeps, protocol_errors, abandoned, wall_ms}`. Any abandoned frame makes
  the status `failed` with `failed_step: "stop"`; `wf run` sums the counts per connection and as
  `summary.abandoned_at_stop`. On rx, `delivered` counts packets the RTL accepted completely at
  the AXI4-Stream handshake. The tx side has no `deadline_miss` (it was a constant 0): the
  receiving process counts deadline misses of that direction.
- `deadline_miss` on a connection into the Verilated FPGA is counted like the runtime counts it
  (frame taken from the ring later than `send_time_us + deadline_us`). On a loaded host a few
  frames of the reference run (deadline 2000 us on `c_mac_phy`) are late by 2 to 4 ms. That is
  host scheduling of a polled ring, not a property of the design; `wf run` reports the count and
  still ends `ok`.
