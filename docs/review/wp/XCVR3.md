# XCVR3: Transceiver receive packet length, events through an event channel, time gate (status)

Follows WINNF-XCVR, WINNF-XCVR2 and FPGA-XCVR. Rows are those of
docs/review/07-winnf-facilities-gap-analysis.md (section 2.2, status in section 8.1).

**Status: frozen.** Only item 3, a documentation correction, landed. Items 1 and 2 were started but
were not complete and tested when the freeze came. They were backed out by hand, so the library,
the example and the tests are as they were before this package. Rows T3 and T8 in section 8.1 keep
their status: T3 Partial, T8 Covered on the host.

## What landed

**Item 3: the time gate claim.** FPGA-XCVR.md said the PL time gate was wired into the FPGA
Transceiver. That was wrong. `library/user/Transceiver/Transceiver_core.sv` times blocks with its
own hold table and does not instantiate `hdl/wf_axis_time_gate.sv`.

Decision: keep the core's logic and correct the documents. The shared gate does not fit:

- The gate is a FIFO on one stream: it holds the head packet until its time comes. The core holds
  up to 32 blocks from several bursts and channels, which arrive out of time order, and releases
  the earliest due block first. This is the order that the C model, and the differential testbench
  `tests/fpga/xcvr`, fix. With the gate, a later block at the head of the queue would block an
  earlier one.
- The core starts rx0 output only once a block is due, so a gate placed after it would never wait.
- The gate stays the building block for a per-channel transmit path in time order, towards a DAC.
  It is tested on its own in `hdl/tb/tb_wf_axis_time_gate.cpp`.

Files changed:

- `docs/review/wp/FPGA-XCVR.md`: the task 3 bullet and row T4 of its table.
- `docs/review/wp/WINNF-XCVR2.md`: the T4 row note.

Each change is marked "XCVR3".

These were checked and are already correct, so they were not changed:

- `docs/user-guide.md`: "has its own testbench but is not wired into the FPGA transceiver".
- docs/review/07, section 8.2, "Notes on the evidence".

**Flaky test fixed:** `tests/tooling/test_transceiver_loopback.py::test_strobe_states_and_policy_in_the_run`
failed 2 times in 8 runs under load.

- **Symptom.** In STOP-BUG's log, `assert (2 == 0)` on "all idle at the end": the transmit
  group state was still PROCESSING.
- **Cause.** A timing assumption in the example application, not a race in the Transceiver. The
  application finished, and requested the stop of the run, on the *start* event of the strobed
  burst. That burst is 512 samples (512 µs) long. Under load the run stopped before the
  Transceiver's `due` timer ended the burst, so the final property snapshot showed a channel still
  PROCESSING.
- **Fix.** `examples/transceiver_loopback/user/XcvrLoopbackApp/XcvrLoopbackApp_linux_c.c` (marked
  "XCVR3"). After the start event checks `strobed_ok`, the application waits in a new phase
  `PH_WAIT_STROBED_END` for that burst's stop event (kind 2), then finishes. The existing
  5-second phase timeout bounds the wait.
- **What did not change.** No assertion of the test changed. The Transceiver code is unchanged.
- The same check in `tests/fpga/test_transceiver_fpga.py` (host_fpga) benefits in the same way.

## What was backed out (no git command used)

Items 1 and 2 were reverted with a reverse patch of this package's own diff, applied with
`patch -R`. Before it ran, `git status` showed no change by another agent in these paths.

The library and example are now unchanged:

- `library/components/transceiver.json` is back to version 1.2.0, hash `sha256:7d78978b…`.
- `library/user/Transceiver/*` and `examples/transceiver_loopback/` are unchanged.
- `wf library check examples/transceiver_loopback/model.json` reports CURRENT and 0 with drift.
- `wf library stamp --check` returns 0.

## Known issues / future work

