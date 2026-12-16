/* Transceiver logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Host model of a transceiver in digital loopback. Nothing here drives RF hardware.
 *
 *  - Transceiver time is the platform terminal time in ns (time_coupling 2). It is read with
 *    wf_time_now(WF_TB_TERMINAL) when the runtime has the Time Service API, else derived
 *    from wf_now_us(), which reads the same monotonic clock.
 *  - Bursts are created now (after min_lead_time_ns), relative to the end of the previous
 *    burst of the same direction, or at an absolute transceiver time. A start earlier than
 *    now + min_lead_time_ns is refused as late (status -2) and reported on `errors`.
 *    Strobed creation is refused as not supported. Bursts of one direction may not overlap;
 *    with full_duplex false, no two bursts may overlap (half duplex).
 *  - A transmit block of burst B with first sample k goes on air at
 *        air = B.start + k * 1e9 / rate
 *    It is held until air + loopback_delay_ns and then returned on rx0 with time_ns set to
 *    that time and flag 4 (time valid). A block that arrives after its air time is a
 *    transmit underflow: discarded, counted and reported.
 *  - Time moves forward in xcvr_service: burst start and end events, timed tuning, release
 *    of held blocks. It runs from the one-shot `due` timer, armed with
 *    Transceiver_due_start_at (wf_timer_start_at, terminal timebase) for the next deadline,
 *    and from the periodic `gate` timer as a backstop. A host run returns blocks after their
 *    stamp by the timer latency plus scheduling jitter; the stamps themselves are exact.
 *  - Tuning quantises the carrier to 1 kHz and the gain to 500 mdB within the gain range.
 *  - The receive side is always open in this model: receive bursts are accepted, checked
 *    for overlap and produce start and stop events, but do not gate the loopback data.
 */
#ifndef TRANSCEIVER_LOGIC_H
#define TRANSCEIVER_LOGIC_H

#include <string.h>

#include "Transceiver.h"

#define XCVR_FLAG_BURST_START 0x01u
#define XCVR_FLAG_BURST_END 0x02u
#define XCVR_FLAG_TIME_VALID 0x04u

#define XCVR_WHEN_NOW 0u
#define XCVR_WHEN_RELATIVE 1u
#define XCVR_WHEN_ABSOLUTE 2u
#define XCVR_WHEN_STROBED 3u

#define XCVR_ST_OK 0
#define XCVR_ST_BAD_PARAM (-1)
#define XCVR_ST_LATE (-2)
#define XCVR_ST_OVERLAP (-3)
#define XCVR_ST_SILENCED (-4)
#define XCVR_ST_UNKNOWN (-5)
#define XCVR_ST_UNSUPPORTED (-6)
#define XCVR_ST_NO_ROOM (-7)

#define XCVR_EV_TX_STARTED 1u
#define XCVR_EV_TX_STOPPED 2u
#define XCVR_EV_RX_STARTED 3u
#define XCVR_EV_RX_STOPPED 4u
#define XCVR_EV_SILENCE_ON 5u
#define XCVR_EV_SILENCE_OFF 6u
#define XCVR_EV_RESET 7u
#define XCVR_EV_TUNED 8u

#define XCVR_ERR_LATE_START 1u
#define XCVR_ERR_UNDERFLOW 2u
#define XCVR_ERR_OVERFLOW 3u
#define XCVR_ERR_OVERLAP 4u
#define XCVR_ERR_LATE_TUNING 5u
#define XCVR_ERR_UNKNOWN_BURST 6u
#define XCVR_ERR_UNSUPPORTED 7u
#define XCVR_ERR_BAD_PARAM 8u
#define XCVR_ERR_SILENCED 9u

#define XCVR_STATE_IDLE 0u        /* tx_state / rx_state: channel group state */
#define XCVR_STATE_TUNING 1u      /* the front end settles after a tuning */
#define XCVR_STATE_PROCESSING 2u  /* a burst of this direction is on */

#define XCVR_NO_PRESET 65535u
#define XCVR_BLOCK_MAX_SAMPLES 256u
#define XCVR_DEFAULT_RATE_HZ 1000000u
#define XCVR_OPEN_END UINT64_MAX

/* ---- time --------------------------------------------------------------------------- */
static inline uint64_t xcvr_clock_ns(void)
{
    wf_time t;
    if (wf_time_now(WF_TB_TERMINAL, &t) == WF_OK && t.ns >= 0) {
        return (uint64_t)t.ns;
    }
    return wf_now_us() * 1000u;   /* not expected: terminal time is always readable */
}

