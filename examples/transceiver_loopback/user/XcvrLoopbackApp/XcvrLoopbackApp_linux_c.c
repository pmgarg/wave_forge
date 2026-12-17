/* XcvrLoopbackApp, implementation linux_c (example user logic).
 *
 * Drives the library Transceiver (host loopback model) through every service it offers and
 * declares the verdict of the run:
 *   1. tune preset 1 (the reply must show the carrier quantised to 1 kHz) and lock the gain;
 *   2. an immediate burst ("probe") whose second block is sent too late on purpose: the
 *      transceiver must report a transmit underflow;
 *   3. read the transceiver time T0, then create a receive burst, `bursts` transmit bursts at
 *      absolute times T0 + first_offset_us + k * spacing_us, one transmit burst relative to
 *      the previous one (+1 ms) and one at an absolute time in the past, which must be
 *      refused as late with an XcvrError;
 *   4. send the blocks of every accepted burst; every block must come back on rx0 stamped
 *      exactly at planned start + sample index / rate + loopback delay, with its content;
 *   5. radio silence on (a transmit burst is then refused), off, stop the receive burst,
 *      reset (the channels must pass through the resetting state, seen as state change
 *      events), and read the start time of the last burst;
 *   6. a strobed transmit burst: created first, then started by an application strobe; it
 *      must start exactly at the strobe time plus its delay;
 *   7. receive packets (XCVR-LAST, TS-0008 RxPacketsLengthControl): once the strobed burst has
 *      ended, set the receive packet length to 100 samples, check that a length of 0 is refused
 *      (status -1 with the length in force, and error 8), then send a burst of two blocks: each
 *      must come back as packets of 100, 100 and 56 samples, each stamped at its own first
 *      sample, flag 8 on the last packet of each block. The run ends when that burst has ended
 *      (its stop event) and all its packets are back, so every channel is idle when it stops.
 * The delay from a receive stamp to its delivery depends on host scheduling: it is reported
 * (max_rx_lag_us) but not judged.
 */
#include <stdio.h>
#include <string.h>

#include "XcvrLoopbackApp.h"

#define BLOCK_SAMPLES 256u
#define BURST_SAMPLES 512u
#define PROBE_ID 400u
#define RELATIVE_ID 200u
#define LATE_ID 300u
#define RX_ID 500u
#define SILENCED_ID 600u
#define ABS_ID0 100u
#define STROBED_ID 700u
#define STROBE_DELAY_NS 2000000u
#define RELATIVE_DELAY_NS 1000000u
#define PHASE_TIMEOUT_NS 5000000000ull
#define PACKET_ID 800u
#define PACKET_LEN 100u             /* receive packets of the packet phase */
#define PACKET_LEAD_NS 20000000u    /* the packet burst starts 20 ms after its request */
#define FLAG_LAST_PACKET 0x08u

enum { KIND_ABS = 1, KIND_REL, KIND_LATE, KIND_PROBE, KIND_RX, KIND_SILENCED, KIND_STROBED, KIND_PACKETS };

enum {
    PH_TUNE, PH_WAIT_TUNE, PH_WAIT_PROBE, PH_WAIT_T0, PH_SCHEDULE, PH_RUN, PH_WAIT_SIL_ON, PH_WAIT_SILENCED,
    PH_WAIT_SIL_OFF, PH_WAIT_STOP, PH_WAIT_RESET, PH_WAIT_T1, PH_WAIT_STROBED_ACK, PH_WAIT_STROBED_START,
    PH_WAIT_STROBED_END, PH_WAIT_PKT_LEN, PH_WAIT_PKT_REFUSED, PH_WAIT_PKT_ACK, PH_WAIT_PKT_DATA, PH_DONE
};

static uint64_t now_ns(void)
{
    wf_time t;
    if (wf_time_now(WF_TB_TERMINAL, &t) == WF_OK && t.ns >= 0) {
        return (uint64_t)t.ns;
    }
    return wf_now_us() * 1000u;
}

/* The transceiver may run in another process or domain whose clock has another origin (the
 * RTOS simulator counts from its own start). Its time is estimated as this process's
 * terminal time plus the offset measured when T0 was read; the error is the reply delay,
 * which only matters for the informational lag and for the late block of the probe. */
