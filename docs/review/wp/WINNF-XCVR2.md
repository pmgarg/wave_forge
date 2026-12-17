# WINNF-XCVR2: Transceiver facility, second slice (status)

Follows docs/review/wp/WINNF-XCVR.md. The rows T1-T15 are those of
docs/review/07-winnf-facilities-gap-analysis.md, section 2. The names are WaveForge's. The concepts
are aligned with WInnForum TS-0008; only section numbers are cited.

**Status: done.** This package covers the software items only; the FPGA transceiver is another
package. Everything runs as host simulation. No step needs real hardware. What would need
hardware is listed under "What remains".

## What was implemented

All of the transceiver logic is in `library/user/Transceiver/Transceiver_logic.h`. The Linux model
and the RTOS model share it. The example copy is byte-identical. The library entry is
`library/components/transceiver.json`:
- this package bumped it to 1.1.0, restamped the hash, and moved changed messages and interfaces
  to 0.2.0;
- the FPGA package then added `fpga_sv` and bumped it to 1.2.0.

The example's Transceiver carries the provenance record `library = {name: transceiver, version:
1.2.0, hash}`. `wf library check examples/transceiver_loopback/model.json` reports it as tracked
and CURRENT, with 0 drift; a tooling test checks this.

1. **T10 strobed bursts** (TS-0008 §2.4.2, §3.1.4)
   - A `create` with `when = 3` is accepted with status 0 and planned time 0. The burst waits for
     a strobe.
   - A strobe comes from one of two sources:
     - the new management operation `strobe` (message `XcvrStrobe {channel_mask, time_ns}`), where
       time 0 means now, a time in the past is a captured strobe, and a future time is refused
       with BAD_PARAM;
     - the simulated strobe line `strobe_period_ns`, which fires at every multiple of the period
       and catches up to the last one missed.
   - Each strobe raises event 10 (`XCVR_EV_STROBE`).
   - Every waiting strobed burst whose channels match starts at strobe + `delay_ns`. A start
     already in the past is late (error 1). Overlap is checked against the other bursts.
   - With no strobe within `strobe_timeout_ns`, the burst is dropped with error 10
     (STROBE_TIMEOUT), which the error policy also applies to.
   - `stop` cancels a burst that is still waiting.
   - The time query `which = 2` returns the time of the last strobe.
2. **T1/T2 channel counts**
   - `tx_channels` and `rx_channels` are now readwrite configure, allocation and query
     properties. They default to 1/1, range 1..4.
   - Every burst, tune, gain lock and sample block is checked per channel against
     `channel_mask`.
   - Overlap and half-duplex checks work per channel.
   - A transmit channel with no receive peer is counted as on air but is not looped back.
   - `host_sim`'s loopback front end now offers 4/4.
3. **T13 channel states**
   - New state RESETTING (3). `reset` keeps every channel in RESETTING for `reset_duration_ns`.
     During that time a `create` gets the new status BUSY (-8) / error 11. Event 7 is sent at the
     end of the reset, or at once when the duration is 0.
   - Every per-channel state change raises event 9 (`XCVR_EV_STATE`). `XcvrEvent` gained the fields
     `direction` and `state`.
   - The readonly property `channel_states` packs 4 bits per channel.
   - Design choice: state changes go out on the transceiver's own `events` port, not through the
     `wf_event_publish_state` of WINNF-WP-B. WP-B carries only the SCA admin/operational/usage
     states. Those cannot express TUNING or RESETTING, nor a state per channel and direction, nor
     a stamp in transceiver time. In the SCA framework the events port is already connected to an
     event channel (`XcvrEventChannel`).
4. **T8 error policy**
   - `error_policy` (u32) holds 2 bits per error code c, at bit 2(c-1):
     - 0 report only (the default);
     - 1 stop the burst;
     - 2 reset its channels (through RESETTING);
     - 3 is treated as report.
   - The policy applies to underflow (2), overflow (3) and strobe timeout (10). The error is always
     reported. `policy_actions` counts the actions taken.
5. **T6 simulated AGC** (TS-0008 §2.4.5)
   - Controlled by `agc_enabled`, `agc_target_mdbfs`, `agc_attack_mdb` and `agc_decay_mdb`.
   - For each received block, the peak level is computed in mdBFS with integer log2 arithmetic,
     which is deterministic. The level at the converter is peak + gain - 30 dB.
   - Above the target, the gain drops by at most the attack step. Below it, the gain rises by at
     most the decay step. The gain is clamped to the gain range.
   - Each change is an `XcvrGainReport` stamped with the block's release time.
   - The state is kept per receive channel. A channel with a gain lock keeps its gain.
   - `agc_changes` counts the changes.
6. **T11 E-XCVR-01** (`host/wf/rules_xcvr.py`, hooked into `rules_deploy.check_deployment`)
   - The rule checks each transceiver instance against the pack's `rf_frontends[]` entry for its
     domain, or the only entry: channel counts, carrier, rate, gain and duplex.
   - It also checks the `rate_hz` of a stream interface on a transceiver port.
   - The hint depends on access. For a readwrite property it says to set the property on the
     instance. For a readonly one it says the component's capability is the problem.
   - When the pack has several front ends and none is on the instance's domain, I-XCVR-01 is
     reported instead.
7. **T12 generated range checks for message fields.** Property range checks were already
   generated. New:
   - Schema: a field may now declare `range`. E-MSG-01 (`host/wf/rules_fields.py`) refuses:
     - a range on bool, bytes, an array of bool, or time;
     - min > max;
     - an integer bound that is not a value of its type.
   - IR: the range is carried in the field entry and is part of the message type hash.
   - Native generator:
     - `<Msg>_range_violation()` returns the first field outside its range, or NULL. A bound at the
       limit of its type is left out. For f32/f64 fields a NaN is never in range.
     - The receive shim of every provides port that carries a ranged message checks the range
       after the stop gate. An out-of-range message never reaches `on_<port>`. Instead it is counted
       (`<C>_out_of_range_messages()`, harness accessor) and passed to
       `on_<port>_out_of_range(self, msg, field)`.
     - The C user template and the C++ class glue and template both have the hook.
     - Generated tests: `range_<Msg>` (bounds inside, just outside, NaN) and `out_of_range` (one
       message per ranged field is refused, the spy sees the field name).
   - The Transceiver declares ranges on 6 messages and answers each out-of-range request:
     - create gets a BAD_PARAM ack;
     - tune gets a BAD_PARAM tune ack;
     - time gets a reply with valid=false;
     - a sample block is discarded;
     - every case also reports error 8.
8. **T3 interface style `stream`.** This fits the architecture: like request_reply and operations, it
   is lowered before the semantic rules, so no backend changes.
   - Declaration: `{"style": "stream", "sample_type": "ci16"|"ci32"|"cf32", "block_samples": N,
     "rate_hz": R}`.
   - `host/wf/streams.py` lowers it in place to a push interface with the same id. The interface
     keeps the three keys, so they reach the IR and E-XCVR-01. Lowering also adds the generated
     message `<id>Block`:
     - channel u8, flags u8, burst_id u32, block_seq u32, first_sample u64, time_ns u64;
     - count u16 with range 1..N;
     - iq: 2N elements of the sample type.

     With ci16 and N = 256 these are the fields of the library `XcvrSampleBlock` (a test checks
     this).
   - Ports and connections do not change. Lowering is idempotent.
   - E-STREAM-01 refuses a stream that cannot be lowered: it also has message, request, reply or
     operations keys; the `<id>Block` id is taken or too long; a forged lowered form; or stream
     keys on another style.
   - The library Transceiver keeps its explicit `XcvrSamples` push interface. Its messages carry
     extra ranges (channel 0..3), and existing models refer to `XcvrSampleBlock` by name.

Visible step in the example. `examples/transceiver_loopback`, step 6:
- the app creates a strobed burst (id 700, delay 2 ms) and sends `strobe`;
- it checks that the burst started at exactly strobe + delay (`strobed_ok`);
- it counts state events (`state_events_seen`) and checks RESETTING during the reset step.

sca_demo has no transceiver-specific step. Its steps are generic per model, and the new features
are internal to the transceiver component, so this example is where they are shown. The SCA path
is still covered by tests/sca_framework.

## T-rows closed

| Row | Before | Now | Notes |
|-----|--------|-----|-------|
| T1 transceiver as platform component | Partial | Partial | Host and RTOS models complete. No RF driver or PL transceiver (hardware, other package) |
| T2 channels, duplex | Partial | **Covered** (host) | N Tx / M Rx configurable 1..4, per-channel bursts, state, gain and AGC, 2x2 test |
| T3 sample streaming | Partial | **Covered** (software) | `stream` style with sample type, block size and rate; first-sample time and flags. Block capacity is fixed by the model; the length used per block (`count`) is set at run time |
| T4 burst creation | Partial | **Covered** (software) | strobed creation added; PL burst timing is in the FPGA package (the core's own hold table, not `wf_axis_time_gate.sv`; XCVR3 note) |
| T6 gain | Partial | **Covered** (simulation) | AGC model; a real AGC loop needs a front end |
| T8 events, errors | Partial | **Covered** | per-error policy report / stop burst / reset channel |
| T10 strobing | Missing | **Covered** (simulation) | management strobe and periodic strobe line; an electrical strobe input is hardware |
| T11 standard properties | Partial | **Covered** | E-XCVR-01 against `rf_frontends[]` |
| T12 range checks | Partial | **Covered** | properties (existing) and message fields (generated) |
| T13 channel state machine | Partial | **Covered** | RESETTING, per-channel state events, `channel_states` |

## Files changed

- Library and example:
  - `library/user/Transceiver/{Transceiver_state.h, Transceiver_logic.h, Transceiver_linux_c.c, Transceiver_rtos_c.c, test_Transceiver.c}`;
  - `library/components/transceiver.json`;
  - `examples/transceiver_loopback/model.json`;
  - `examples/transceiver_loopback/user/Transceiver/*` (byte copies);
  - `examples/transceiver_loopback/user/XcvrLoopbackApp/{XcvrLoopbackApp_linux_c.c, XcvrLoopbackApp_state.h}`.
- Compiler:
  - new: `host/wf/rules_xcvr.py`, `host/wf/rules_fields.py`, `host/wf/streams.py`;
  - hooks: `host/wf/rules_deploy.py`, `host/wf/resolve.py`, `host/wf/lower.py`;
  - `host/wf/agent/checks.py` (E-XCVR-01, I-XCVR-01, E-MSG-01, E-STREAM-01).
- Schema (shared): `schemas/model.schema.json` (field `range`, style `stream` with its three keys,
  `messages` may be empty).
- Studio (follow-up, marked "XCVR2 hook"):
  - `studio/src/types.ts`, `studio/src/modelOps.ts`;
  - `studio/src/components/TypesPanel.tsx`, `studio/src/components/ConnectionEdge.tsx`;
  - `host/wf/service.py` (stream entries in the transports view).
- Native generator:
  - `host/wf/generators/native/view.py`;
  - templates `message.h.j2`, `message_codec.c.j2`, `component_gen.c.j2`, `component_internal.h.j2`,
    `component.h.j2`, `component.hpp.j2`, `user_impl.c.j2`, `user_impl_class.cpp.j2`,
    `test_harness.h.j2`, `test_harness.c.j2`, `test_component_gen.c.j2`.
- Pack: `packs/boards/host_sim.json` (loopback front end 4/4).
- Tests:
  - new: `tests/core/test_xcvr_rules.py`, `tests/core/test_field_range_rules.py`,
    `tests/core/test_stream_rules.py`, `tests/native/test_field_ranges.py`, `tests/native/test_streams.py`;
  - new fixtures: `tests/native/fixtures/field_ranges/`, `tests/native/fixtures/stream/` (with
    `stream_only.json`);
  - new (follow-up): `tests/studio/test_studio_stream.py`, `tests/studio/browser_stream.cjs`;
  - changed: `tests/tooling/test_transceiver_loopback.py`, `tests/packs/test_rf_frontends.py`.

## Tests

| Command | Result |
|---------|--------|
| `pytest tests/tooling/test_transceiver_loopback.py tests/packs tests/core -q` | 628 passed, 1 skipped (pack acceptance suite, needs `WF_PACK_E2E=1`) |
| `wf test --strict` transceiver_loopback, host_linux and host_split (inside the tooling test) | PASS, 0 heap violations, every connection carries traffic, `strobed_ok`, 1 strobe, all channels idle at the end |
| Transceiver unit tests (`test_Transceiver`, host_linux) | 76 tests (17 new feature tests plus the generated range and out-of-range tests), 0 failed, heap 0 |
| `pytest tests/native/test_field_ranges.py` | 13 passed (C and C++ class checker, 64 commands, refusals counted per field, NaN refused) |
| `pytest tests/native/test_streams.py tests/core/test_stream_rules.py` | 4 + 23 passed |
| `pytest tests/core/test_field_range_rules.py tests/core/test_xcvr_rules.py` | 17 + 19 passed (part of the core run above) |
| `pytest tests/native -q` | 298 passed, 1 skipped, 1 failed. The failure was `test_relay_chain[split]`, a queue-full count at load average 20. Re-run alone: 3 passed. The relay model has no ranges, and its generated code has no range code |
| `pytest tests/sca tests/sca_framework -q` | 898 passed, 6 failed, all in other packages' work in progress: sca_showcase Controller `tune_in_band` (prf test x2, model test), the showcase adapter walk, and exec_params in fw_demo x2. None involves the transceiver; `test_fw_event_connections` (XcvrEventChannel) passes |
| `pytest tests/agent -q` | 351 passed, 1 failed: the tool manifest count (34 vs 33), from another package's uncommitted `tools.manifest.json` |
| `pytest tests/studio -k transceiver` | 2 passed |
| Final re-run after the library record: `pytest tests/tooling/test_transceiver_loopback.py tests/native/test_field_ranges.py tests/native/test_streams.py tests/core/test_stream_rules.py tests/core/test_field_range_rules.py tests/core/test_xcvr_rules.py tests/packs/test_rf_frontends.py tests/agent/test_agent_checks_arch.py -q` | 131 passed |
| `wf library check examples/transceiver_loopback/model.json` | Transceiver: transceiver 1.2.0 CURRENT; 1 tracked, 0 drift |
| Follow-up: `pytest tests/studio/test_studio_stream.py tests/core/test_stream_rules.py tests/native/test_streams.py` | 42 passed (11 Studio tests including the browser test, 26 core stream rules, 5 native stream tests) |
| Follow-up: `pytest tests/core tests/compiler tests/native/test_streams.py tests/studio -q` | 576 passed, 9 failed. All 9 build or test generated code while another package's uncommitted STOP-BUG change to `test_component_gen.c.j2` and `test_harness.c.j2` was in progress. Re-run: 8 of them pass. `test_new_user_walkthrough` still fails in the generated `test_AppSource` stop check (`after == RUNNING \|\| FAILED`), which is that change's code, not stream or range code |
| Follow-up: transceiver, field range, rule and RF front-end tests re-run | 65 passed |
| Follow-up: `tsc --noEmit` (studio) | clean |

## What remains, and why

- **Needs hardware**:
  - a real RF front end, meaning driver, tuning, gain and AGC loop (T1, T5, T6);
  - an electrical strobe input (T10);
  - the PL transceiver with time gate and AXI-Stream `tuser` time stamps (FPGA package);
  - real `rf_frontends` values imported from boards (T15).
- **Run-time block size (TS-0008 RxPacketsLengthControl): documented, not implemented.**
  - The block capacity N of a stream cannot change at run time. It is the size of a C message,
    of every queue slot and of the shared-memory and AXI frames. All of them are sized at freeze,
    and nothing is allocated after freeze.
  - The length actually used per block can change at run time: `count` is 1..N, checked by the
    generated range check. A sender can take its packet length from a readwrite property.
    tests/native/test_streams.py already sends a different `count` in every block.
  - A transceiver-level `rx_packet_samples` property that splits received blocks is not added. The
    library Transceiver also has the FPGA implementation of another package: one RTL port per
    property, plus a differential testbench against the C reference. A new property would break
    that package's build and would need the RTL to implement it, so it has to be a joint change.

## Follow-up (coordinator request): stream-only models, Studio, run-time block size

1. **A model needs no hand-written message.**
   - `schemas/model.schema.json`: `messages` has `minItems` 0 (marked WINNF-XCVR2 hook). The key is
     still required.
   - A push interface naming an unknown message is still E-REF-02.
   - Fixture: `tests/native/fixtures/stream/stream_only.json`.
   - Tests:
     - `tests/core/test_stream_rules.py` (+3): compiles, the IR holds only `RxIqBlock`, E-REF-02,
       `messages` still required;
     - `tests/native/test_streams.py` (+1): generate, `wf build --strict`, the generated Radio and
       Sink tests pass, heap 0.
   - The SCA backend also generates for it.
2. **Studio offers `stream`.** All Studio edits are marked "XCVR2 hook". studio/dist was not
   rebuilt.
   - `studio/src/types.ts`: style `stream`, `SampleType`, and the three keys on `Interface`.
   - `studio/src/modelOps.ts`:
     - `interfaceLabel` and `interfaceDetail` name a stream ("ci16 ×64 @ 1.92 MHz", and the
       generated message);
     - `handlerIdsOfPort` handles a stream port like push;
     - new functions: `streamBlockId`, `streamLabel`, `streamDetail`, `checkBlockSamples`,
       `checkSampleRate`, `streamProblems` (schema keys and E-STREAM-01 as the compiler sees them),
       `onlyStreams`, `setInterfaceStyle`;
     - the style-change logic moved here from TypesPanel and now covers stream.
   - `studio/src/components/TypesPanel.tsx`:
     - the style picker offers stream;
     - stream editor: sample type picker, block size (1..32767) and rate (> 0) with inline refusal
       messages, the generated message name, and problem lines;
     - the last message can be removed when every interface is a stream;
     - the note text explains streams.
   - `studio/src/components/ConnectionEdge.tsx`: a stream link is labelled "→ stream".
   - `host/wf/service.py` (the transports panel): a stream reports its generated block message and
     wire size, and its sample keys. The Code tab shows the generated `RxIqBlock` files with no
     change needed.
   - Tests: `tests/studio/test_studio_stream.py`, 11 tests:
     - modelOps through node;
     - service validate, save and generate of a stream-only model, and transports;
     - a browser test (`tests/studio/browser_stream.cjs`): canvas label, Types tab fields, a
       refused and an accepted block size, CtlPush turned into a stream, the last message
       removed, saved. It runs on a build of the current studio/src made by `vite build
       --outDir <tmp>`. studio/dist is untouched; rebuild it at integration.
3. **Run-time block size**: documented above under "What remains".

## User-guide text (to merge into docs/user-guide.md)

> **Field ranges.** A numeric message field may declare `"range": {"min": .., "max": ..}`. The
> generated `<Msg>_range_violation()` returns the first field outside its range, or NULL. A NaN is
> never inside a range. On every provides port that carries the message, the generated code checks
> the range before your handler runs. An out-of-range message is counted
> (`<C>_out_of_range_messages()`) and goes to `on_<port>_out_of_range(self, msg, field)` instead of
> `on_<port>`. Use that hook to answer the request, for example with a BAD_PARAM acknowledgement.
>
> **Stream interfaces.** `{"style": "stream", "sample_type": "ci16", "block_samples": 256,
> "rate_hz": 1.92e6}` declares a one-way sample stream. WaveForge generates the message
> `<interface>Block`: channel, flags, burst_id, block_seq, first_sample, time_ns, count (1..N) and
> iq (2N values). The interface itself becomes a push interface of that message. On a transceiver
> port, `rate_hz` is checked against the board's RF front end (E-XCVR-01). A model whose
> interfaces are all streams may have an empty `messages` list. In Studio, pick the style
> `stream` in the Types tab, then set the sample type, block size and rate. The block size is fixed
> when the model is built; `count` says how much of each block is used.
>
> **Transceiver.**
> - Set `tx_channels` and `rx_channels` (1..4) on the instance. E-XCVR-01 checks them against the
>   board's `rf_frontends`.
> - A burst created with `when = 3` starts at the next strobe plus its delay. The strobe comes from
>   `mgmt.strobe`, or from `strobe_period_ns` in simulation.
> - `error_policy` chooses report, stop the burst or reset its channels, per error code.
> - `agc_enabled` turns on the simulated AGC. A gain lock overrides it.
> - Channel state changes arrive as `XcvrEvent` kind 9.