/* time_coupling 2: transceiver time equals terminal time. Publish that as the identity map
 * of timebase WF_TB_XCVR0 so code in this process can read it with wf_time_now. */
static inline void xcvr_publish_timebase(void)
{
    wf_time_ref ref;
    wf_time now;
    memset(&ref, 0, sizeof ref);
    if (wf_time_now(WF_TB_TERMINAL, &now) != WF_OK) {
        return;
    }
    ref.value = now;
    ref.value.tb = WF_TB_XCVR0;
    ref.stamp_terminal_ns = now.ns;
    (void)wf_time_provide(WF_TB_XCVR0, &ref, 0u);
}

static inline uint64_t xcvr_now(Transceiver *self)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    return s->clock_override_ns != 0u ? s->clock_override_ns : xcvr_clock_ns();
}

static inline uint64_t xcvr_samples_ns(uint64_t samples, uint32_t rate_hz)
{
    /* samples < 2^32 and rate >= 1: at most 4.3e18, no overflow. */
    return rate_hz == 0u ? 0u : samples * 1000000000u / rate_hz;
}

static inline uint32_t xcvr_sat32(uint64_t v)
{
    return v > UINT32_MAX ? UINT32_MAX : (uint32_t)v;
}

/* ---- notifications ------------------------------------------------------------------ */
/* State of the channel group of one direction (processing wins over tuning). */
static inline uint8_t xcvr_channel_state(const Transceiver_state *s, uint8_t direction, uint64_t now)
{
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        const xcvr_burst *b = &s->bursts[i];
        if (b->used && b->started && !b->done && b->direction == direction) {
            return XCVR_STATE_PROCESSING;
        }
    }
    return now < s->settled_ns ? XCVR_STATE_TUNING : XCVR_STATE_IDLE;
}

static inline void xcvr_publish_counters(Transceiver *self)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    Transceiver_set_tx_state(self, xcvr_channel_state(s, 0u, now));
    Transceiver_set_rx_state(self, xcvr_channel_state(s, 1u, now));
    Transceiver_set_bursts_started(self, s->bursts_started);
    Transceiver_set_bursts_done(self, s->bursts_done);
    Transceiver_set_late_requests(self, s->late_requests);
    Transceiver_set_tx_blocks(self, s->tx_blocks);
    Transceiver_set_rx_blocks(self, s->rx_blocks);
    Transceiver_set_tx_underflows(self, s->tx_underflows);
    Transceiver_set_rx_overflows(self, s->rx_overflows);
    Transceiver_set_tx_discarded(self, s->tx_discarded);
}

static inline void xcvr_event(Transceiver *self, uint8_t kind, uint8_t mask, uint32_t burst_id, uint64_t time_ns)
{
    XcvrEvent ev;
    memset(&ev, 0, sizeof ev);
    ev.kind = kind;
    ev.channel_mask = mask;
    ev.burst_id = burst_id;
    ev.time_ns = time_ns;
    if (Transceiver_events_send(self, &ev) == WF_OK) {
        Transceiver_state_of(self)->events_sent++;
    }
}

static inline void xcvr_error(Transceiver *self, uint16_t code, uint8_t mask, uint32_t burst_id, uint64_t time_ns,
                              uint64_t detail)
{
    XcvrError er;
    memset(&er, 0, sizeof er);
    er.code = code;
    er.channel_mask = mask;
    er.burst_id = burst_id;
    er.time_ns = time_ns;
    er.detail = xcvr_sat32(detail);
    if (Transceiver_errors_send(self, &er) == WF_OK) {
        Transceiver_state_of(self)->errors_sent++;
    }
}

static inline void xcvr_gain_report(Transceiver *self, uint64_t from_ns)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    XcvrGainReport g;
    memset(&g, 0, sizeof g);
    g.channel = 0u;
    g.gain_mdb = s->gain_mdb;
    g.from_ns = from_ns;
    g.locked = s->gain_locked;
    (void)Transceiver_gain_send(self, &g);
}

/* ---- bursts ------------------------------------------------------------------------- */
static inline xcvr_burst *xcvr_find_burst(Transceiver_state *s, uint32_t id, bool live_only)
{
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (b->used && b->id == id && !(live_only && b->done)) {
            return b;
        }
    }
    return NULL;
}