static uint64_t xcvr_time_est(const XcvrLoopbackApp_state *s)
{
    return (uint64_t)((int64_t)now_ns() + s->xcvr_offset_ns);
}

static void fail(XcvrLoopbackApp *self, const char *why)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    s->unexpected++;
    if (s->why[0] == '\0') {
        snprintf(s->why, sizeof s->why, "%s", why);
    }
}

static void go(XcvrLoopbackApp *self, uint32_t phase)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    s->phase = phase;
    s->phase_since_ns = now_ns();
}

static app_burst *burst_of(XcvrLoopbackApp_state *s, uint32_t id)
{
    for (uint32_t i = 0; i < APP_MAX_BURSTS; i++) {
        if (s->bursts[i].used && s->bursts[i].id == id) {
            return &s->bursts[i];
        }
    }
    return NULL;
}

static app_burst *add_burst(XcvrLoopbackApp_state *s, uint32_t id, uint8_t kind, uint32_t length, bool expect_data)
{
    for (uint32_t i = 0; i < APP_MAX_BURSTS; i++) {
        app_burst *b = &s->bursts[i];
        if (!b->used) {
            memset(b, 0, sizeof *b);
            b->used = true;
            b->id = id;
            b->kind = kind;
            b->length = length;
            b->blocks_total = (length + BLOCK_SAMPLES - 1u) / BLOCK_SAMPLES;
            b->expect_data = expect_data;
            b->packet_len = BLOCK_SAMPLES;   /* one packet per block: the transceiver's default */
            return b;
        }
    }
    return NULL;
}

static int16_t pattern(uint32_t burst_id, uint64_t sample)
{
    return (int16_t)((burst_id * 7u + (uint32_t)sample) & 0x7FFFu);
}

static uint64_t samples_ns(uint64_t samples, uint32_t rate_hz)
{
    return rate_hz == 0u ? 0u : samples * 1000000000u / rate_hz;
}

static void send_create(XcvrLoopbackApp *self, uint32_t id, uint8_t direction, uint8_t when, uint64_t start_ns,
                        uint64_t delay_ns, uint32_t length)
{
    XcvrBurstReq req;
    memset(&req, 0, sizeof req);
    req.burst_id = id;
    req.direction = direction;
    req.channel_mask = 0x01u;
    req.when = when;
    req.start_ns = start_ns;
    req.delay_ns = delay_ns;
    req.length_samples = length;
    req.tuning_preset = 65535u;
    if (XcvrLoopbackApp_burst_create_send(self, &req) != WF_OK) {
        fail(self, "a burst request could not be sent");
    }
}

/* Send the blocks of a burst that are due (all of them; for the probe only the first). */
static void pump_burst(XcvrLoopbackApp *self, app_burst *b, uint32_t up_to)
{
    while (b->blocks_sent < up_to) {
        XcvrSampleBlock *blk = NULL;
        if (XcvrLoopbackApp_tx0_loan(self, &blk) != WF_OK) {
            return;   /* queue full: the step timer tries again */
        }
        const uint32_t index = b->blocks_sent;
        const uint64_t first = (uint64_t)index * BLOCK_SAMPLES;
        memset(blk, 0, sizeof *blk);
        blk->channel = 0u;
        blk->burst_id = b->id;
        blk->block_seq = index;
        blk->first_sample = first;
        blk->count = (uint16_t)BLOCK_SAMPLES;
        blk->flags = (uint8_t)((index == 0u ? 0x01u : 0u) | (index + 1u == b->blocks_total ? 0x02u : 0u));
        for (uint32_t i = 0; i < BLOCK_SAMPLES; i++) {
            blk->iq[2u * i] = pattern(b->id, first + i);
            blk->iq[2u * i + 1u] = (int16_t)-pattern(b->id, first + i);
        }
        b->blocks_sent++;
        if (XcvrLoopbackApp_tx0_commit(self, blk) != WF_OK) {
            fail(self, "a transmit block was refused by the queue");
            return;
        }
    }
}

