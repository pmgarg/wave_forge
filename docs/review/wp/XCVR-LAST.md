# XCVR-LAST: run-time receive packet length (T3) and transceiver events through an SCA event channel (status)

This package follows XCVR3 (`docs/review/wp/XCVR3.md`, "Known issues / future work", items 1 and 2).
The rows are those of `docs/review/07-winnf-facilities-gap-analysis.md`, section 8. The
Transceiver is TS-0008-aligned. This file cites section numbers of the official text only.

**Status: done.** Both items landed and are tested. The library Transceiver is now 1.3.0, and
`wf library check` shows no drift in the example.

## Item 1: run-time receive packet length (row T3, TS-0008 §3.1.10, §3.3.1.2, §3.1.8.1.8)

The design is the one in XCVR3. No part of it was changed.

**Interface.** The new interface is `XcvrRxPacketControl.set_length`:
- request `XcvrRxPacketLength {length u32, range 1..256}`;
- reply `XcvrRxPacketAck {status i32, length u32}`, where `length` is the length in force.

It sits on a new provides port `rx_packets`, placed after `time`. The mailbox op numbers 0..7 and
reply numbers 0..3 are therefore unchanged. The new op is 8 (`MBOX_OP_RX_PACKETS_SET_LENGTH`) and
its reply is 4.

**Property.** `rx_packet_length` is readonly, kinds `query`, default 256, and comes last. The
FPGA register count goes from 42 to 43.

**Behaviour.** The C model (Linux and RTOS share `Transceiver_logic.h`) and the RTL core
(`Transceiver_core.sv`) behave the same way:
- The length is read when a block is released on rx0, so a new length applies from the next block.
  A reset keeps it.
- A released block of `count` samples goes out as packets of L samples, then one packet with the
  rest.
- Packet k carries `first_sample + kL` and is stamped burst start + loopback delay +
  (first + kL)/rate. For k = 0 this is the block's release time, as before.
- Flag 1 stays on the first packet and flag 2 on the last. A new flag 8 marks the last packet of
  the block. Flag 4 is on every packet.
- I/Q pairs after `count` are zero.
- The AGC still measures the whole block once.
- On an rx0 overflow, the rest of the block is lost: one error 3 whose detail is the number of
  packets lost. `rx_blocks` counts blocks delivered in full.
- A length outside 1..256 is refused with error 8 (mask 0, burst 0, detail 0) and a reply with
  status -1 and the length in force. Both the generated range check and the handler refuse it.

The RTL computes the stamp of each later packet with a second divider while the egress waits
between packets (tvalid low). The hold slot stays reserved until the block's last packet has gone
out.

**Difference from TS-0008.** §3.1.10.1.1 applies a new length to Rx bursts created afterwards.
This model applies it from the next released block, because receive bursts do not gate the
loopback data. One length serves every receive channel. The maximum (256, the block size) is fixed
by the message range; there is no separate capability property for it.

**Example.** The example application has a new step 7:
1. It sends `set_length(100)`, which is accepted, then `set_length(0)`, which is refused
   (error 8, length still 100).
2. It creates an absolute burst of 512 samples.
3. It checks that each block comes back as 100 + 100 + 56 samples, checking stamps, offsets,
   counts, flags, the first and last I/Q pairs and the zero padding.

New properties: `rx_packets`, `packets_ok`.

**Row T3.** Moves from Partial to **Covered on the host**.

## Item 2: transceiver events through an SCA event channel (row T8)

The changes to `examples/transceiver_loopback/model.json`:
- `standard` is now `{"name": "sca", "version": "4.1", "profile": "lightweight"}`;
- `c_events` has `"event_channel": "XcvrEventChannel"`;
- `c_errors` and `c_gain` stay point-to-point.

The SAD carries the `c_events.consumer` half (app.events ← `domainfinder type="eventchannel"
name="XcvrEventChannel"`). The DCD carries the `c_events.supplier` half (xcvr.events →
channel). Both are valid against the official DTDs (existing test).

What works end to end:
- **sca_demo (host_linux).** Step "create: 2 event-channel connection(s) of the SAD/DCDs made, 1
  channel(s) created; push reached 1/1 consumer(s)". releaseObject breaks the connections. 120
  steps, status ok, 0 heap violations.