/* A free slot, else the ended burst that ended first. NULL when every slot is live. */
static inline xcvr_burst *xcvr_new_slot(Transceiver_state *s)
{
    xcvr_burst *oldest = NULL;
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (!b->used) {
            return b;
        }
        if (b->done && (oldest == NULL || b->end_ns < oldest->end_ns)) {
            oldest = b;
        }
    }
    return oldest;
}

/* The live burst whose interval meets [start, end), or NULL: of the same direction, or of
 * either direction when the transceiver is half duplex (full_duplex false). */
static inline const xcvr_burst *xcvr_overlapping(const Transceiver_state *s, uint8_t direction, bool full_duplex,
                                                 uint64_t start, uint64_t end)
{
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        const xcvr_burst *b = &s->bursts[i];
        if (b->used && !b->done && (b->direction == direction || !full_duplex) && start < b->end_ns &&
            b->start_ns < end) {
            return b;
        }
    }
    return NULL;
}

static inline void xcvr_drop_held(Transceiver *self, uint32_t burst_id, uint64_t from_sample)
{
    Transceiver_state *s = Transceiver_state_of(self);
    for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
        xcvr_hold *h = &s->hold[i];
        if (h->used && h->burst_id == burst_id && h->block.first_sample >= from_sample) {
            h->used = false;
            s->tx_discarded++;
        } else if (h->used && h->burst_id == burst_id && h->block.first_sample + h->block.count > from_sample) {
            h->block.count = (uint16_t)(from_sample - h->block.first_sample);   /* trimmed at the new end */
            h->block.flags |= XCVR_FLAG_BURST_END;
        }
    }
}

/* End a burst now: the stop event if it had started, then it counts as done. */
static inline void xcvr_end_burst(Transceiver *self, xcvr_burst *b, uint64_t at_ns, bool aborted)
{
    Transceiver_state *s = Transceiver_state_of(self);
    if (b->started) {
        xcvr_event(self, b->direction == 0u ? XCVR_EV_TX_STOPPED : XCVR_EV_RX_STOPPED, b->channel_mask, b->id, at_ns);
    }
    b->done = true;
    b->aborted = aborted;
    b->end_ns = at_ns;
    if (aborted) {
        xcvr_drop_held(self, b->id, 0u);
    }
    s->bursts_done++;
    if (s->has_last[b->direction] && s->last_end_ns[b->direction] > at_ns) {
        s->last_end_ns[b->direction] = at_ns;
    }
}

static inline void xcvr_abort_all(Transceiver *self, int direction /* -1: both */, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (b->used && !b->done && (direction < 0 || b->direction == (uint8_t)direction)) {
            xcvr_end_burst(self, b, now, true);
        }
    }
}

/* ---- tuning ------------------------------------------------------------------------- */
static inline void xcvr_apply_preset(Transceiver *self, uint16_t preset, uint64_t effective_ns)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const xcvr_preset *p = &s->presets[preset];
    s->carrier_hz = p->carrier_hz;
    s->sample_rate_hz = p->sample_rate_hz;
    s->bandwidth_hz = p->bandwidth_hz;
    s->gain_mdb = p->gain_mdb;
    if (effective_ns > s->settled_ns) {
        s->settled_ns = effective_ns;   /* TUNING until then */
    }
    xcvr_event(self, XCVR_EV_TUNED, 0x01u, 0u, effective_ns);
    xcvr_gain_report(self, effective_ns);
}

static inline int32_t xcvr_quantise_gain(Transceiver *self, int32_t gain_mdb)
{
    const int32_t lo = Transceiver_get_min_gain_mdb(self);
    const int32_t hi = Transceiver_get_max_gain_mdb(self);
    int32_t g = gain_mdb < lo ? lo : (gain_mdb > hi ? hi : gain_mdb);
    int32_t q = (g >= 0 ? g + 250 : g - 250) / 500 * 500;
    if (q > hi) {
        q -= 500;
    }
    if (q < lo) {
        q += 500;
    }
    return q;
}

/* ---- lifecycle ---------------------------------------------------------------------- */
static inline wf_status xcvr_initialize(Transceiver *self)
{
    Transceiver_state *s = Transceiver_state_of(self);
    memset(s, 0, sizeof *s);
    s->sample_rate_hz = XCVR_DEFAULT_RATE_HZ;
    xcvr_publish_counters(self);
    return WF_OK;
}