static void pump(XcvrLoopbackApp *self)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    for (uint32_t i = 0; i < APP_MAX_BURSTS; i++) {
        app_burst *b = &s->bursts[i];
        if (b->used && b->acked && b->status == 0 &&
            (b->kind == KIND_ABS || b->kind == KIND_REL || b->kind == KIND_PACKETS)) {
            pump_burst(self, b, b->blocks_total);
        } else if (b->used && b->acked && b->status == 0 && b->kind == KIND_PROBE) {
            pump_burst(self, b, s->probe_second_sent ? 2u : 1u);
        }
    }
}

static void publish(XcvrLoopbackApp *self)
{
    const XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    XcvrLoopbackApp_set_accepted(self, s->accepted);
    XcvrLoopbackApp_set_refused_late(self, s->refused_late);
    XcvrLoopbackApp_set_rx_blocks(self, s->rx_blocks);
    XcvrLoopbackApp_set_rx_packets(self, s->rx_packets);
    XcvrLoopbackApp_set_packets_ok(self, s->packets_ok);
    XcvrLoopbackApp_set_stamp_errors(self, s->stamp_errors);
    XcvrLoopbackApp_set_underflows_seen(self, s->underflows);
    XcvrLoopbackApp_set_events_seen(self, s->events);
    XcvrLoopbackApp_set_state_events_seen(self, s->ev_state);
    XcvrLoopbackApp_set_strobed_ok(self, s->strobed_ok);
    XcvrLoopbackApp_set_max_rx_lag_us(self, (uint32_t)(s->max_lag_ns / 1000u > UINT32_MAX ? UINT32_MAX : s->max_lag_ns / 1000u));
}

static void finish(XcvrLoopbackApp *self)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    const uint32_t n = XcvrLoopbackApp_get_bursts(self);

    if (s->accepted != n) fail(self, "not every absolute burst was accepted");
    if (s->refused_late != 1u || !s->late_error_seen) fail(self, "the late request was not refused and reported");
    if (s->underflows == 0u) fail(self, "the late block was not reported as an underflow");
    if (!s->silenced_error_seen) fail(self, "a burst during radio silence was not refused and reported");
    if (s->stamp_errors != 0u) fail(self, "received blocks with a wrong stamp or content");
    if (s->ev_tx_started < n + 2u || s->ev_tx_stopped < n + 2u) fail(self, "missing transmit start or stop events");
    if (s->ev_rx_started != 1u || s->ev_rx_stopped != 1u) fail(self, "missing receive start or stop events");
    if (s->ev_silence_on != 1u || s->ev_silence_off != 1u || s->ev_reset != 1u || s->ev_tuned == 0u) {
        fail(self, "missing silence, reset or tuning events");
    }
    if (!s->gain_locked_seen) fail(self, "no gain report with the gain locked");
    if (!s->resetting_seen) fail(self, "the reset did not pass through the resetting state");
    if (!s->strobed_ok) fail(self, "the strobed burst did not start at the strobe time plus its delay");
    if (!s->packets_ok) fail(self, "the packet phase did not pass (receive packet length set at run time)");
    publish(self);
    XcvrLoopbackApp_set_done(self, true);
    wf_log("%s: %lu bursts accepted, %lu refused late, %lu underflow(s), %lu rx blocks in %lu packets, "
           "%lu stamp errors, %lu events, max rx lag %lu us (host timing, informational): %s",
           XcvrLoopbackApp_instance_id(self), (unsigned long)s->accepted, (unsigned long)s->refused_late,
           (unsigned long)s->underflows, (unsigned long)s->rx_blocks, (unsigned long)s->rx_packets,
           (unsigned long)s->stamp_errors,
           (unsigned long)s->events, (unsigned long)(s->max_lag_ns / 1000u),
           s->unexpected == 0u ? "all checks passed" : s->why);
    XcvrLoopbackApp_report_result(self, s->unexpected == 0u, s->unexpected == 0u ? NULL : s->why);
    s->finished = true;
    go(self, PH_DONE);
    XcvrLoopbackApp_request_stop(self);
}

/* ---- the packet phase (XCVR-LAST) ------------------------------------------------------ */
static void send_packet_length(XcvrLoopbackApp *self, uint32_t length)
{
    XcvrRxPacketLength req;
    memset(&req, 0, sizeof req);
    req.length = length;
    if (XcvrLoopbackApp_rx_packets_set_length_send(self, &req) != WF_OK) {
        fail(self, "a packet length request could not be sent");
    }
}