- **`wf run --sca`.** Passes on host_linux, host_split and host_fpga. The application sees the
  transceiver events (`events_seen` 63 / 65 / 57) and passes all its checks, packets included.
- Only host_linux builds `sca_demo`. host_split and host_fpga build `wf_apu_main_sca`.

**Fix needed for host_split.** `wf run --sca` on host_split hung:
- `wf run` started the RTOS-simulator process with `--control`.
- The facade drives only the application components of a remote process (create() skips devices).
- That process hosts only the transceiver device, so no control link was ever opened.

Fixed in `host/wf/buildsys.py` (`_controlled_processes`, marked XCVR-LAST): a remote process is
driven over the control link only when it hosts an application component.
`tests/sca_framework/test_fw_split.py -k wf_run_sca`: 7 passed.

**Limit.** The channel connection is the facade's event-channel table, read from the SAD and DCDs,
and sca_demo shows a push through it. The transceiver's `XcvrEvent` messages still travel on the
generated `c_events` transport: local queue, shared memory or AXI-Stream, depending on the
deployment. They do not go through the channel.

**Row T8.** Stays **Covered on the host**. The text now names the channel routing.

## Files changed

**Library.** Version 1.2.0 → 1.3.0; re-stamped, then synced with `xcvr2/bin/sync.py`.
- `library/components/transceiver.json`: messages, interface, port, property, handlers,
  descriptions.
- `library/user/Transceiver/`: `Transceiver_logic.h` (`xcvr_deliver`, `xcvr_on_set_packet_length`,
  `..._out_of_range`), `Transceiver_state.h`, `Transceiver_linux_c.c`, `Transceiver_rtos_c.c`,
  `Transceiver_core.sv`, `test_Transceiver.c`.

**Example** (`examples/transceiver_loopback/`):
- `model.json`: port `rx_packets`, connection `c_rx_packets` (local_queue, shm_ring, axi_lite),
  app properties and handler, `standard` sca, `event_channel` on `c_events`, library record.
- `user/Transceiver/*`: library copies.
- `user/XcvrLoopbackApp/XcvrLoopbackApp_linux_c.c`, `XcvrLoopbackApp_state.h`,
  `test_XcvrLoopbackApp.c`.

**Tests.**
- `tests/fpga/xcvr/xcvr_ref.{c,h}`: op 8, reply stream, counter, `xref_pending_packets`.
- `tests/fpga/xcvr/tb_xcvr_diff.cpp`:
  - random `set_length` (edges, refused values) and a packet scenario;
  - a capture guard: before a step that can release blocks, the length goes back to 256 when the
    held blocks would exceed the harness's 64 rx0 messages;
  - the 16th counter;
  - directed checks of op 8 with wrong lengths, unknown ops 9, 10, 77 and 255, and refusals;
  - independent packetization checks at L = 100, 1, 256 and 64.
- `tests/fpga/test_transceiver_fpga.py`:
  - ops and replies, 43 registers, `c_rx_packets` on axi_lite;
  - outcome histograms (set_length, packets); the outcome seed is now 7;
  - a new mutation test (packet stamp off by 1 ns);
  - end-to-end packet asserts.
- `tests/tooling/test_transceiver_loopback.py`: surface asserts and `test_receive_packets_in_the_run`.
- `tests/sca_framework/test_fw_event_connections.py` (marked XCVR-LAST): `variant()` first clears
  any existing `event_channel`. Three new tests: the example's SAD/DCD halves, the example's
  sca_demo push, and `wf run --sca` delivering the events.

**Shared, small and marked.**
- `host/wf/buildsys.py` (`_controlled_processes`).
- `docs/user-guide.md` (one paragraph, `<!-- XCVR-LAST -->`).

**Docs.**
- `docs/review/07-winnf-facilities-gap-analysis.md` section 8: rows T3 and T8, the totals, the notes.
- `docs/known-issues.md`: the two rows are removed from 2a; two limits are added to section 4.
- `docs/review/wp/XCVR3.md`: item 1 is marked done.

## Tests run