static inline wf_status xcvr_start(Transceiver *self)
{
    (void)self;
    xcvr_publish_timebase();
    return WF_OK;
}

static inline wf_status xcvr_stop(Transceiver *self)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    wf_log("%s: bursts started %lu done %lu, late requests %lu, tx blocks %lu, rx blocks %lu, "
           "underflows %lu, overflows %lu, discarded %lu, errors %lu, events %lu",
           Transceiver_instance_id(self), (unsigned long)s->bursts_started, (unsigned long)s->bursts_done,
           (unsigned long)s->late_requests, (unsigned long)s->tx_blocks, (unsigned long)s->rx_blocks,
           (unsigned long)s->tx_underflows, (unsigned long)s->rx_overflows, (unsigned long)s->tx_discarded,
           (unsigned long)s->errors_sent, (unsigned long)s->events_sent);
    return WF_OK;
}

static inline wf_status xcvr_configure(Transceiver *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;   /* ranges are checked by the generated code */
    return WF_OK;
}

/* ---- the gate: time moves forward --------------------------------------------------- */
static inline void xcvr_service(Transceiver *self, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    s->serviced_ns = now;

    for (uint32_t i = 0; i < XCVR_MAX_PENDING_TUNES; i++) {
        xcvr_pending_tune *t = &s->pending[i];
        if (t->used && now >= t->apply_at_ns) {
            t->used = false;
            xcvr_apply_preset(self, t->preset, t->apply_at_ns + Transceiver_get_tuning_duration_ns(self));
        }
    }

    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (!b->used || b->done) {
            continue;
        }
        if (!b->started && now >= b->start_ns) {
            b->started = true;
            s->bursts_started++;
            s->has_last_start = true;
            s->last_start_ns = b->start_ns;
            if (b->preset != XCVR_NO_PRESET && s->presets[b->preset].valid) {
                xcvr_apply_preset(self, b->preset, b->start_ns);
            }
            xcvr_event(self, b->direction == 0u ? XCVR_EV_TX_STARTED : XCVR_EV_RX_STARTED, b->channel_mask, b->id,
                       b->start_ns);
        }
        if (b->started && b->end_ns != XCVR_OPEN_END && now >= b->end_ns) {
            xcvr_end_burst(self, b, b->end_ns, false);
        }
    }

    /* Release due blocks, earliest first. */
    for (;;) {
        xcvr_hold *next = NULL;
        for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
            xcvr_hold *h = &s->hold[i];
            if (h->used && h->release_ns <= now && (next == NULL || h->release_ns < next->release_ns)) {
                next = h;
            }
        }
        if (next == NULL) {
            break;
        }
        XcvrSampleBlock *out = NULL;
        wf_status st = Transceiver_rx0_loan(self, &out);
        s->tx_blocks++;
        if (st == WF_OK) {
            memcpy(out, &next->block, sizeof *out);
            out->time_ns = next->release_ns;
            out->flags = (uint8_t)(out->flags | XCVR_FLAG_TIME_VALID);
            if (Transceiver_rx0_commit(self, out) == WF_OK) {
                s->rx_blocks++;
            } else {
                s->rx_overflows++;
                xcvr_error(self, XCVR_ERR_OVERFLOW, 0x01u, next->burst_id, next->release_ns, 1u);
            }
        } else if (st != WF_UNAVAILABLE) {
            s->rx_overflows++;
            xcvr_error(self, XCVR_ERR_OVERFLOW, 0x01u, next->burst_id, next->release_ns, 1u);
        }
        next->used = false;
    }
    xcvr_publish_counters(self);
}

/* ---- the one-shot `due` timer ------------------------------------------------------- */
/* Earliest future event: a pending tuning, a burst start or end, a held block's release.
 * 0 when there is none. */
static inline uint64_t xcvr_next_deadline(const Transceiver_state *s)
{
    uint64_t next = s->settled_ns > s->serviced_ns ? s->settled_ns : UINT64_MAX;   /* end of TUNING */
    for (uint32_t i = 0; i < XCVR_MAX_PENDING_TUNES; i++) {
        if (s->pending[i].used && s->pending[i].apply_at_ns < next) {
            next = s->pending[i].apply_at_ns;
        }
    }
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        const xcvr_burst *b = &s->bursts[i];
        if (!b->used || b->done) {
            continue;
        }
        if (!b->started && b->start_ns < next) {
            next = b->start_ns;
        } else if (b->started && b->end_ns != XCVR_OPEN_END && b->end_ns < next) {
            next = b->end_ns;
        }
    }
    for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
        if (s->hold[i].used && s->hold[i].release_ns < next) {
            next = s->hold[i].release_ns;
        }
    }
    return next == UINT64_MAX ? 0u : next;
}