/* The packet phase is over when the packet burst has ended and both its blocks are back. */
static void packets_check_done(XcvrLoopbackApp *self)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    const app_burst *b = burst_of(s, PACKET_ID);
    if (s->phase != PH_WAIT_PKT_DATA || b == NULL || !s->pkt_stop_seen || b->blocks_rx < b->blocks_total) {
        return;
    }
    /* 2 blocks of 256 samples at 100 samples per packet: 3 packets each */
    s->packets_ok = s->pkt_len_set && s->pkt_refused_ack && s->pkt_refused_error && b->blocks_rx == 2u &&
                    b->packets_rx == 6u && s->stamp_errors == 0u;
    finish(self);
}

/* ---- lifecycle ------------------------------------------------------------------------- */
wf_status XcvrLoopbackApp_on_initialize(XcvrLoopbackApp *self)
{
    memset(XcvrLoopbackApp_state_of(self), 0, sizeof(XcvrLoopbackApp_state));
    return WF_OK;
}

wf_status XcvrLoopbackApp_on_start(XcvrLoopbackApp *self)
{
    go(self, PH_TUNE);
    return WF_OK;
}

wf_status XcvrLoopbackApp_on_stop(XcvrLoopbackApp *self)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (!s->finished) {
        publish(self);
        XcvrLoopbackApp_report_result(self, false, s->why[0] != '\0' ? s->why : "stopped before all checks ran");
    }
    return WF_OK;
}

wf_status XcvrLoopbackApp_on_release(XcvrLoopbackApp *self)
{
    (void)self;
    return WF_OK;
}

wf_status XcvrLoopbackApp_on_configure(XcvrLoopbackApp *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

/* ---- the step timer: drives the phases --------------------------------------------- */
void XcvrLoopbackApp_on_timer_step(XcvrLoopbackApp *self, uint64_t now_us)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    const uint64_t now = now_ns();
    (void)now_us;

    if (s->finished) {
        return;
    }
    if (s->phase == PH_TUNE) {
        XcvrTuneReq tune;
        XcvrGainLock lock;
        memset(&tune, 0, sizeof tune);
        tune.preset = 1u;
        tune.channel_mask = 0x01u;
        tune.apply = 0u;
        tune.carrier_hz = 2400000499ull;   /* quantised to 2400000000 */
        tune.gain_mdb = 30300;              /* quantised to 30500 */
        tune.sample_rate_hz = 1000000u;
        tune.bandwidth_hz = 800400u;        /* quantised to 800000 */
        memset(&lock, 0, sizeof lock);
        lock.channel_mask = 0x01u;
        lock.lock = true;
        if (XcvrLoopbackApp_tuning_tune_send(self, &tune) == WF_OK &&
            XcvrLoopbackApp_tuning_lock_gain_send(self, &lock) == WF_OK) {
            go(self, PH_WAIT_TUNE);
        }
        return;
    }
    if (s->phase == PH_SCHEDULE) {
        const uint32_t n = XcvrLoopbackApp_get_bursts(self);
        const uint64_t first = s->t0_ns + (uint64_t)XcvrLoopbackApp_get_first_offset_us(self) * 1000u;
        const uint64_t spacing = (uint64_t)XcvrLoopbackApp_get_spacing_us(self) * 1000u;
        add_burst(s, RX_ID, KIND_RX, 0u, false);
        send_create(self, RX_ID, 1u, 2u, first - 1000000u, 0u, 0u);
        for (uint32_t k = 0; k < n; k++) {
            app_burst *b = add_burst(s, ABS_ID0 + k, KIND_ABS, BURST_SAMPLES, true);
            b->planned_start_ns = first + k * spacing;   /* what the ack must confirm */
            send_create(self, ABS_ID0 + k, 0u, 2u, first + k * spacing, 0u, BURST_SAMPLES);
        }
        add_burst(s, RELATIVE_ID, KIND_REL, BURST_SAMPLES, true);
        send_create(self, RELATIVE_ID, 0u, 1u, 0u, RELATIVE_DELAY_NS, BURST_SAMPLES);
        add_burst(s, LATE_ID, KIND_LATE, BURST_SAMPLES, false);
        send_create(self, LATE_ID, 0u, 2u, s->t0_ns / 2u, 0u, BURST_SAMPLES);
        go(self, PH_RUN);
        return;
    }
    if (s->phase == PH_RUN) {
        app_burst *probe = burst_of(s, PROBE_ID);
        if (!s->probe_second_sent && probe != NULL && xcvr_time_est(s) > s->probe_end_ns + 5000000u) {
            s->probe_second_sent = true;   /* far behind its air time: must be an underflow */
        }
        pump(self);
        bool all_back = true;
        for (uint32_t i = 0; i < APP_MAX_BURSTS; i++) {
            const app_burst *b = &s->bursts[i];
            if (b->used && b->expect_data && (!b->acked || b->blocks_rx < b->blocks_total)) {
                all_back = false;
            }
        }
        if (all_back && s->late_error_seen && s->probe_second_sent && s->underflows > 0u) {
            XcvrSilence on;
            memset(&on, 0, sizeof on);
            on.on = true;
            if (XcvrLoopbackApp_mgmt_silence_send(self, &on) == WF_OK) {
                go(self, PH_WAIT_SIL_ON);
            }
        }
    }
    if (s->phase == PH_WAIT_PKT_DATA) {
        pump(self);   /* the blocks of the packet burst, if the queue was full at its ack */
    }
    if (s->phase != PH_DONE && now > s->phase_since_ns && now - s->phase_since_ns > PHASE_TIMEOUT_NS) {
        char why[96];
        snprintf(why, sizeof why, "phase %lu did not complete within 5 s", (unsigned long)s->phase);
        fail(self, why);
        finish(self);
    }
}