Unit tests (`wf test --strict`, host_linux):
- `test_Transceiver`: 85 tests (36 user, 4 of them new), 0 failed.
- `test_XcvrLoopbackApp`: 52 tests (3 user, 1 new), 0 failed.
- 0 heap violations.

Differential testbench, final version, built by hand like the pytest fixture, 4000 steps each:
- seeds 1, 2 and 13 with config 0, and seeds 3 to 20 with config 1: all PASS, 0 failures;
- with config 1, 31 to 79 % of the rx0 messages are packets that come before the last packet of
  their block.

Also run:
- RTL lint (`make lint` in the generated host_fpga sim, `-Wall`): clean.
- Register testbench: `PASS tb_Transceiver: registers=43 ... errors=0`.
- `pytest tests/fpga/test_transceiver_fpga.py`: 18 passed. This includes 6 differential seeds,
  the outcome histogram, two mutation tests and host_fpga end to end.
- `pytest tests/sca_framework/test_fw_event_connections.py`: 19 passed.
- `pytest tests/sca_framework/test_fw_split.py -k wf_run_sca`: 7 passed.

Required command (see "Final verification" below for the last run):
`pytest tests/fpga tests/tooling/test_transceiver_loopback.py tests/core/test_xcvr_rules.py
tests/native/test_streams.py tests/sca_framework/test_fw_event_connections.py tests/studio -k
"transceiver or stream" -q -p no:cacheprovider`: 63 passed, 284 deselected.

Example, all three deployments, with the default backends (native, sca, sca_corba, plus fpga on
host_fpga):
- `wf generate`, `wf build --strict -j 2`, `wf test --strict`, `wf run --sca`: all rc 0;
- `wf test --strict` PASS with 0 heap violations;
- `xcvr.rx_packet_length` is 100, `app.packets_ok` is true and `rx_overflows` is 0.

### Final verification

Run on the final tree, 2026-12-17 03:20–03:24 UTC:
- The required pytest command: **63 passed, 284 deselected**, 0 failed (159.8 s).
- `pytest tests/sca_framework/test_fw_event_connections.py tests/core/test_stream_rules.py`: 45
  passed.
- `wf generate` (default backends), `wf build --strict -j 2` and `wf test --strict` of
  `examples/transceiver_loopback` gave **RESULT: PASS** with 0 heap violations on all three
  deployments:
  - host_linux and host_split: `test_Transceiver` 85 tests, 0 failed; `test_XcvrLoopbackApp` 52
    tests, 0 failed;
  - host_fpga: `test_XcvrLoopbackApp` 52 tests, 0 failed, with the transceiver as RTL in
    Verilator.

## What remains

- The length applies per released block, not per receive burst as TS-0008 has it. There is one
  length for all channels, and the maximum is the block size (see `docs/known-issues.md` section 4).
- Transceiver events do not travel through the event channel; the channel connection is shown by
  the facade's push.
- No sca_demo step exercises `set_length`. The demo is generated from the SCA templates, which
  SCA-LAST owns. The behaviour is covered by the unit tests, the system run and the differential
  testbench.
- Seen while testing, not fixed (SCA generator area): under `wf run --sca`, `enabled()` for a
  remote application component also needs a configurable scalar property.

## User-guide text

Receive packets. `rx_packets.set_length` (1 to 256 samples, default 256) sets how a received block
is cut on `rx0`, from the next block on. A block of 256 samples at length 100 comes back as
packets of 100, 100 and 56 samples. Each packet has its own `first_sample` and `time_ns`, flag 8
marks the last packet of a block, and I/Q pairs after `count` are zero. Other lengths are refused
(status -1, error 8) and the length in force stays; the readonly `rx_packet_length` shows it.
TS-0008 applies a new length to bursts created afterwards; this model applies it from the next
released block.

Event channel. In `examples/transceiver_loopback` (standard `sca`, lightweight), `c_events` names
the SCA event channel `XcvrEventChannel`. The SAD and DCD carry the two halves of the connection.
The facade creates the channel and makes the connection in create(), and breaks it in
releaseObject(). The transceiver's events still travel on the `c_events` transport. Run
`wf run OUT --sca` to start the application through the facade.