/* Arm `due` (one-shot, terminal timebase, wf_timer_start_at underneath) for the earliest
 * deadline when that is earlier than the one already armed. The periodic `gate` timer
 * remains as a backstop. In the unit-test harness start_at is unavailable: the tests drive
 * the gate timer instead. */
static inline void xcvr_rearm(Transceiver *self)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t next = xcvr_next_deadline(s);
    if (next == 0u || (s->armed_ns != 0u && s->armed_ns <= next)) {
        return;
    }
    wf_time at;
    memset(&at, 0, sizeof at);
    at.ns = (int64_t)next;
    at.tb = WF_TB_TERMINAL;
    if (Transceiver_due_start_at(self, &at) == WF_OK) {
        s->armed_ns = next;
    }
}

static inline void xcvr_on_due(Transceiver *self)
{
    Transceiver_state_of(self)->armed_ns = 0u;
    xcvr_service(self, xcvr_now(self));
}

/* ---- handlers ----------------------------------------------------------------------- */
static inline void xcvr_on_tx(Transceiver *self, const XcvrSampleBlock *blk)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    xcvr_burst *b = xcvr_find_burst(s, blk->burst_id, false);

    if (s->silenced) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_SILENCED, 0x01u, blk->burst_id, now, 1u);
    } else if (b == NULL || b->direction != 0u || b->aborted) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_UNKNOWN_BURST, 0x01u, blk->burst_id, now, 0u);
    } else if (blk->count == 0u || blk->count > XCVR_BLOCK_MAX_SAMPLES || blk->first_sample > UINT32_MAX ||
               (b->length != 0u && blk->first_sample + blk->count > b->length)) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_BAD_PARAM, 0x01u, blk->burst_id, now, blk->count);
    } else {
        const uint64_t air = b->start_ns + xcvr_samples_ns(blk->first_sample, b->rate_hz);
        if (air < now) {
            s->tx_underflows++;
            xcvr_error(self, XCVR_ERR_UNDERFLOW, 0x01u, blk->burst_id, now, now - air);
        } else {
            xcvr_hold *slot = NULL;
            for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS && slot == NULL; i++) {
                if (!s->hold[i].used) {
                    slot = &s->hold[i];
                }
            }
            if (slot == NULL) {
                s->rx_overflows++;
                xcvr_error(self, XCVR_ERR_OVERFLOW, 0x01u, blk->burst_id, now, XCVR_HOLD_BLOCKS);
            } else {
                slot->used = true;
                slot->burst_id = blk->burst_id;
                slot->air_ns = air;
                slot->release_ns = air + Transceiver_get_loopback_delay_ns(self);
                memcpy(&slot->block, blk, sizeof slot->block);
                slot->block.flags = (uint8_t)(blk->flags & (XCVR_FLAG_BURST_START | XCVR_FLAG_BURST_END));
                if (blk->first_sample == 0u) {
                    slot->block.flags |= XCVR_FLAG_BURST_START;
                }
                if (b->length != 0u && blk->first_sample + blk->count == b->length) {
                    slot->block.flags |= XCVR_FLAG_BURST_END;
                }
            }
        }
    }
    xcvr_publish_counters(self);
}

static inline void xcvr_ack(Transceiver *self, bool create, uint32_t burst_id, int32_t status, uint64_t when_ns)
{
    XcvrBurstAck ack;
    memset(&ack, 0, sizeof ack);
    ack.burst_id = burst_id;
    ack.status = status;
    ack.planned_start_ns = when_ns;
    if (create) {
        (void)Transceiver_burst_create_reply_send(self, &ack);
    } else {
        (void)Transceiver_burst_stop_reply_send(self, &ack);
    }
}