/* ---- replies ------------------------------------------------------------------------- */
void XcvrLoopbackApp_on_tuning_tune_reply(XcvrLoopbackApp *self, const XcvrTuneAck *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (s->phase != PH_WAIT_TUNE) {
        fail(self, "unexpected tune reply");
        return;
    }
    if (msg->status != 0 || msg->carrier_hz != 2400000000ull || msg->gain_mdb != 30500 ||
        msg->sample_rate_hz != 1000000u || msg->bandwidth_hz != 800000u || msg->effective_ns == 0u) {
        fail(self, "tune reply does not show the quantised values");
    }
    s->rate_hz = msg->sample_rate_hz;
    add_burst(s, PROBE_ID, KIND_PROBE, BURST_SAMPLES, false);
    send_create(self, PROBE_ID, 0u, 0u, 0u, 0u, BURST_SAMPLES);
    go(self, PH_WAIT_PROBE);
}

void XcvrLoopbackApp_on_burst_create_reply(XcvrLoopbackApp *self, const XcvrBurstAck *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    app_burst *b = burst_of(s, msg->burst_id);
    if (b == NULL || b->acked) {
        fail(self, "a create reply for an unknown burst");
        return;
    }
    b->acked = true;
    b->status = msg->status;
    s->acks++;
    switch (b->kind) {
    case KIND_PROBE: {
        XcvrTimeQuery q;
        if (msg->status != 0) {
            fail(self, "the immediate burst was refused");
        }
        b->planned_start_ns = msg->planned_start_ns;
        s->probe_end_ns = msg->planned_start_ns + samples_ns(BURST_SAMPLES, s->rate_hz);
        pump(self);
        memset(&q, 0, sizeof q);
        q.which = 0u;
        if (XcvrLoopbackApp_time_call_send(self, &q) != WF_OK) {
            fail(self, "time query not sent");
        }
        go(self, PH_WAIT_T0);
        break;
    }
    case KIND_ABS:
        if (msg->status != 0 || msg->planned_start_ns != b->planned_start_ns) {
            fail(self, "an absolute burst was refused or moved");
        } else {
            s->accepted++;
        }
        pump(self);
        break;
    case KIND_REL: {
        const app_burst *last = burst_of(s, ABS_ID0 + XcvrLoopbackApp_get_bursts(self) - 1u);
        const uint64_t want = last == NULL ? 0u
                                           : last->planned_start_ns + samples_ns(BURST_SAMPLES, s->rate_hz) +
                                                 RELATIVE_DELAY_NS;
        if (msg->status != 0 || msg->planned_start_ns != want) {
            fail(self, "the relative burst was refused or not planned after the previous one");
        }
        b->planned_start_ns = msg->planned_start_ns;
        pump(self);
        break;
    }
    case KIND_LATE:
        if (msg->status == -2) {
            s->refused_late++;
        } else {
            fail(self, "a request in the past was not refused as late");
        }
        break;
    case KIND_RX:
        if (msg->status != 0) {
            fail(self, "the receive burst was refused");
        }
        b->planned_start_ns = msg->planned_start_ns;
        break;
    case KIND_STROBED: {
        XcvrStrobe strobe;
        if (msg->status != 0 || msg->planned_start_ns != 0u) {
            fail(self, "the strobed burst was refused or given a start before its strobe");
        }
        memset(&strobe, 0, sizeof strobe);
        strobe.channel_mask = 0x01u;
        strobe.time_ns = 0u;   /* now */
        if (XcvrLoopbackApp_mgmt_strobe_send(self, &strobe) != WF_OK) {
            fail(self, "strobe not sent");
        }
        go(self, PH_WAIT_STROBED_START);
        break;
    }
    case KIND_PACKETS:
        if (msg->status != 0 || msg->planned_start_ns != b->planned_start_ns) {
            fail(self, "the packet burst was refused or moved");
        }
        pump(self);
        go(self, PH_WAIT_PKT_DATA);
        break;
    case KIND_SILENCED: {
        XcvrSilence off;
        if (msg->status != -4) {
            fail(self, "a transmit burst during radio silence was not refused");
        }
        memset(&off, 0, sizeof off);
        off.on = false;
        if (XcvrLoopbackApp_mgmt_silence_send(self, &off) != WF_OK) {
            fail(self, "silence off not sent");
        }
        go(self, PH_WAIT_SIL_OFF);
        break;
    }
    default:
        fail(self, "a create reply of an unknown kind");
        break;
    }
    publish(self);
}

