# 07 — WInnForum facilities: Transceiver (TS-0008) and Time Service (TS-3004) gap analysis

Written 16 December 2026 (19:25 to 20:10 UTC) on the working tree. Research and analysis only:
no WaveForge source was changed for this document.

**Sources.** The owner supplied the specifications. They sit in the git-ignored folder
`third_party/sca41-official/winnf/` and were read with `pdftotext -layout`:

- WINNF-TS-0008 V2.1.1 (22 January 2022), *Transceiver Facility PIM Specification*, with
  App01 (Native C++ PSM), App02 (SCA PSM), App03 (FPGA PSM) and App04 (Absolute Time Use Case).
- WINNF-TS-3004 V1.1.1 (18 January 2022), *Time Service Facility PIM Specification*, with
  App01 (Native C++ PSM), App02 (SCA PSM) and App03 (FPGA PSM).

Both are copyright of The Software Defined Radio Forum Inc. This document cites section numbers,
names of services and primitives, and a few short phrases. It reproduces no IDL, no VHDL and no
tables. All the interface, type and register names proposed here are WaveForge's own.

**Wording.** WaveForge is SCA 4.1-aligned. This document makes no claim that WaveForge, or any
part of it, satisfies either facility specification. "Covered" below means "WaveForge already
provides this capability in substance, under its own names". It does not mean the specification's
requirements are met.

**Effort scale.** S = up to 2 days of one engineer; M = up to 2 weeks; L = more than 2 weeks, or
work that needs hardware.

---

## 1. Summary for the owner

### What the two facilities are