static inline void xcvr_on_create(Transceiver *self, const XcvrBurstReq *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    const uint64_t earliest = now + Transceiver_get_min_lead_time_ns(self);
    const uint8_t dir = req->direction;
    uint64_t start = 0u;

    if (dir > 1u || req->when > XCVR_WHEN_STROBED ||
        (req->tuning_preset != XCVR_NO_PRESET &&
         (req->tuning_preset >= XCVR_MAX_PRESETS || !s->presets[req->tuning_preset].valid)) ||
        xcvr_find_burst(s, req->burst_id, true) != NULL) {
        xcvr_error(self, XCVR_ERR_BAD_PARAM, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_BAD_PARAM, 0u);
        return;
    }
    if (req->when == XCVR_WHEN_STROBED) {
        xcvr_error(self, XCVR_ERR_UNSUPPORTED, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_UNSUPPORTED, 0u);
        return;
    }
    if (dir == 0u && s->silenced) {
        xcvr_error(self, XCVR_ERR_SILENCED, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_SILENCED, 0u);
        return;
    }
    if (req->when == XCVR_WHEN_NOW) {
        start = earliest;
    } else if (req->when == XCVR_WHEN_RELATIVE) {
        if (s->has_last[dir] && s->last_end_ns[dir] == XCVR_OPEN_END) {
            xcvr_error(self, XCVR_ERR_OVERLAP, req->channel_mask, req->burst_id, now, 0u);
            xcvr_ack(self, true, req->burst_id, XCVR_ST_OVERLAP, 0u);
            return;
        }
        start = (s->has_last[dir] ? s->last_end_ns[dir] : earliest) + req->delay_ns;
    } else {
        start = req->start_ns;
    }
    if (start < earliest) {
        s->late_requests++;
        xcvr_error(self, XCVR_ERR_LATE_START, req->channel_mask, req->burst_id, now, earliest - start);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_LATE, start);
        xcvr_publish_counters(self);
        return;
    }
    const uint32_t rate = req->tuning_preset != XCVR_NO_PRESET ? s->presets[req->tuning_preset].sample_rate_hz
                                                                : s->sample_rate_hz;
    const uint64_t end = req->length_samples == 0u ? XCVR_OPEN_END
                                                   : start + xcvr_samples_ns(req->length_samples, rate);
    const xcvr_burst *other = xcvr_overlapping(s, dir, Transceiver_get_full_duplex(self), start, end);
    if (other != NULL) {
        xcvr_error(self, XCVR_ERR_OVERLAP, req->channel_mask, req->burst_id, now, other->id);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_OVERLAP, start);
        return;
    }
    xcvr_burst *b = xcvr_new_slot(s);
    if (b == NULL) {
        xcvr_ack(self, true, req->burst_id, XCVR_ST_NO_ROOM, start);
        return;
    }
    memset(b, 0, sizeof *b);
    b->used = true;
    b->id = req->burst_id;
    b->direction = dir;
    b->channel_mask = req->channel_mask;
    b->preset = req->tuning_preset;
    b->rate_hz = rate;
    b->length = req->length_samples;
    b->start_ns = start;
    b->end_ns = end;
    s->has_last[dir] = true;
    s->last_end_ns[dir] = b->end_ns;
    xcvr_ack(self, true, req->burst_id, XCVR_ST_OK, start);
}

static inline void xcvr_on_stop_burst(Transceiver *self, const XcvrBurstStop *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    xcvr_burst *b = xcvr_find_burst(s, req->burst_id, true);

    if (b == NULL) {
        xcvr_error(self, XCVR_ERR_UNKNOWN_BURST, 0u, req->burst_id, now, 0u);
        xcvr_ack(self, false, req->burst_id, XCVR_ST_UNKNOWN, 0u);
        return;
    }
    if (req->after_samples == 0u) {
        xcvr_end_burst(self, b, now, true);
    } else if (b->length == 0u || req->after_samples < b->length) {
        b->length = req->after_samples;
        b->end_ns = b->start_ns + xcvr_samples_ns(b->length, b->rate_hz);
        if (s->last_end_ns[b->direction] > b->end_ns) {
            s->last_end_ns[b->direction] = b->end_ns;
        }
        xcvr_drop_held(self, b->id, b->length);
        if (b->end_ns <= now) {
            xcvr_end_burst(self, b, now, false);
        }
    }
    xcvr_ack(self, false, req->burst_id, XCVR_ST_OK, b->end_ns);
    xcvr_publish_counters(self);
}