void XcvrLoopbackApp_on_burst_stop_reply(XcvrLoopbackApp *self, const XcvrBurstAck *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    XcvrReset reset;
    if (s->phase != PH_WAIT_STOP || msg->burst_id != RX_ID || msg->status != 0) {
        fail(self, "unexpected stop reply");
    }
    memset(&reset, 0, sizeof reset);
    reset.reason = 1u;
    if (XcvrLoopbackApp_mgmt_reset_send(self, &reset) != WF_OK) {
        fail(self, "reset not sent");
    }
    go(self, PH_WAIT_RESET);
}

void XcvrLoopbackApp_on_time_call_reply(XcvrLoopbackApp *self, const XcvrTimeReply *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (s->phase == PH_WAIT_T0 && msg->which == 0u) {
        if (!msg->valid || msg->time_ns == 0u) {
            fail(self, "transceiver time not valid");
        }
        s->t0_ns = msg->time_ns;
        s->xcvr_offset_ns = (int64_t)msg->time_ns - (int64_t)now_ns();
        go(self, PH_SCHEDULE);
    } else if (s->phase == PH_WAIT_T1 && msg->which == 1u) {
        const app_burst *rel = burst_of(s, RELATIVE_ID);
        if (!msg->valid || rel == NULL || msg->time_ns != rel->planned_start_ns) {
            fail(self, "the last start time is not the start of the relative burst");
        }
        add_burst(s, STROBED_ID, KIND_STROBED, BURST_SAMPLES, false);
        send_create(self, STROBED_ID, 0u, 3u, 0u, STROBE_DELAY_NS, BURST_SAMPLES);
        go(self, PH_WAIT_STROBED_ACK);
    } else {
        fail(self, "unexpected time reply");
    }
}