1. **T3: receive packet length (TS-0008 §3.1.10, §3.3.1.2, §3.1.8.1.8, §2.3.2.1.3).** Done
   later, following the design below, by XCVR-LAST (`docs/review/wp/XCVR-LAST.md`). At the time of
   this package it was not implemented. The C model part was written and then backed out, because the RTL core and the
   differential testbench were not changed to match, and the tests did not run. The design worked
   out, for whoever picks it up:
   - **Interface.** A new interface `XcvrRxPacketControl`, operation `set_length`:
     - request `XcvrRxPacketLength {length u32, range 1..256}`;
     - reply `XcvrRxPacketAck {status i32, length in force u32}`.
     It goes on a new provides port `rx_packets` placed after `time`, so the existing mailbox op
     numbers 0..7 and reply numbers 0..3 stay the same; the new op is 8 and its reply 4.
   - **Property.** A readonly query property `rx_packet_length` (default 256), appended last. The
     generated register count goes from 42 to 43.
   - **Refusal.** A length outside 1..256 gets error 8 with detail 0, plus status -1 and the length
     in force. The generated range check and the handler both refuse it.
   - **When a new length applies.** The length is read when a block is released on rx0, so a new
     length applies from the next block: a packet boundary. A reset keeps it.
     - TS-0008 latches it when a receive burst is created. This model does not gate receive data by
       receive bursts, so it cannot latch it there.
   - **Packets.** A block of `count` samples becomes `count / L` packets of L samples, then one of
     the remainder.
     - Packet k has `first_sample + k*L`, and `time_ns = start + delay + (first + k*L) / rate`.
     - Flag 1 is on the first packet, flag 2 on the last, and a new flag 8 ("last packet of the
       block") also on the last.
     - I/Q pairs after `count` are zero.
     - The AGC still measures the whole block once.
     - On an rx0 overflow, the rest of the block is lost; the error detail gives the number of
       packets lost.
   - **The hold table** needs two more fields per block: burst start plus loopback delay, and the
     sample rate.
   - **RTL.** The rx0 egress turns into a per-packet streamer:
     - it needs an offset register, the length latched at release, and a second `wf_divu` for the
       packet stamps, which is not needed for k = 0;
     - it reads the payload at `offset + j`, outputs 0 at or after `count`, and keeps `h_rel` set
       until the last packet;
     - the mailbox decode gets op 8 (4 bytes) and reply 4 (8 bytes).
     The differential testbench needs op 8 in `xcvr_ref.c` and its random request mix, and the
     example application needs a phase that sets the length and checks each packet. The design
     looked sound; no hardware is needed.
2. **Item 2: Transceiver events through an SCA event channel in the example.** Not done. It needs
   the example's `standard` changed from `native` to `sca` (profile lightweight), because the SCA
   backend produces nothing for a native model, and `"event_channel": "XcvrEventChannel"` on
   `c_events`.
   - With that change, `wf generate` gives `TransceiverLoopback.sad.xml` with the
     `c_events.consumer` half and the DCD with the `c_events.supplier` half. This was tried in a
     scratch copy and validates with 0 errors and 0 warnings.
   - It was not landed for three reasons:
     - On 17 December, a build with the default backends failed in another package's in-progress
       generated code (`wf_sca/DomainRegistration.hpp`), so the example could not be tested end to
       end.
     - `tests/sca_framework/test_fw_event_connections.py::variant` must first clear any existing
       `event_channel`. Otherwise `test_native_output_is_unchanged_by_the_channel` breaks.
     - Every default-backend build of the example would then also build the SCA tree.
3. The FPGA mailbox `irq` is still not routed to an interrupt controller (T8). Unchanged.

## Tests (run at the freeze)

- `python3 -m pytest tests/fpga tests/tooling/test_transceiver_loopback.py tests/native/test_streams.py -q -p no:cacheprovider`:
  **201 passed**, 0 failed, in 459.5 s, on the tree after the back-out (17 December).
- The formerly flaky test, 10 times in a row:
  `pytest tests/tooling/test_transceiver_loopback.py -k "strobe_states_and_policy or bursts_stamps"`.
  Each run covers host_linux and host_split.
  - **10/10 runs passed**, 4 passed each.
  - Runs 1 to 6 ran while the 201-test suite above was also running on the shared 4 cores.
- After the application change: `pytest tests/fpga/test_transceiver_fpga.py -k "host_fpga or application or mailbox or stamps"`:
  **6 passed**.
- `wf library check examples/transceiver_loopback/model.json`: Transceiver 1.2.0 CURRENT,
  0 with drift.

## User-guide text

None to add. The user-guide sentence on `hdl/wf_axis_time_gate.sv` ("has its own testbench but is
not wired into the FPGA transceiver") is already correct.