static inline void xcvr_on_tune(Transceiver *self, const XcvrTuneReq *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    XcvrTuneAck ack;
    memset(&ack, 0, sizeof ack);
    ack.preset = req->preset;
    ack.status = XCVR_ST_OK;

    if (req->preset >= XCVR_MAX_PRESETS || req->apply > 2u || req->sample_rate_hz == 0u ||
        req->sample_rate_hz > Transceiver_get_max_sample_rate_hz(self) ||
        req->carrier_hz < Transceiver_get_min_carrier_hz(self) || req->carrier_hz > Transceiver_get_max_carrier_hz(self)) {
        ack.status = XCVR_ST_BAD_PARAM;
        xcvr_error(self, XCVR_ERR_BAD_PARAM, req->channel_mask, 0u, now, req->preset);
    } else if (req->apply == 1u && req->apply_at_ns < now) {
        ack.status = XCVR_ST_LATE;
        s->late_requests++;
        xcvr_error(self, XCVR_ERR_LATE_TUNING, req->channel_mask, 0u, now, now - req->apply_at_ns);
    }
    if (ack.status == XCVR_ST_OK) {
        xcvr_preset *p = &s->presets[req->preset];
        p->valid = true;
        p->carrier_hz = (req->carrier_hz + 500u) / 1000u * 1000u;
        p->gain_mdb = xcvr_quantise_gain(self, req->gain_mdb);
        p->sample_rate_hz = req->sample_rate_hz;
        p->bandwidth_hz = (req->bandwidth_hz + 500u) / 1000u * 1000u;
        ack.carrier_hz = p->carrier_hz;
        ack.gain_mdb = p->gain_mdb;
        ack.sample_rate_hz = p->sample_rate_hz;
        ack.bandwidth_hz = p->bandwidth_hz;
        if (req->apply == 0u) {
            ack.effective_ns = now + Transceiver_get_tuning_duration_ns(self);
            xcvr_apply_preset(self, req->preset, ack.effective_ns);
        } else if (req->apply == 1u) {
            xcvr_pending_tune *slot = NULL;
            for (uint32_t i = 0; i < XCVR_MAX_PENDING_TUNES && slot == NULL; i++) {
                if (!s->pending[i].used) {
                    slot = &s->pending[i];
                }
            }
            if (slot == NULL) {
                ack.status = XCVR_ST_NO_ROOM;
            } else {
                slot->used = true;
                slot->preset = req->preset;
                slot->apply_at_ns = req->apply_at_ns;
                ack.effective_ns = req->apply_at_ns + Transceiver_get_tuning_duration_ns(self);
            }
        }
    }
    (void)Transceiver_tuning_tune_reply_send(self, &ack);
    xcvr_publish_counters(self);
}

static inline void xcvr_on_lock_gain(Transceiver *self, const XcvrGainLock *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    if ((req->channel_mask & 0x01u) != 0u) {
        s->gain_locked = req->lock;
        xcvr_gain_report(self, xcvr_now(self));
    }
}

static inline void xcvr_on_reset(Transceiver *self, const XcvrReset *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    (void)req;
    xcvr_abort_all(self, -1, now);
    for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
        if (s->hold[i].used) {
            s->hold[i].used = false;
            s->tx_discarded++;
        }
    }
    memset(s->pending, 0, sizeof s->pending);
    s->has_last[0] = false;
    s->has_last[1] = false;
    xcvr_event(self, XCVR_EV_RESET, 0x01u, 0u, now);
    xcvr_publish_counters(self);
}

static inline void xcvr_on_silence(Transceiver *self, const XcvrSilence *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    if (req->on && !s->silenced) {
        s->silenced = true;
        xcvr_abort_all(self, 0, now);
        xcvr_event(self, XCVR_EV_SILENCE_ON, 0x01u, 0u, now);
    } else if (!req->on && s->silenced) {
        s->silenced = false;
        xcvr_event(self, XCVR_EV_SILENCE_OFF, 0x01u, 0u, now);
    }
    xcvr_publish_counters(self);
}

static inline void xcvr_on_time(Transceiver *self, const XcvrTimeQuery *req)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    XcvrTimeReply r;
    memset(&r, 0, sizeof r);
    r.which = req->which;
    r.uncertainty_ns = Transceiver_get_time_uncertainty_ns(self);
    if (req->which == 0u) {
        r.time_ns = xcvr_now(self);
        r.valid = true;
    } else if (req->which == 1u && s->has_last_start) {
        r.time_ns = s->last_start_ns;
        r.valid = true;
    }
    (void)Transceiver_time_call_reply_send(self, &r);
}

#endif /* TRANSCEIVER_LOGIC_H */