void XcvrLoopbackApp_on_rx_packets_set_length_reply(XcvrLoopbackApp *self, const XcvrRxPacketAck *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (s->phase == PH_WAIT_PKT_LEN) {
        if (msg->status != 0 || msg->length != PACKET_LEN) {
            fail(self, "the receive packet length was not accepted");
        }
        s->pkt_len_set = msg->status == 0 && msg->length == PACKET_LEN;
        send_packet_length(self, 0u);   /* outside 1..256: must be refused */
        go(self, PH_WAIT_PKT_REFUSED);
    } else if (s->phase == PH_WAIT_PKT_REFUSED) {
        if (msg->status != -1 || msg->length != PACKET_LEN) {
            fail(self, "a receive packet length of 0 was not refused with the length in force");
        }
        s->pkt_refused_ack = msg->status == -1 && msg->length == PACKET_LEN;
        app_burst *b = add_burst(s, PACKET_ID, KIND_PACKETS, BURST_SAMPLES, true);
        if (b != NULL) {
            b->packet_len = PACKET_LEN;
            b->planned_start_ns = xcvr_time_est(s) + PACKET_LEAD_NS;
            send_create(self, PACKET_ID, 0u, 2u, b->planned_start_ns, 0u, BURST_SAMPLES);
        }
        go(self, PH_WAIT_PKT_ACK);
    } else {
        fail(self, "unexpected packet length reply");
    }
    publish(self);
}

/* ---- data and notifications ----------------------------------------------------------- */
void XcvrLoopbackApp_on_rx0(XcvrLoopbackApp *self, const XcvrSampleBlock *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    const uint64_t now = xcvr_time_est(s);
    app_burst *b = burst_of(s, msg->burst_id);

    s->rx_packets++;
    if ((msg->flags & FLAG_LAST_PACKET) != 0u) {
        s->rx_blocks++;
    }
    if (b == NULL || !b->acked) {
        fail(self, "a received block of an unknown burst");
        return;
    }
    /* A block comes back as packets of the burst's packet length, the last one shorter
     * (XCVR-LAST): each is stamped at its own first sample, flag 8 on the last of the block. */
    b->packets_rx++;
    if ((msg->flags & FLAG_LAST_PACKET) != 0u) {
        b->blocks_rx++;
    }
    const uint32_t offset = (uint32_t)(msg->first_sample % BLOCK_SAMPLES);   /* within its block */
    const uint32_t rest = BLOCK_SAMPLES - offset;
    const uint32_t count = rest < b->packet_len ? rest : b->packet_len;
    const uint64_t want = b->planned_start_ns + samples_ns(msg->first_sample, s->rate_hz) +
                          XcvrLoopbackApp_get_expect_delay_ns(self);
    bool ok = (msg->flags & 0x04u) != 0u && msg->time_ns == want && offset % b->packet_len == 0u &&
              msg->count == count && ((msg->flags & FLAG_LAST_PACKET) != 0u) == (offset + count == BLOCK_SAMPLES);
    ok = ok && msg->iq[0] == pattern(b->id, msg->first_sample) &&
         msg->iq[2u * count - 1u] == (int16_t)-pattern(b->id, msg->first_sample + count - 1u);
    ok = ok && (count == BLOCK_SAMPLES || (msg->iq[2u * count] == 0 && msg->iq[2u * BLOCK_SAMPLES - 1u] == 0));
    if (!ok) {
        s->stamp_errors++;
        fail(self, "a received block has a wrong stamp or content");
    }
    if (now > msg->time_ns && now - msg->time_ns > s->max_lag_ns) {
        s->max_lag_ns = now - msg->time_ns;
    }
    publish(self);
    if (b->kind == KIND_PACKETS) {
        packets_check_done(self);
    }
}

/* A block with a field outside the ranges declared in the model (channel, count): the generated
 * code calls this instead of on_rx0. The transceiver never sends one. */
void XcvrLoopbackApp_on_rx0_out_of_range(XcvrLoopbackApp *self, const XcvrSampleBlock *msg, const char *field)
{
    char why[96];
    (void)msg;
    snprintf(why, sizeof why, "a received block with field %s outside its declared range", field);
    fail(self, why);
    publish(self);
}