- **Transceiver Facility (TS-0008).** A standard API between a radio application (the waveform)
  and the platform's radio front end. In the spec's words, a transceiver turns "baseband
  signal(s) into radio signal(s)" when it transmits, and the reverse when it receives (§1.2).
  The API is split into eight service groups (§1.3.2):
  - Management (reset, radio silence);
  - BurstControl (start a transmit or receive burst now, after the previous burst, at an
    absolute time or on a strobe; terminate it);
  - BasebandSignal (push transmit and receive sample packets);
  - Tuning (tuning presets, retuning);
  - Notifications (events and errors back to the application);
  - GainControl (AGC gain reports, gain lock);
  - TransceiverTime (read the transceiver's own monotonic time);
  - Strobing (a strobe raised by the application).

  A long list of **properties** (§4) describes what a given transceiver can do: channel counts,
  frequency, gain and level ranges, tuning durations, timing accuracies, minimum invocation lead
  times, worst-case execution times. These let anyone check, before integration, whether a
  waveform can be ported to a platform: the spec compares the "configuration expectations" of the
  application with the "configuration capabilities" of the transceiver (§4.1.3).

  The PSM appendices map the API to:
  - C++ classes (App01);
  - SCA ports and IDL (App02), with "localized", "distributed" and "hybrid" transceivers
    (App02 §1.3);
  - FPGA RTL signal bundles (App03). Each primitive becomes a set of signals such as
    CLK/RST/EN/RDY/DATA_IN/DATA_OUT under an `XCVR_<chan>_<PRIMITIVE>_` prefix, and the sample
    exchange becomes stream-oriented (App03 §2.1.3).

- **Time Service Facility (TS-3004).** A standard API that gives radio applications
  "knowledge of time" (§1.1.1). It defines three implemented times (§1.5.3):
  - **terminal time**: strictly monotonic, never reset, with no roll-over. It is shared with
    other platform capabilities such as the transceiver or timers;
  - **system time**: an estimate of TAI and UTC with an epoch of 1 January 2000. It is updated
    from standard time sources (GNSS, operator, application) and may jump;
  - **specific times**: application-owned times that the service keeps running.

  Every answer is a **time reference** (§1.6.4): the time value, a terminal-time **time stamp**
  and a **time uncertainty** (estimation plus stamping, in ns, with a reserved encoding,
  §3.4.2). The service also reports its oscillator's rate uncertainty in ppb (§1.5.3.1).
  Services are listed in §2.1 and §2.2. TerminalTime and SystemTime access are mandatory;
  standard-time provision, specific times and the two notifications are optional. The FPGA PSM
  gives the terminal time to FPGA modules as two 32-bit vectors (App03 §2.2.1).

  **TS-3004 does not define timers.** It defines times. Timers and the transceiver are named as
  users of terminal time (§1.5.3.1, "Usage").

### Why they matter for an SDR product

The two facilities are how waveform portability is usually argued in SCA-based SDR programmes.
The transceiver API decouples the modem from the RF chip. The time service lets a TDMA waveform
say "transmit this burst at 12:00:00.000 250 UTC" and lets the platform answer how well it can do
that. Without them every waveform talks to its RF driver and clock in a private way, and porting
means rewriting that layer. A product that claims "SCA-aligned, portable waveforms" will be asked
about both. App04 (absolute-time use case) is the typical TDMA scenario: bursts scheduled in UTC
and translated into transceiver time.

### How much WaveForge already has, under other names

| WInnForum concept | WaveForge today | Assessment |
|---|---|---|
| Transceiver instance | A `kind: device` component. Example: `library/components/loopback_phy.json` (Linux and RTOS C models plus an FPGA implementation); `RadioDevice` in `examples/sca_showcase/model.json`; the SCA backend writes a `_Device` adapter | The container exists; there is no transceiver semantics |
| Baseband sample exchange | Push ports carrying bounded messages. FPGA side: one message is one AXI4-Stream packet with the same wire encoding (`docs/design.md` §9) | Message-oriented; there is no sample type, rate or timestamp |
| Tuning, management | `request_reply` and `operations` interfaces, lowered to push (`host/wf/lower.py`); the showcase's `RadioControl` (TuneReq/TuneAck) is a toy tune call. Life cycle plus `CONTROL.SOFT_RESET` in the FPGA wrapper | The mechanism exists; no standard vocabulary |
| Capabilities | Properties with type, units, range, `readonly`, kinds `allocation`/`query`; PRF generation; FPGA status registers | Expressive enough; no standard property set and no expectations-versus-capabilities check |
| Deployment on GPP / RTOS / FPGA | One component, several implementations (`linux`, `rtos`, `fpga`); a deployment places each instance; transports between domains | Strong match to the PSM idea (façades per processing node) |
| Terminal time | `wf_now_us()`: monotonic microseconds (`runtime/include/wf/wf.h:63`) | Per domain only, µs resolution, not synchronised across APU, RPU and PL |
| Timers | `wf_timer_*`: periodic, absolute grid, skip/coalesce, `wf_timer_missed`, `wf_timer_call_missed` (`runtime/README.md` "Timers"; tests in `runtime/tests/test_context.c`) | Good periodic timers. No one-shot timer, no timer at an absolute time, no timer on another clock |
| Time stamps | Frame header `send_time_us` (wf.h:191) used for deadline checks | Sender's monotonic clock; no uncertainty |
| System time, specific times, uncertainty, GNSS/PTP | none | Missing |
| PL time counter, PS-PL time sync | none: the FPGA wrapper has only ID/VERSION/CONTROL/STATUS plus property registers, and "no interrupts" (`host/wf/generators/fpga/templates/README.md.j2:150`) | Missing |

**Counts (details in sections 2 and 3):**

| Facility | Covered | Partial | Missing |
|---|---|---|---|
| Transceiver (TS-0008), 15 items | 1 | 9 | 5 |
| Time Service (TS-3004), 13 items | 0 | 5 | 8 |

After implementation (section 8), the Transceiver stands at 3 Covered, 9 Covered on the host and
3 Needs hardware, and the Time Service at 4 Covered, 7 Covered on the host and
2 Needs hardware, with no row Missing in either.

**Top gaps:**

1. **No common time base across Linux, RTOS and FPGA.** `wf_now_us` is per domain.
   `runtime/README.md` (Limits) states that "ingress deadlines assume sender and receiver share a
   monotonic clock". This only holds on the host simulator.
2. **No FPGA time-stamp counter**, so there is nothing to stamp samples with and nothing to
   gate a burst on.
3. **No timed burst control.** Today the MAC's slot timing is a periodic software timer
   (`TdmaMac.slot`). There is no "start this burst at transceiver time T", and no late or
   underflow error.
4. **Message-oriented, not sample-oriented, data path.** There is no IQ sample type, sample
   rate, first-sample time or burst flags (this is already listed as next step 5 in
   `docs/design.md` §16).
5. **No system time (TAI/UTC), no time sources (GNSS/PPS/PTP), no uncertainty reporting.**
6. **No RF front-end data in board packs.** `packs/boards/zcu111.json` says "The RF data
   converters of the RFSoC are not modelled". There is no AD9361 or AD9371 description.
7. **FPGA control path.** Each control operation of an FPGA component becomes its own
   AXI4-Stream port (the sketch in §5 got 16 stream ports). AXI4-Lite carries only properties
   (warning `W-LINK-02`, contract request F-3), and there are no interrupts.

**Recommended order:** Time Service first (runtime `wf_time` API, timebases, one-shot and
absolute timers, then the PL counter), then the Transceiver on top of it (library interfaces, a
simulated transceiver, timed bursts in Verilator). Section 6 gives these as two implementation
work packages that can be done tonight; section 4 gives the longer-term phases.

---

## 2. Transceiver Facility (TS-0008 V2.1.1)

### 2.1 What the specification defines (orientation)

- **Concepts (§1.2).**
  - Tx and Rx channels. All Tx channels of an instance are controlled together, and so are all
    Rx channels (§1.2.1).
  - Simplex, full-duplex and half-duplex transceivers.
  - The baseband signal and its level in dBFS for 16-bit, 32-bit or floating-point IQ (§1.2.2).
  - Processing phases with activation and termination times (§1.2.3). Bursts with ramp-up and
    ramp-down (§1.2.4, §1.2.5). Inter-burst and inter-processing minimum durations (§1.2.6).
  - "Transceiver time": a monotonic time of the instance, used for absolute burst creation
    (§1.2.7).
- **Services (§2.1, §2.2).**
  - Provide services: Reset, RadioSilence, Direct/Relative/Absolute/StrobedCreation,
    Termination, SamplesTransmission, RxPacketsLengthControl, InitialTuning, Retuning,
    GainLocking, TimeAccess, ApplicationStrobe.
  - Use services, implemented by the application: SamplesReception, Events, Errors,
    GainChanges.
  - There is one SamplesTransmission or SamplesReception instance per channel. Every other
    service has one instance for all Tx channels and one for all Rx channels (§1.3.3).
- **State machines (§2.3).**
  - Channels: CONFIGURED containing OPERATING (IDLE, TUNING, PROCESSING) and RESETTING.
  - CreationControl, RadioSilence and Retuning.
- **Types (§3.4).** Notably a transceiver time value made of 32-bit seconds and 32-bit
  nanoseconds (§3.4.16), and tuning presets as 16-bit ids (§3.4.17).
- **Properties (§4).** Grouped as structure (channel counts, duplex, active services, time
  coupling to the Time Service terminal time, §4.2); behaviour (AGC/ALC kind, timeouts);
  notifications (per-error reaction fatal/reset/mitigation and whether it is notified); interface
  declaration (IQ type, metadata); initialisation; parameter validity ranges; rapidity (tuning
  durations); storage; levels; channelization (channel mask, frequency, sampling and gain
  accuracy); temporal accuracy (start time, current time); minimum invocation lead times;
  maximum invocation delays; WCET.
- **PSMs.** App01 C++ façades (TxFacade, RxFacade). App02 SCA ports with localized or
  distributed façades, local or distant connections, and hybrid SCA/non-SCA transceivers
  (App02 §1.3). App03 FPGA RTL bundles per primitive, with sample exchange made
  stream-oriented: "one-by-one transfers of baseband samples ... over the length of the block"
  (App03 §2.1.3). App04 is an informative absolute-time TDMA use case: one Tx and one Rx channel,
  absolute creation, termination, tuning and time access, with time coupling either autonomous or
  coupled (App04 §1.2).

### 2.2 WaveForge status, item by item

| # | Item (spec section) | Status | Evidence in WaveForge | Gap | Effort | How it maps onto WaveForge |
|---|---|---|---|---|---|---|
| T1 | Transceiver as a platform component (§1.2, App02 §1.3) | Partial | `kind: device` in `schemas/model.schema.json`; `library/components/loopback_phy.json`; `RadioDevice` in `examples/sca_showcase/model.json`; SCA `_Device` adapters (`host/wf/generators/sca/`) | No library `Transceiver` type; no RF behaviour; no channel concept | M | Library component `library/components/transceiver.json` (`kind: device`) with Linux/RTOS C models and an FPGA implementation; a `TransceiverSim` with a channel model for host runs |
| T2 | Tx/Rx channels, duplex (§1.2.1, §4.2 structure) | Partial | Properties can state counts (`tx_channels` with `kinds: [allocation, query]` in the showcase) | No per-channel port array: N channels means N hand-written ports; no half-duplex rule | S | Convention: ports `tx<n>`/`rx<n>`, properties `tx_channels`, `rx_channels`, `full_duplex`; later a `count` on ports |
| T3 | Baseband sample streaming: SamplesTransmission/Reception, RxPacketsLengthControl, IQ type, metadata (§2.4.3, §3.1.8–3.1.10, §4.5) | Partial | Push ports; message fields `array` of `i16` up to 65535 elements; AXI4-Stream one packet per message (`docs/design.md` §9); max payload 4096 B on `apu`–`pl` in `packs/boards/host_sim.json` | No sample type (complex 16/32/float), no sample rate, no first-sample time, no burst flags; packet length is fixed by the model, not set at run time | M | Message convention `XcvrSampleBlock` (channel, burst id, first-sample index, time in ns, flags, count, interleaved IQ); later an interface style `stream` with `sample_type` and `rate_hz` (design.md §16 item 5); AXI4-Stream `tuser` carrying the time stamp |
| T4 | Burst creation: direct, relative, absolute, strobed; termination (§2.4.2, §3.1.3–3.1.7, §2.3.2) | Missing | Only periodic software slot timers (`library/components/tdma_mac.json`, timer `slot`) | Nothing schedules a burst at transceiver time; no late-start or overlap detection | L | Operations interface `XcvrBurstControl` (`create`, `stop`); in the PL a time gate that releases a stream packet when the counter reaches T; on software models a one-shot timer at an absolute time |
| T5 | Tuning: presets, initial tuning, timed retuning (§2.4.4, §3.1.11–3.1.12, §2.3.4) | Partial | `request_reply`/`operations` styles (`host/wf/lower.py`); toy `RadioControl` TuneReq/TuneAck in the showcase | No preset table, no "apply at time T", no front-end driver, no tuning-duration property | M (L with a real RF driver) | Operations `XcvrTuning.tune` with preset id, carrier, gain, rate, bandwidth and apply time; replies give the quantised values applied |
| T6 | Gain control: GainLocking, GainChanges (§2.4.6) | Missing | none | No AGC model, lock or report | S (interface) / M (AGC model) | `XcvrTuning.lock_gain` plus push `XcvrGain` reports stamped in transceiver time |
| T7 | Management: Reset, RadioSilence (§2.4.1) | Partial | Life cycle initialize/start/stop/release (`runtime/src/wf_app.c`); FPGA `CONTROL.SOFT_RESET` (`host/wf/generators/fpga/templates/wrapper.sv.j2`) | Reset is component-level, not "abort bursts and return to idle"; no radio silence | S | Operations `XcvrManagement.reset` and `.silence`; in RTL a silence bit that forces Tx samples to zero and refuses Tx bursts |
| T8 | Notifications: Events, Errors (§2.4.5, §3.1.13–3.1.14, §4.4) | Partial | Push ports; read-only counter properties (`discarded`, `loop_count`); connection statistics (drops, deadline misses); FPGA STATUS register | No standard event/error vocabulary, no time stamps, no configurable reaction (fatal/reset/mitigate); no interrupts (gen/fpga README "no interrupts") | S / M | Push `XcvrEvents` and `XcvrErrors` with codes (late first sample, underflow, overflow, overlap, late tuning) and the time in ns; reaction as a property per error class |
| T9 | Transceiver time: TimeAccess current time and last start time; time coupling (§1.2.7, §2.4.7, §3.1.17, §4.2 TIME_COUPLING) | Missing | `wf_now_us` exists but is not the transceiver's time; the PL has no counter | No counter, no coupling to a platform time | M | `XcvrTime` request_reply backed by the PL time counter (Time Service package); property `time_coupling` (free running / coupled / equal to platform terminal time) |
| T10 | Strobing: ApplicationStrobe, strobed creation (§2.4.8, §3.1.6, §3.1.18) | Missing | none | No strobe input or capture | M | A strobe register bit and external strobe input on the PL counter that captures the time; strobed bursts reuse the time gate with "strobe time + delay" |
| T11 | Properties / capabilities and the expectations-versus-capabilities check (§4.1.3, §4.2–4.15) | Partial | Properties with `units`, `range`, `readonly`, kinds `allocation`/`query` (schema `property`); PRF and FPGA status registers generated; the compiler already checks deployments against pack capabilities (rules `E-LINK-01`, `E-LINK-03`) | No standard property set; no check that an application's needs (frequency range, rate, channels, lead time) fit the board's front end | M | A standard set of read-only properties on `Transceiver`; RF capabilities in the board pack; new compiler rules (proposed `E-XCVR-01`..) like the existing link rules |
| T12 | Exceptions and range checks (§3.2, §4.7 validity) | Partial | `wf_status` codes; `range` on properties checked at configure; FPGA configure refuses bad values (contract F-1) | No per-operation range check on control messages; no "call ignoring" policy | S | Generated range checks for tagged message fields; replies with status codes |
| T13 | Channel state machine (§2.3.1) | Partial | Component life cycle in `wf_app` (SCA-shaped) | No IDLE/TUNING/PROCESSING per channel group; no half-duplex exclusion | M | Implemented inside the `Transceiver` models and RTL, exposed as a read-only `state` property and as events |
| T14 | Deployment model on GPP/DSP/FPGA; façades; local or distant connections; hybrid (App02 §1.3, App01, App03) | **Covered** (in substance) for GPP/RTOS/FPGA | One model, several implementations, placement per deployment (`docs/design.md` §3–4); local vs remote transports chosen by binding; generated C API per component; FPGA shell with AXI4-Lite and AXI4-Stream | No DSP target kind; App03 signal naming and handshakes differ (a shim would be needed); FPGA control operations become one stream port each and there is no mailbox or interrupt (F-3, `W-LINK-02`) | M (FPGA control mailbox) | Keep the WaveForge model; add an AXI4-Lite command mailbox or a single control stream with an operation tag; optional generated App03-style shim later |
| T15 | Board-pack RF front-end data (no direct spec section; it carries the §4 property values for a board) | Missing | `packs/boards/zcu111.json` "RF data converters ... are not modelled"; `schemas/board-pack.schema.json` has no RF section | No AD9361/AD9371/RFDC description, channel counts, ranges or control path | S (schema) + M per board | New optional `rf_frontends[]` in the pack: chip, channels, frequency, rate and gain ranges, tuning duration, attached PL stream width, control path (for example Linux IIO driver), qualification; values null until imported, like memory bases today |

SCA PSM (App02) and C++ PSM (App01) are not rows of their own. WaveForge generates its own IDL
and adapters from model interfaces (`host/wf/generators/sca/`), and a C API rather than C++
façades. Matching the official `WInnF_Sca::Transceiver` IDL would need an adapter generated from a
mapping table, built against IDL files the user supplies at build time (the IDL text cannot be
committed). Effort M after T3–T9 exist; it is not part of tonight's packages.

**Evidence from a scratch experiment (not committed).** The main transceiver services were
expressed as a WaveForge model at
`/tmp/claude-0/s/343991668916/scratchpad/agentR/proto/transceiver_sketch.model.json`. It has 14
messages and 8 interfaces: `XcvrSamples` (push), `XcvrBurstControl` and `XcvrTuning` and
`XcvrManagement` (operations), `XcvrTime` (request_reply), and `XcvrEvents`/`XcvrErrors`/`XcvrGain`
(push). There is one `Transceiver` device with 9 ports and 14 capability properties, plus a client.

- **Linux deployment.** `python3 -m wf validate` gave 0 errors after one fix: `allocation` is
  refused on a bool (`E-PROP-05`). `wf plan`, `wf generate` and `wf build` succeeded, and the
  generated header has hooks such as `Transceiver_on_burst_create(...)` and senders such as
  `Transceiver_rx0_loan/commit`.
- **FPGA deployment.** Placing the device in `pl` of `host_sim` generated RTL with **16
  AXI4-Stream ports** on the wrapper, one per lowered operation and reply. Binding the control
  connections to `axi_lite` gives four `W-LINK-02` warnings ("no AXI4-Lite register mailbox").
  The 64-bit capability properties became LO/HI register pairs.

So the model can already express the facility's control and data surface. The missing parts are
time, timed behaviour and a sensible FPGA control path.

---

## 3. Time Service Facility (TS-3004 V1.1.1)

### 3.1 What the specification defines (orientation)

- **Times (§1.5).**
  - Physical time; the standard times TAI and UTC (with leap seconds).
  - Standard time sources (internal ids 1–128, application sources above 128, §1.5.2.4).
  - Terminal time: strictly monotonic and never reset. It is "typically implemented using a
    counter incremented by progress of a local oscillator" and may be rate-disciplined without
    jumps (§1.5.3.1).
  - System time: a joint TAI/UTC estimate from epoch 2000-01-01. It is updated when a better
    reference arrives and may move backwards (§1.5.3.2).
  - Specific times: set by applications and maintained at the physical rate (§1.5.3.3).
- **Time handling (§1.6).**
  - Time stamps, which are terminal-time values (§1.6.1).
  - Stamping uncertainty, estimation uncertainty at 95 % confidence, and time uncertainty as
    their sum (§1.6.1–1.6.3).
  - Time references as the triplet value / stamp / uncertainty (§1.6.4).
- **Deployment (§1.4).** Several time services, one per uncorrelated time domain (for example
  per blade without a common oscillator). Several applications may share one service. "Services
  distribution": the same service offered on façades on several processing nodes, with the time
  service "responsible for the distribution and synchronization of time across façades" (§1.4.3).
- **Services (§2.1, §2.2).**
  - TerminalTimeAccess: terminal time and rate uncertainty.
  - SystemTimeAccess: current TAI and UTC; last update in TAI and UTC.
  - StandardTimeProvision (optional): the application provides TAI or UTC.
  - SpecificTimeHandling (optional): set and get.
  - Use services ReferencesNotification and SettingsNotification (both optional).
- **Attributes (§3.3).** Capabilities terminalTimeRateMaxUncertainty (ppb), maxSpecificTimes,
  stampingUncertainty (ns), selectedOptionalServices and exception support. A variable
  terminalTimeRateUncertainty.
- **Types (§3.4).** A time value as signed 32-bit seconds plus nanoseconds. Time uncertainty
  in ns up to 2 s, with reserved codes for "beyond 2^n s", "unknown" and "undefined".
- **FPGA PSM (App03).** `TSF_` prefixed RTL bundles; the terminal time is delivered as two
  32-bit vectors (App03 §2.2.1).

### 3.2 WaveForge status, item by item

| # | Item (spec section) | Status | Evidence in WaveForge | Gap | Effort | How it maps onto WaveForge |
|---|---|---|---|---|---|---|
| S1 | Terminal time: monotonic, never reset, no roll-over, rate-disciplinable (§1.5.3.1) | Partial | `wf_now_us()` (wf.h:63, `runtime/src/wf_core.c:41`): POSIX `CLOCK_MONOTONIC` (`runtime/platform/posix/wf_osal_posix.c:90`); FreeRTOS tick count × tick period (`runtime/platform/freertos/wf_osal_freertos.c:104`), so resolution is one tick | Per process or domain, not one platform terminal time; µs, not ns; RTOS resolution is the tick; no discipline | M | `wf_time_now(WF_TB_TERMINAL)` in ns; host: `CLOCK_MONOTONIC`; target: the PL counter (or the SoC system counter) read by every domain |
| S2 | Rate uncertainty capability and variable, ppb (§1.5.3.1) | Missing | none | Not stated anywhere | S | Board-pack `timebases[].rate_uncertainty_ppb`; `wf_time_rate_uncertainty_ppb()` |
| S3 | System time TAI/UTC, current and last update (§1.5.3.2, §2.5.2, §3.1.3) | Missing | No time-of-day API; Linux user code could call `CLOCK_REALTIME`, the RTOS has nothing | No TAI/UTC estimate, no leap-second handling, no epoch | M | Timebases `WF_TB_TAI`, `WF_TB_UTC` as piecewise-linear maps from terminal time, updated by references |
| S4 | Standard time provision and sources (GNSS, PTP, operator) (§1.5.2.3–1.5.2.4, §3.1.4) | Missing | none | No source ids, no provide calls, no GNSS/PPS/PTP inputs | M (software) / L (real GNSS, PPS, PTP) | `wf_time_reference_provide(tb, &ref, source_id)`; a simulated GNSS source component for host tests |
| S5 | Notification of references (§3.1.5) | Missing | none | No notification | S (after S4) | Push interface `TimeReferences` from a `TimeService` component |
| S6 | Specific times (§1.5.3.3, §3.1.6–3.1.7) | Missing | none | No settable application times | S | Timebase ids from `WF_TB_SPECIFIC0`; set and get through the same API |
| S7 | Time stamps and references: value + stamp + uncertainty (§1.6.1, §1.6.4) | Partial | Frame header `send_time_us` (wf.h:191) stamped in the sender's clock; timer handlers receive `now_us` | No uncertainty; a stamp is meaningful only inside one domain | M | `wf_time` struct (ns, uncertainty, timebase id); frame header keeps µs for ABI 1, with an optional terminal-time stamp later |
| S8 | Accuracy reporting: stamping, estimation and time uncertainty, reserved encoding (§1.6.2–1.6.3, §3.4.2) | Missing | WaveForge reports deadline misses and timer overruns as "host timing, informational" (`docs/status.md`), not time quality | No uncertainty model | S / M | Uncertainty grows from the last reference by rate uncertainty × elapsed time; returned with every read |
| S9 | Timers using terminal time (named as users in §1.5.3.1, not specified by TS-3004) | Partial (periodic part strong) | `wf_timer_*`: absolute grid, no drift accumulation, skip/coalesce, `wf_timer_missed`, `wf_timer_call_missed` (`runtime/README.md` "Timers"; `runtime/tests/test_context.c` `test_timer_periodic`, `test_timer_skip`, `test_timer_coalesce`); model `timers[]` with `period_us` and `overrun` | No one-shot timer; no first deadline at an absolute time; timers only on the domain's monotonic clock | S | `wf_timer_start_at(timer, &wf_time)` and a `period_us = 0` one-shot; schema `timer.mode` and `timer.timebase` |
| S10 | Monotonic versus time-of-day distinction (§1.5.3.1 vs §1.5.3.2) | Partial | Only monotonic exists, and is documented as monotonic (wf.h:63) | The time-of-day half is missing (see S3); nothing prevents someone using `CLOCK_REALTIME` for deadlines | S | Separate timebase ids; conversion only through `wf_time_convert`; timers refuse a timebase that can jump unless asked |
| S11 | Multiple time services and time domains (§1.4.1) | Partial | Each process has its own clock; on the host all share `CLOCK_MONOTONIC` by accident; `runtime/README.md` Limits: ingress deadlines assume a shared clock | Domains are not declared; cross-domain deadlines are wrong on a board | M | Board pack declares timebases and which domains can read them; compiler warns when a deadline crosses domains without a shared timebase |
| S12 | Distribution and synchronisation across nodes; PS–PL time sync (§1.4.3) | Missing | none | No shared counter between A53, R5 and PL; no PPS capture; no offset/rate estimation | L (on hardware) / M (host simulation) | PL counter as the terminal time; software reads it by MMIO and estimates offset and rate with back-to-back reads; stamping uncertainty bounded by the read latency. On Zynq UltraScale+ the A53 generic timers are fed by a system timestamp counter; whether the R5 and PL can read the same count, and with what latency, must be confirmed in the TRM (UG1085) on the board |
| S13 | FPGA delivery of terminal time (App03 §2.2.1) | Missing | Wrapper registers are ID/VERSION/CONTROL/STATUS plus properties (`host/wf/generators/fpga/templates/regs.sv.j2`); no time input to cores | No counter, no time signal to cores, no `tuser` stamp | M | `hdl/wf_time_counter.sv` plus a `time_ns[63:0]` input to the generated core when the component asks for it |

SCA PSM (App02): a `kind: service` component exists in the model and the SCA backend writes IDL
and adapters from model interfaces. Mapping to the official IDL is the same adapter question as
for the transceiver. It is not counted and not part of tonight's packages.

---

## 4. Recommended design

### 4.1 Principles

- Everything uses WaveForge names. The facilities' concepts become model interfaces, library
  components, runtime API and board-pack data. An adapter to the official IDL can come later and
  stays outside the core.
- Time is a runtime service with timebase ids. The transceiver uses it; it does not own it.
- Board facts (oscillator accuracy, RF ranges, counter addresses) are pack data. Values that
  have not been imported from a hardware export stay `null`, as memory bases do today.
- ABI 1 of `wf.h` is only extended, never changed, as for earlier additions (wf.h:468).

### 4.2 Model and schema changes

- `timer` (in `schemas/model.schema.json`):
  - optional `mode`: `periodic` (default) or `oneshot`;
  - optional `timebase`: `monotonic` (default) or `terminal`.

  A `oneshot` timer is armed by user code with an absolute time.
- `message` fields: a naming convention first (fields `time_ns` of type `u64` are time stamps in
  the terminal timebase). A dedicated `time` field type can come later.
- New interface style `stream` (later): `sample_type` (`ci16`, `ci32`, `cf32`), `block_samples`
  and `rate_hz`. It is lowered to push with a standard header (channel, flags, first sample,
  `time_ns`).
- Board pack (`schemas/board-pack.schema.json`), both sections optional:
  - `timebases[]`: `id`, `kind` (`terminal`, `system`, `transceiver`), `resolution_ns`,
    `rate_uncertainty_ppb`, `readable_from` (domain ids), `source` (`host_monotonic`,
    `pl_counter`, `soc_system_counter`), `counter_hz`, `mmio_base` (null until imported),
    `sync` (`none`, `pps`, `ptp`, `gnss`);
  - `rf_frontends[]`: `id`, `chip`, `tx_channels`, `rx_channels`, `min_carrier_hz`,
    `max_carrier_hz`, `max_sample_rate_hz`, `min_gain_mdb`, `max_gain_mdb`,
    `tuning_duration_ns`, `stream_bits`, `control_path`, `qualification`.
- Compiler rules, following the pattern of the link rules:
  - `E-XCVR-01`: a property requested on a `Transceiver` instance is outside the bound front
    end's range;
  - `W-TIME-01`: a deadline or time-stamped connection crosses domains that share no timebase.

### 4.3 Library components and interfaces

- Interfaces (`library/components/*.json` carry their messages and interfaces, as `tdma_mac.json`
  does): `XcvrSamples`, `XcvrBurstControl` (`create`, `stop`), `XcvrTuning` (`tune`,
  `lock_gain`), `XcvrManagement` (`reset`, `silence`), `XcvrTime`, `XcvrEvents`, `XcvrErrors`,
  `XcvrGain`. The time interfaces are `TimeAccess` (request_reply: timebase id in, value, stamp
  and uncertainty out), `TimeReferences` (push) and `SpecificTimes` (operations `set`, `get`).
- Components:
  - `Transceiver` (device): Linux C model, RTOS C model and FPGA RTL model, with a loopback
    channel (configurable delay) so that the host tests can close the loop;
  - `TimeService` (service, Linux): system and specific times; it accepts references from a
    source;
  - `SimGnssSource` (application, Linux): emits a once-per-second reference with a configurable
    offset and jitter, for tests;
  - RTL library: `hdl/wf_time_counter.sv` and `hdl/wf_axis_time_gate.sv`.

### 4.4 Runtime API (additions to `wf.h`, ABI 1)

```c
typedef uint16_t wf_timebase;
#define WF_TB_MONOTONIC  0u   /* this domain's clock, the one wf_now_us() reads */
#define WF_TB_TERMINAL   1u   /* platform-wide monotonic time, ns */
#define WF_TB_TAI        2u
#define WF_TB_UTC        3u
#define WF_TB_SPECIFIC0 16u   /* application-specific times 16..31 */
#define WF_TB_XCVR0     32u   /* transceiver times 32..47 */

typedef struct { int64_t ns; uint32_t uncertainty_ns; wf_timebase tb; uint16_t flags; } wf_time;
typedef struct { wf_time value; int64_t stamp_terminal_ns; } wf_time_ref;
#define WF_TIME_UNCERTAINTY_UNKNOWN 0xFFFFFFFEu

wf_status wf_time_now(wf_timebase tb, wf_time *out);
wf_status wf_time_convert(const wf_time *in, wf_timebase to, wf_time *out);
wf_status wf_time_provide(wf_timebase tb, const wf_time_ref *ref, uint16_t source_id); /* TAI/UTC/specific */
wf_status wf_time_rate_uncertainty_ppb(wf_timebase tb, uint32_t *ppb);
wf_status wf_timer_start_at(wf_timer *timer, const wf_time *first_deadline); /* one-shot if period_us == 0 */
```

Model of each non-terminal timebase:

- an offset and a rate ratio (ppb) relative to terminal time, taken at the last reference;
- an uncertainty that grows by the rate uncertainty times the time elapsed since that
  reference.

The table is kept in a seqlock: static memory inside a process, or a shared-memory region
between domains. The structure matches the ring header with magic, version and epoch. No
allocation.

### 4.5 FPGA time-stamp counter

`hdl/wf_time_counter.sv`, at the PL clock (`fpga.clock_hz` in the pack):

- a 64-bit counter of ns, advanced by a programmable fixed-point increment per cycle (rate
  discipline without jumps);
- a `time_ns` output to the cores;
- capture registers for PPS and strobe edges;
- one alarm compare.

Proposed registers, as 32-bit words:

| Register | Purpose |
|---|---|
| `TIME_LO` | Reading it latches `TIME_HI` atomically |
| `TIME_HI` | High word of the latched time |
| `TIME_INCR` | ns per cycle, Q8.24 |
| `TIME_CTRL` | Enable, load request, PPS capture enable |
| `TIME_LOAD_LO`, `TIME_LOAD_HI` | Value to load. Used only at reset, because terminal time is never stepped later |
| `PPS_CAP_LO`, `PPS_CAP_HI` | Time captured at the PPS edge |
| `STROBE_CAP_LO`, `STROBE_CAP_HI` | Time captured at the strobe |
| `ALARM_LO`, `ALARM_HI` | Alarm compare value |

`hdl/wf_axis_time_gate.sv` holds an AXI4-Stream packet whose header carries a start time:

- it releases the packet when `time_ns >= start`, or at once if the start is 0;
- it flags `late` when the time has already passed by more than a threshold;
- it counts underflow when the packet's beats do not arrive back to back after release.

This is what absolute burst creation needs.

### 4.6 Test strategy without hardware

- **C unit tests** (`runtime/tests/test_time.c`):
  - conversion maths with golden vectors;
  - uncertainty growth;
  - monotonic terminal time across 10^6 reads;
  - a seqlock writer against readers under ThreadSanitizer;
  - one-shot and `start_at` timers on POSIX and on the FreeRTOS simulator (the same harness as
    `test_context`).
- **Simulated drift.** A test hook gives each simulated domain a clock with an offset and a ppm
  error, so that offset and rate estimation and the uncertainty bounds can be checked without a
  board.
- **Verilator** testbenches in `hdl/tb/`, as for `wf_sync_fifo`:
  - counter: increment, atomic LO/HI latch, PPS and strobe capture, alarm;
  - time gate: on time, late, back-pressure, zero start.
- **End to end** on `host_sim`. A client drives the `Transceiver` FPGA model in Verilator:
  - bursts scheduled at absolute times start within the declared accuracy (checked in cycles);
  - late requests produce an `XcvrError`;
  - Rx blocks come back stamped with transmit time plus the loopback delay.

---

## 5. Phases (longer term, after tonight)

| Phase | Content | Effort |
|---|---|---|
| P1 | Time Service core: `wf_time` API, terminal/TAI/UTC/specific timebases, one-shot and `start_at` timers, board-pack `timebases`, PL time counter RTL + tests | M (tonight's package 1 delivers the first slice) |
| P2 | Transceiver core: library interfaces and `Transceiver` component, C models, RTL model with time gate, `XcvrSampleBlock` time stamps, board-pack `rf_frontends`, host end-to-end test | M (tonight's package 2 delivers the first slice) |
| P3 | Compiler rules (`E-XCVR-01`, `W-TIME-01`), FPGA wrapper option that feeds `time_ns` and `tuser` stamps, AXI4-Lite command mailbox for control operations (closes F-3) | M |
| P4 | Interface style `stream` with sample type and rate; strobed bursts; AGC model; per-error reaction policy; channel state machine events | M |
| P5 | Hardware: zcu102 with an AD9361 front end (and zcu111 RFDC), PPS/GNSS, PTP on Linux, measured accuracy entered as pack data; an optional adapter to the official SCA PSM IDL supplied at build time | L (needs hardware) |

---

## 6. Implementation work packages (tonight)

Two packages, one agent each, about 2.5 hours each. The most valuable subset comes first in each.
Items marked *stretch* are dropped first if time runs out. All done-checks run on the host with
no hardware.

**Dependencies.**

- The Transceiver package uses the Time Service package's `wf_time_now(WF_TB_TERMINAL, ...)`,
  the `start_at` one-shot timer and `hdl/wf_time_counter.sv`.
- To let both start at once, package 1 commits the header additions (section 4.4, items TS-1 and
  TS-2) first, within its first 30 minutes. Until then package 2 builds its library JSON and C
  model against the declared signatures.
- Package 2 must not edit `wf.h` and package 1 must not edit `library/components/transceiver.json`.
  Both packages touch `schemas/board-pack.schema.json`: package 1 adds `timebases`, package 2
  adds `rf_frontends`. They must be added as separate optional properties, and package 2 should
  rebase on package 1's change.
- Other agents are editing the SCA generators and `docs/review/responses.md`; neither package
  touches them.

### Package 1 — Time Service

Scope, in order of value:

1. **Runtime API (must).**
   - Add `wf_time`, `wf_time_ref`, the timebase ids, `wf_time_now`, `wf_time_convert`,
     `wf_time_provide` and `wf_time_rate_uncertainty_ppb` to `runtime/include/wf/wf.h` (an
     ABI 1 addition section).
   - Implement them in a new `runtime/src/wf_time.c` (static seqlock table, no allocation) and
     add the file to `runtime/CMakeLists.txt`.
   - Terminal time on POSIX: `CLOCK_MONOTONIC` in ns via a new `wf_osal_now_ns()`
     (`runtime/platform/posix/wf_osal_posix.c`). On FreeRTOS: the tick-based value in ns, with
     `resolution_ns` stated (`runtime/platform/freertos/wf_osal_freertos.c`).
   - TAI/UTC/specific are offset + rate maps updated by `wf_time_provide`. Until the first
     reference the uncertainty is `WF_TIME_UNCERTAINTY_UNKNOWN`, and reads return
     `WF_UNAVAILABLE`.
2. **Timers at an absolute time (must).**
   - Add `wf_timer_start_at` in `runtime/src/wf_context.c`: the first deadline is a terminal-time
     value converted to the context's clock, and `period_us == 0` means one-shot.
   - Allow `period_us` 0 only through `start_at`. `wf_timer_init` keeps refusing 0 for the
     periodic path, unless a one-shot flag is added to the config with a defaulted field.
   - Update `runtime/README.md` "Timers".
3. **Tests (must).** Add `runtime/tests/test_time.c` and register it in
   `runtime/tests/CMakeLists.txt` under `WF_PORTABLE_TESTS`, so it also runs on the FreeRTOS
   simulator. It covers:
   - terminal time strictly increasing over 10^6 reads;
   - convert round trip TAI↔terminal↔UTC with a provided reference;
   - uncertainty = base + ppb × elapsed;
   - unknown before the first reference;
   - specific time set then read advances;
   - a one-shot fires once within the existing timer tolerance;
   - `start_at` in the past fires at once and reports a missed count of 0;
   - a seqlock writer thread against reader threads (TSan job if available).
4. **PL time counter (must).**
   - Add `hdl/wf_time_counter.sv`: 64-bit ns counter with Q8.24 increment, LO-read latches HI,
     PPS capture, alarm.
   - Add `hdl/tb/tb_wf_time_counter.cpp` and a target in `hdl/tb/Makefile` (same style as
     `tb_wf_sync_fifo`).
5. **Board-pack data (should).** Add an optional `timebases[]` to
   `schemas/board-pack.schema.json` (fields in section 4.2). Fill `packs/boards/host_sim.json`
   (`host_monotonic`, `resolution_ns` 1, `rate_uncertainty_ppb` null, readable from all three
   domains) and the three illustrative packs (`pl_counter`, `mmio_base` null). Make sure
   `wf pack validate` passes for all four packs.
6. **Model (should).** Add optional `timer.mode` (`periodic`/`oneshot`) and
   `timer.timebase` (`monotonic`/`terminal`) to `schemas/model.schema.json`. Make the native
   generator emit the one-shot config (`host/wf/generators/native/`); its user hook stays
   `on_timer_<id>`. The generated component API gets `<Comp>_<timer>_start_at(self, const wf_time*)`.
7. **Library (stretch).** `library/components/time_service.json` (`kind: service`, interfaces
   `TimeAccess`, `TimeReferences`, `SpecificTimes`) with a Linux C implementation in
   `library/user/TimeService/` that wraps the runtime API. `library/components/sim_gnss_source.json`
   emits one reference per second with a configurable offset.

Done-checks (host only):

- `cmake` build of `runtime/` and its test suite passes, including `test_time` on POSIX and,
  where the FreeRTOS checkout is present, on the simulator; `python3 -m pytest tests/runtime -q`
  passes.
- `make -C hdl/tb OBJ_DIR=<scratch>` runs `tb_wf_time_counter` with 0 failures, next to the
  existing testbenches.
- `python3 -m wf pack validate` passes for `host_sim`, `zcu102`, `zcu111` and
  `linux_fpga_generic`.
- `python3 -m pytest tests/core tests/packs tests/native -q` has no new failures. A model
  without the new timer keys generates byte-identical output, because the deterministic-output
  tests stay green.
- The reference waveform `host_linux` and `host_split` still pass `wf test OUT --strict`.

### Package 2 — Transceiver

Scope, in order of value:

1. **Library interfaces and component (must).** Add `library/components/transceiver.json`, in
   the same format as `loopback_phy.json`:
   - messages `XcvrSampleBlock` (channel, flags, burst id, block seq, first sample, `time_ns`,
     count, `iq` as `array` of `i16`, count 512), `XcvrBurstReq`/`XcvrBurstStop`/`XcvrBurstAck`,
     `XcvrTuneReq`/`XcvrTuneAck`, `XcvrGainLock`, `XcvrSilence`, `XcvrReset`,
     `XcvrTimeQuery`/`XcvrTimeReply`, `XcvrEvent`, `XcvrError`, `XcvrGainReport`;
   - interfaces `XcvrSamples`, `XcvrBurstControl`, `XcvrTuning`, `XcvrManagement`, `XcvrTime`,
     `XcvrEvents`, `XcvrErrors`, `XcvrGain`;
   - component `Transceiver` (`kind: device`) with ports `tx0`, `rx0`, `burst`, `tuning`, `mgmt`,
     `time`, and optional `events`, `errors`, `gain`;
   - read-only capability properties: `tx_channels`, `rx_channels`, `full_duplex`,
     `min/max_carrier_hz`, `max_sample_rate_hz`, `min/max_gain_mdb`, `tuning_duration_ns`,
     `min_lead_time_ns`, `time_coupling`, `time_uncertainty_ns`, plus counters.

   The scratch sketch in section 2.2 validated with this shape. Note that `allocation` needs an
   integer property, so `full_duplex` is `query` only.
2. **Linux C model (must).** Add `library/user/Transceiver/` with a Linux C implementation:
   - burst `create` with `when` = now, after previous + delay, or at absolute `start_ns`, using
     `wf_time_now(WF_TB_TERMINAL)` and a one-shot `start_at` timer from package 1;
   - Tx blocks are looped back to `rx0` with `time_ns` = planned start + sample index / rate +
     a fixed loopback delay;
   - late requests (`start_ns` < now + `min_lead_time_ns`) are answered with a negative status
     and an `XcvrError`;
   - `stop`, `reset`, `silence` (Tx dropped and counted), `tune` (quantise to 1 kHz and reply
     with the applied values), `time` (current time and last burst start);
   - `XcvrEvent` at start and stop.
3. **Template / example (must).** A starter model `library/templates/6_transceiver_loopback.json`
   (or `examples/xcvr_loopback/` if templates must stay at five; check
   `tests/studio`/`tests/tooling` for template counts before choosing):
   - a small application schedules N bursts at absolute times 2 ms apart, checks every Rx block
     stamp and counts errors;
   - deployment `host_linux`; with the RTOS model, also `host_split`.
4. **RTOS C model (should).** The same logic built for `rtos` (`STATIC_ONLY`), with the same
   tests on the FreeRTOS simulator.
5. **Board-pack data (should).** Add an optional `rf_frontends[]` to
   `schemas/board-pack.schema.json` (fields in section 4.2):
   - `host_sim` gets a simulated front end;
   - `zcu102` gets an illustrative AD9361 entry with values null or marked illustrative;
   - `zcu111` gets an illustrative RFDC entry.

   No value may be presented as measured.
6. **FPGA model (stretch).**
   - Add an `fpga_sv` implementation to the `Transceiver` with a user core under
     `library/user/Transceiver/` that instantiates `hdl/wf_time_counter.sv` and a new
     `hdl/wf_axis_time_gate.sv`;
   - the time gate releases a Tx block when the counter reaches `time_ns` and loops it to Rx;
   - add a Verilator testbench `hdl/tb/tb_wf_axis_time_gate.cpp` for on-time, late and
     back-pressure cases;
   - a deployment with the transceiver in `pl` binds every connection to `axi_stream`, using the
     `event` class for control as in the sketch. This avoids the `axi_lite` mailbox gap
     (`W-LINK-02`), which stays open.

Done-checks (host only):

- `python3 -m wf validate` reports 0 errors for the template or example model, and
  `wf generate` plus `wf build` succeed for `host_linux` (and `host_split` if item 4 is done).
- `wf test OUT --strict` on the example ends PASS. The run report shows:
  - all scheduled bursts accepted;
  - Rx stamps within the stated tolerance of planned start + loopback delay (the tolerance is
    the host timer tolerance and is reported as informational host timing);
  - deliberately late requests rejected with `XcvrError`;
  - heap violations 0, dropped 0.
- The component's generated unit-test program (`test_Transceiver.c` in the user folder) covers
  `tune` quantisation, `silence`, `reset` and a late burst, with 0 failed checks.
- `python3 -m pytest tests/core tests/packs tests/studio tests/tooling -q` has no new failures
  (library and template listings included).
- Stretch: `make -C hdl/tb` runs `tb_wf_axis_time_gate` with 0 failures, and the `pl` deployment
  generates and lints in Verilator.

---

## 7. Notes on method

- Read in full or in part: TS-0008 §1–§4 (properties listed by name only), App02 §1.3 and §3.1,
  App03 §2.1 and §2.2.17, App04 §1.2; TS-3004 §1.1–§2.3, §3.3–§3.4, App02 TOC, App03 §2.1–§2.2.1.
  Not read in detail: TS-0008 primitive parameter tables (§3.1), App01 header files, the WCET and
  MID tables, and TS-3004 primitive real-time capability tables. The assessments above do not
  depend on them, but a detailed interface design in phase P4 should.
- No WaveForge code was changed. The sketch model and its generated and built output are in the
  scratch directory only and were not committed.

---

## 8. Status after implementation (16 December 2026)

The rows below were changed by six work packages: WINNF-TIME and WINNF-TIME2 (Time Service),
WINNF-XCVR and WINNF-XCVR2 (Transceiver), FPGA-XCVR (command mailbox, PL time in the generated
cores, FPGA Transceiver) and XCVR-LAST (rows T3 and T8, 17 December 2026). Their status files
are in `docs/review/wp/`. The tables in sections 2.2 and 3.2 are left as they were: they are the
record of the analysis. "Before" repeats their status.
Paths are relative to the repository root. WaveForge is TS-0008-aligned and TS-3004-aligned in the
areas below; no third party has assessed it against either specification.

**Status values used in "Now".**

- **Covered**: done, and the result does not depend on where it runs (compiler rules, schema,
  runtime API semantics).
- **Covered on the host**: done and tested in host simulation (Linux processes, the FreeRTOS
  simulator, Verilator). Behaviour on a board is not shown.
- **Partial**: part of the row is still missing, even on the host.
- **Missing**: nothing done yet.
- **Needs hardware**: everything that can be done on the host is done; the main remaining part can
  only be done or shown on a board.

Every evidence path below was checked with `ls`, and every named function, rule id and register
name was found with `grep` in the working tree on 16 December 2026 at about 23:00 UTC.

### 8.1 Transceiver (TS-0008), rows T1–T15

| Row | Before | Now | What was done | Evidence |
|---|---|---|---|---|
| T1 Transceiver as a platform component | Partial | Needs hardware | Library device `Transceiver` with `linux_c`, `rtos_c` and `fpga_sv` implementations and a digital loopback. No RF front end is driven. | `library/components/transceiver.json`; `library/user/Transceiver/` (`Transceiver_logic.h`, `Transceiver_core.sv`); `tests/tooling/test_transceiver_loopback.py`; `tests/fpga/test_transceiver_fpga.py` |
| T2 Tx/Rx channels, duplex | Partial | Covered on the host | `tx_channels`/`rx_channels` configurable 1..4, with per-channel bursts, tuning, gain and state. Overlap and half-duplex checks per channel. | `library/user/Transceiver/Transceiver_logic.h`; `library/user/Transceiver/test_Transceiver.c`; `tests/core/test_xcvr_rules.py` (`test_two_by_two_fits_the_host_model`) |
| T3 Baseband sample streaming | Partial | Covered on the host | `XcvrSampleBlock` carries first-sample index, `time_ns` and burst flags. New interface style `stream` (sample type, block size, rate), rule `E-STREAM-01`. Run-time receive packet length (XCVR-LAST, §3.1.10): `rx_packets.set_length` 1..256, readonly `rx_packet_length`; each released block comes back on rx0 as packets of that length, each with its own first sample and stamp. Out-of-range values are refused (error 8, length unchanged), in the C models and the RTL core. Differences: the length applies from the next released block (TS-0008: from the next Rx burst), and one length serves every receive channel. | `library/components/transceiver.json` (`XcvrRxPacketControl`); `library/user/Transceiver/Transceiver_logic.h` (`xcvr_deliver`), `Transceiver_core.sv`, `test_Transceiver.c`; `tests/fpga/xcvr/tb_xcvr_diff.cpp`; `tests/tooling/test_transceiver_loopback.py` (`test_receive_packets_in_the_run`); `host/wf/streams.py`; `tests/native/test_streams.py` |
| T4 Burst creation and termination | Missing | Covered on the host | Now, relative, absolute and strobed creation, stop, late and overlap detection, in the C models and in the RTL core (held against the PL `time_ns`). A differential testbench compares RTL and C. | `library/user/Transceiver/Transceiver_logic.h`, `Transceiver_core.sv`; `tests/fpga/xcvr/tb_xcvr_diff.cpp`; `tests/fpga/test_transceiver_fpga.py` (`test_rtl_core_matches_the_c_reference_logic`); `hdl/wf_axis_time_gate.sv` with `hdl/tb/tb_wf_axis_time_gate.cpp` |
| T5 Tuning | Partial | Needs hardware | Presets, tune now / at a time / store, 1 kHz and 500 mdB quantisation, late tuning refused and reported, in the host and RTL models. No front-end driver; tuning durations are not measured. | `library/user/Transceiver/Transceiver_logic.h`; `library/user/Transceiver/test_Transceiver.c`; `tests/tooling/test_transceiver_loopback.py` |
| T6 Gain control | Missing | Covered on the host | Gain lock and `XcvrGainReport` stamped in transceiver time. Simulated AGC per receive channel (`agc_enabled`, attack and decay steps). | `library/components/transceiver.json`; `library/user/Transceiver/Transceiver_logic.h`; `tests/fpga/test_transceiver_fpga.py` |
| T7 Reset, radio silence | Partial | Covered on the host | `mgmt.reset` aborts bursts through a RESETTING state; `mgmt.silence` refuses and counts transmit. | `library/user/Transceiver/Transceiver_logic.h`; `library/user/Transceiver/test_Transceiver.c`; `tests/tooling/test_transceiver_loopback.py` (`test_strobe_states_and_policy_in_the_run`) |
| T8 Events, errors | Partial | Covered on the host | Event and error codes stamped in transceiver time, and a per-error reaction (`error_policy`: report, stop burst, reset channels). The FPGA mailbox has an `irq` output, not routed to an interrupt controller. In the example (standard `sca`, lightweight) `c_events` names `XcvrEventChannel`: the SAD and DCD carry the channel connection, which the facade makes in create() and breaks in releaseObject() (XCVR-LAST). The event messages themselves still travel on the generated `c_events` transport. | `library/components/transceiver.json` (`XcvrEvent`, `XcvrError`); `library/user/Transceiver/Transceiver_logic.h`; `tests/tooling/test_transceiver_loopback.py` (`test_bursts_stamps_and_errors_in_the_run`); `examples/transceiver_loopback/model.json`; `tests/sca_framework/test_fw_event_connections.py` (`test_the_example_routes_c_events_through_its_channel`, `test_wf_run_sca_of_the_example_delivers_the_transceiver_events`) |
| T9 Transceiver time, time coupling | Missing | Covered on the host | Time query (now, last start, last strobe) on terminal time, `WF_TB_XCVR0`, property `time_coupling`. On the PL the query is answered from the PL counter coupled to terminal time. | `library/user/Transceiver/Transceiver_logic.h` (`wf_time_now`, `WF_TB_XCVR0`); `host/wf/generators/fpga/templates/pl_sim_main.cpp.j2`; `tests/fpga/test_fpga_mailbox.py` (`test_pl_time_couples_to_the_terminal_time_or_falls_back`) |
| T10 Strobing | Missing | Covered on the host | Strobed bursts, `mgmt.strobe` (`XcvrStrobe`), a simulated periodic strobe line, strobe timeout (error 10). An electrical strobe input needs a board. | `library/user/Transceiver/Transceiver_logic.h` (`XCVR_EV_STROBE`, `strobe_period_ns`, `strobe_timeout_ns`); `tests/tooling/test_transceiver_loopback.py` (`test_strobe_states_and_policy_in_the_run`) |
| T11 Properties and expectations-versus-capabilities check | Partial | Covered | Standard read-only capability set on `Transceiver`. Compiler rule `E-XCVR-01` (note `I-XCVR-01`) checks an instance against the pack's `rf_frontends[]`. | `host/wf/rules_xcvr.py`; `host/wf/rules_deploy.py`; `host/wf/agent/checks.py`; `tests/core/test_xcvr_rules.py` |
| T12 Exceptions and range checks | Partial | Covered | Message fields may declare `range` (rule `E-MSG-01`). Generated `<Msg>_range_violation()` and an `on_<port>_out_of_range` hook; the Transceiver answers BAD_PARAM. | `host/wf/rules_fields.py`; `tests/core/test_field_range_rules.py`; `tests/native/test_field_ranges.py`; `tests/native/fixtures/field_ranges/` |
| T13 Channel state machine | Partial | Covered on the host | IDLE, TUNING, PROCESSING and RESETTING per channel and direction, event kind 9 (`XCVR_EV_STATE`), property `channel_states`. | `library/user/Transceiver/Transceiver_logic.h`; `library/components/transceiver.json`; `tests/tooling/test_transceiver_loopback.py` |
| T14 Deployment on GPP/RTOS/FPGA, façades, connections | Covered | Covered | AXI4-Lite command mailbox for `axi_lite` operations up to 256 bytes (closes F-3); larger messages keep the stream fallback with `W-LINK-02`. No DSP target kind; App03 signal naming not generated. | `hdl/wf_cmd_mailbox.sv`; `hdl/tb/tb_wf_cmd_mailbox.cpp`; `host/wf/generators/fpga/model.py`; `tests/fpga/test_fpga_mailbox.py`; deployment `host_fpga` in `examples/transceiver_loopback/model.json` |
| T15 Board-pack RF front-end data | Missing | Needs hardware | Optional `rf_frontends[]` in the pack schema with rules `P-042`/`P-043`. Entries: `host_sim` (host model), `zcu102` AD9361 and `zcu111` RFDC (illustrative, nominal, unknowns null). Real values need imports from a board. | `schemas/board-pack.schema.json`; `host/wf/packsdk.py`; `packs/boards/host_sim.json`, `zcu102.json`, `zcu111.json`; `tests/packs/test_rf_frontends.py` |

### 8.2 Time Service (TS-3004), rows S1–S13

| Row | Before | Now | What was done | Evidence |
|---|---|---|---|---|
| S1 Terminal time | Partial | Covered on the host | `wf_time_now(WF_TB_TERMINAL)` in ns, never stepped; with `"time": {"shared": true}` one time table for all processes of a host deployment. A terminal time shared by A53, R5 and PL needs a board. | `runtime/src/wf_time.c`; `runtime/include/wf/wf_time_ext.h`; `runtime/transports/wf_time_shm.c`; `runtime/tests/test_time.c`, `test_time_shared.c`; `tests/native/test_time_shared.py` |
| S2 Rate uncertainty (ppb) | Missing | Covered on the host | `wf_time_rate_uncertainty_ppb` and `wf_time_set_rate_uncertainty_ppb`; pack `timebases[].rate_uncertainty_ppb`, passed to the generated `wf_main`. Every pack says null: a value must be measured. | `runtime/include/wf/wf.h`; `schemas/board-pack.schema.json`; `tests/native/test_time_timers.py` (`test_pack_rate_uncertainty_reaches_wf_main`) |
| S3 System time TAI/UTC | Missing | Covered on the host | Joint TAI/UTC estimate from epoch 2000-01-01, leap-second offset (`wf_time_tai_utc_offset`), last reference. SCA-side queries in `wf_sca/TimeService.hpp` (generated). | `runtime/src/wf_time.c`; `host/wf/generators/sca/framework/templates/TimeService.hpp.tmpl`; `tests/sca_framework/test_fw_time.py`; `tests/sca_framework/time_service_check.cpp` |
| S4 Standard time provision and sources | Missing | Needs hardware | `wf_time_provide` with source ids; `TimeService` and the host-only `SimGnssSource`. Real GNSS, PPS and PTP sources need a board. | `runtime/src/wf_time.c`; `library/components/time_service.json`, `sim_gnss_source.json`; `library/user/TimeService/`, `library/user/SimGnssSource/`; `tests/native/test_time_timers.py` (`test_time_service_library_components_end_to_end`) |
| S5 Notification of references | Missing | Covered | `wf_time_subscribe` / `wf_time_unsubscribe`; `TimeService` port `notify` (interface `TimeReferences`). | `runtime/include/wf/wf.h`; `runtime/tests/test_time.c`; `library/components/time_service.json`; `library/user/TimeService/TimeService_linux_c.c` |
| S6 Specific times | Missing | Covered | Timebases `WF_TB_SPECIFIC0 + n`, set through `wf_time_provide` and read through `wf_time_now`. | `runtime/include/wf/wf.h`; `runtime/tests/test_time.c`; `tests/sca_framework/test_fw_time.py` |
| S7 Time stamps and references | Partial | Covered on the host | `wf_time` and `wf_time_ref`; ns send stamps in the frame (`WF_FRAME_F_STAMP_NS`, compatible with µs readers), `wf_time_msg_stamp`, `time` field and property type (`E-PROP-07`). PL packets carry ns stamps on TUSER. | `runtime/include/wf/wf_time_ext.h`; `runtime/tests/test_time_stamps.c`; `host/wf/time_types.py`; `hdl/wf_axis_stamp.sv`; `tests/native/test_time_type.py`; `tests/fpga/test_fpga_mailbox.py` (`test_pl_time_and_stamps`) |
| S8 Accuracy reporting | Missing | Covered on the host | Uncertainty = reference + stamping (clock resolution) + rate uncertainty × elapsed, with the reserved codes (`WF_TIME_UNCERTAINTY_BEYOND`, `_UNKNOWN`, `_UNDEFINED`). Board values must be measured. | `runtime/src/wf_time.c`; `runtime/include/wf/wf.h`; `runtime/tests/test_time.c`; `tests/sca_framework/test_fw_time.py` (`test_sca_demo_reads_tai_and_utc_with_their_uncertainty`) |
| S9 Timers on terminal time | Partial | Covered | One-shot timers and `wf_timer_start_at`; model `timer.mode` and `timer.timebase`; generated `<Comp>_<timer>_start_at`. Periodic timers unchanged. | `runtime/src/wf_context.c`; `schemas/model.schema.json`; `tests/native/test_time_timers.py` (`test_oneshot_fires_at_absolute_times_end_to_end`); `tests/native/fixtures/time_alarm/` |
| S10 Monotonic versus time of day | Partial | Covered | Separate timebase ids; conversion only through `wf_time_convert`; a timer converts once, when armed. | `runtime/include/wf/wf.h`; `runtime/src/wf_time.c`; `runtime/tests/test_time.c` |
| S11 Several time domains | Partial | Covered on the host | Pack `timebases[].readable_from` (rules `P-040`/`P-041`); warning `W-TIME-01` for a deadline across domains with no shared timebase; host shared time table across Linux and FreeRTOS-simulator processes, refused for targets by `E-TIME-02`. | `host/wf/resolve.py`; `host/wf/packsdk.py`; `tests/core/test_time_rules.py`; `tests/native/test_time_shared.py` (`test_linux_reference_is_read_in_the_rtos_process`, `test_a_target_deployment_is_refused`) |
| S12 Distribution and synchronisation; PS–PL sync | Missing | Needs hardware | Offset, rate and uncertainty estimation from paired reads (`wf_time_sync_estimate`, `wf_time_sync_apply`) and a per-domain drift simulation (`wf_time_sim_*`). Real PS–PL and APU–RPU reads, and PPS capture on a board, are not done. | `runtime/src/wf_time_sync.c`; `runtime/include/wf/wf_time_ext.h`; `runtime/tests/test_time_shared.c` |
| S13 FPGA delivery of terminal time | Missing | Covered on the host | `hdl/wf_time_counter.sv` behind AXI4-Lite in the generated top, `time_ns[63:0]` to cores that declare `fpga_time`, atomic LO/HI reads of time and captures, software header `wf_pl_time_regs.h`. Verilator only: no synthesis. | `hdl/wf_time_counter.sv`, `hdl/wf_axil_time_counter.sv`; `host/wf/generators/fpga/templates/pl_top.sv.j2`, `wf_pl_time_regs.h.tmpl`; `hdl/tb/tb_wf_time_counter.cpp`, `tb_wf_axil_time_counter.cpp`; `tests/fpga/test_fpga_time_counter.py` |

**Notes on the evidence.**

- `wf_sca/TimeService.hpp` is generated into `gen/sca/framework/include/` and is not in the tree.
  The evidence is its template and planner
  (`host/wf/generators/sca/framework/time_service.py`) and the tests that generate and compile it.
- The RTL Transceiver core holds sample blocks against `time_ns` with its own logic. It does not
  instantiate `hdl/wf_axis_time_gate.sv`, which is tested on its own.
- The event channel `XcvrEventChannel` named in WINNF-XCVR2 is in
  `examples/transceiver_loopback/model.json` since XCVR-LAST (standard `sca`, lightweight). The
  channel connection is made by the facade; the event messages use the `c_events` transport.
- T3 was kept Partial until XCVR-LAST added the run-time receive packet length (`rx_packets`).

### 8.3 Test run

Command, run once on the working tree:

```
python3 -m pytest tests/native/test_time_shared.py tests/native/test_time_type.py \
  tests/sca_framework/test_fw_time.py tests/tooling/test_transceiver_loopback.py \
  tests/core/test_xcvr_rules.py tests/fpga/test_fpga_mailbox.py \
  tests/fpga/test_transceiver_fpga.py tests/fpga/test_fpga_time_counter.py -q -p no:cacheprovider
```

Result: **190 passed, 0 failed** in 147.8 s. Started 2026-12-16 23:00:57 UTC, ended 23:03:25 UTC.
The Verilator testbenches and `wf test --strict` runs inside these files ran as part of it. The
runtime C suite (`runtime/tests`) and `make -C hdl/tb` were not run separately for this section;
their results are in the status files.

### 8.4 What needs hardware

Nothing below is simulated as if it were real.

- **RF front end** (T1, T5, T6, T10, T15): an AD9361 driver through Linux IIO or the RFDC driver;
  measured tuning durations, lead times and gains; a real AGC loop; an electrical strobe input;
  `rf_frontends` values imported from a board instead of nominal ones.
- **Time sources and sync** (S4, S12): PPS capture, GNSS, PTP and NTP sources; PS–PL and APU–RPU
  time synchronisation from real counter reads.
- **Terminal time on a board** (S1, S11): the PL counter as the one terminal time read by A53, R5
  and PL over MMIO; the read latency of the PL counter, which bounds the stamping uncertainty; a
  time table shared between processors (today host shared memory only, `E-TIME-02`); a measured
  rate uncertainty.
- **FPGA implementation** (T4, T9, T14, S13): synthesis, timing closure and resource use of the
  Transceiver core, the mailbox and the time counter; clock domain crossing for the counter; a DMA
  engine for the stream ports and routing of the mailbox `irq` to an interrupt controller.

### 8.5 Totals

| Facility | When | Covered | Covered on the host | Partial | Missing | Needs hardware |
|---|---|---|---|---|---|---|
| Transceiver (TS-0008), 15 rows | before (section 2.2) | 1 | – | 9 | 5 | – |
| Transceiver (TS-0008), 15 rows | now | 3 | 9 | 0 | 0 | 3 |
| Time Service (TS-3004), 13 rows | before (section 3.2) | 0 | – | 5 | 8 | – |
| Time Service (TS-3004), 13 rows | now | 4 | 7 | 0 | 0 | 2 |

Section 2.2 and 3.2 did not use "Covered on the host" or "Needs hardware"; their "Covered" meant
"covered in substance" and is counted as Covered.