void XcvrLoopbackApp_on_errors(XcvrLoopbackApp *self, const XcvrError *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (msg->code == 1u && msg->burst_id == LATE_ID) {
        s->late_error_seen = true;
    } else if (msg->code == 2u && msg->burst_id == PROBE_ID) {
        s->underflows++;
    } else if (msg->code == 9u && msg->burst_id == SILENCED_ID) {
        s->silenced_error_seen = true;
    } else if (msg->code == 8u && msg->burst_id == 0u && msg->detail == 0u && !s->pkt_refused_error &&
               (s->phase == PH_WAIT_PKT_REFUSED || s->phase == PH_WAIT_PKT_ACK || s->phase == PH_WAIT_PKT_DATA)) {
        s->pkt_refused_error = true;   /* the refused packet length (XCVR-LAST) */
    } else {
        char why[96];
        snprintf(why, sizeof why, "unexpected transceiver error %u on burst %lu", (unsigned)msg->code,
                 (unsigned long)msg->burst_id);
        fail(self, why);
    }
    publish(self);
}

void XcvrLoopbackApp_on_events(XcvrLoopbackApp *self, const XcvrEvent *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    s->events++;
    switch (msg->kind) {
    case 1u:
        s->ev_tx_started++;
        if (msg->burst_id == STROBED_ID && s->phase == PH_WAIT_STROBED_START) {
            s->strobed_ok = s->strobe_seen && msg->time_ns == s->strobe_ns + STROBE_DELAY_NS;
            go(self, PH_WAIT_STROBED_END);
        }
        break;
    case 2u:
        s->ev_tx_stopped++;
        /* XCVR3: go on once the strobed burst has ended, not when it starts: stopping the run
         * while it is still on air left the transmit channel PROCESSING at the end (a flaky
         * "all idle at the end" check under load). The phase timeout bounds the wait. The
         * packet phase (XCVR-LAST) comes next and ends the same way, on its burst's stop event. */
        if (msg->burst_id == STROBED_ID && s->phase == PH_WAIT_STROBED_END) {
            send_packet_length(self, PACKET_LEN);   /* XCVR-LAST: the packet phase */
            go(self, PH_WAIT_PKT_LEN);
        } else if (msg->burst_id == PACKET_ID && s->phase == PH_WAIT_PKT_DATA) {
            s->pkt_stop_seen = true;
            packets_check_done(self);
        }
        break;
    case 3u: s->ev_rx_started++; break;
    case 4u: s->ev_rx_stopped++; break;
    case 8u: s->ev_tuned++; break;
    case 9u:
        s->ev_state++;
        if (s->phase == PH_WAIT_RESET && msg->state == 3u) {
            s->resetting_seen = true;
        }
        break;
    case 10u:
        if (s->phase == PH_WAIT_STROBED_START) {
            s->strobe_seen = true;
            s->strobe_ns = msg->time_ns;
        }
        break;
    case 5u:
        s->ev_silence_on++;
        if (s->phase == PH_WAIT_SIL_ON) {
            app_burst *b = add_burst(s, SILENCED_ID, KIND_SILENCED, BURST_SAMPLES, false);
            (void)b;
            send_create(self, SILENCED_ID, 0u, 2u, xcvr_time_est(s) + 50000000u, 0u, BURST_SAMPLES);
            go(self, PH_WAIT_SILENCED);
        }
        break;
    case 6u:
        s->ev_silence_off++;
        if (s->phase == PH_WAIT_SIL_OFF) {
            XcvrBurstStop stop;
            memset(&stop, 0, sizeof stop);
            stop.burst_id = RX_ID;
            stop.after_samples = 0u;
            if (XcvrLoopbackApp_burst_stop_send(self, &stop) != WF_OK) {
                fail(self, "stop not sent");
            }
            go(self, PH_WAIT_STOP);
        }
        break;
    case 7u:
        s->ev_reset++;
        if (s->phase == PH_WAIT_RESET) {
            XcvrTimeQuery q;
            memset(&q, 0, sizeof q);
            q.which = 1u;
            if (XcvrLoopbackApp_time_call_send(self, &q) != WF_OK) {
                fail(self, "time query not sent");
            }
            go(self, PH_WAIT_T1);
        }
        break;
    default:
        fail(self, "an event of an unknown kind");
        break;
    }
    publish(self);
}

void XcvrLoopbackApp_on_gain(XcvrLoopbackApp *self, const XcvrGainReport *msg)
{
    XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(self);
    if (msg->locked) {
        s->gain_locked_seen = true;
    }
}
