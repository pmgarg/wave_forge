/* Transceiver logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Host model of a transceiver in digital loopback. Nothing here drives RF hardware.
 *
 *  - Transceiver time is the platform terminal time in ns (time_coupling 2). It is read with
 *    wf_time_now(WF_TB_TERMINAL) when the runtime has the Time Service API, else derived
 *    from wf_now_us(), which reads the same monotonic clock.
 *  - Channels: tx_channels transmit and rx_channels receive channels (1..4 each, configure
 *    properties). Every sample block names its channel; tx0 and rx0 carry the blocks of all
 *    channels of their direction. A burst names its channels with channel_mask. Transmit
 *    channel c loops back to receive channel c (blocks of a channel with no receive peer are
 *    put on air but not returned).
 *  - Bursts are created now (after min_lead_time_ns), relative to the end of the previous
 *    burst of the same direction, at an absolute transceiver time, or on a strobe (strobed:
 *    start = strobe time + delay_ns). A start earlier than now + min_lead_time_ns is refused
 *    as late (status -2) and reported on `errors`; for a strobed burst only a start that has
 *    already passed when the strobe arrives is late. A strobed burst with no strobe within
 *    strobe_timeout_ns is dropped and reported (error 10). Bursts of one direction may not
 *    overlap on a shared channel; with full_duplex false, no transmit and receive bursts may
 *    overlap at all (half duplex).
 *  - Strobes come from mgmt.strobe (time_ns 0: now, else the capture time of an external
 *    strobe, which may not be in the future) or from the periodic host source
 *    strobe_period_ns (strobes at the multiples of the period).
 *  - A transmit block of burst B with first sample k goes on air at
 *        air = B.start + k * 1e9 / rate
 *    It is held until air + loopback_delay_ns and then returned on rx0 with time_ns set to
 *    that time and flag 4 (time valid). A block that arrives after its air time is a
 *    transmit underflow: discarded, counted and reported.
 *  - Receive packets (TS-0008 §3.1.8.1.8, §3.1.10): a released block of count samples goes out
 *    on rx0 as count / L packets of L samples and one of the remainder, L being
 *    rx_packet_length (rx_packets.set_length, 1..256, default 256: one packet per block).
 *    Packet k starts at burst sample first_sample + k*L and is stamped at its own receive time;
 *    flag 1 stays on the first packet, flag 2 on the last, which also gets flag 8 (last packet
 *    of the block). The length is read when a block is released, so a new length applies from
 *    the next block; a reset keeps it. TS-0008 latches it when a receive burst is created
 *    (§2.3.2.1.3); receive bursts do not gate the loopback data of this model, so it cannot.
 *  - Channel state machine per direction and channel: IDLE, TUNING, PROCESSING (inside
 *    OPERATING) and RESETTING. A reset (mgmt.reset or the error policy) aborts the bursts of
 *    the channels, which stay RESETTING for reset_duration_ns; creation on them is refused
 *    meanwhile (status -8, error 11); event 7 says the reset is done. Every state change of a
 *    channel is an event of kind 9 on `events` (direction, channel mask, new state).
 *  - Error reaction policy (error_policy, 2 bits per error code c at bit 2*(c-1)): 0 report
 *    only, 1 stop the burst concerned, 2 reset its channels (3 is treated as 0). It is
 *    applied to the errors that happen while processing: 2 underflow, 3 overflow,
 *    10 strobe timeout. Refused requests are always report only.
 *  - Simulated AGC (agc_enabled): for every block returned on receive channel c, the level
 *    the converter would see is the block's peak level in mdBFS + gain - 30 dB. Above
 *    agc_target_mdbfs the gain drops by at most agc_attack_mdb, below it rises by at most
 *    agc_decay_mdb, within the gain range; each change is an XcvrGainReport stamped with the
 *    block's receive time. A locked channel (lock_gain) keeps its gain. The gain is reported,
 *    not applied to the sample values of the digital loopback.
 *  - Time moves forward in xcvr_service: end of RESETTING, strobes and strobe timeouts,
 *    timed tuning, burst start and end events, release of held blocks. It runs from the
 *    one-shot `due` timer, armed with Transceiver_due_start_at (wf_timer_start_at, terminal
 *    timebase) for the next deadline, and from the periodic `gate` timer as a backstop.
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
#define XCVR_FLAG_LAST_PACKET 0x08u   /* receive: the last packet of a released block */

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
#define XCVR_ST_BUSY (-8)

#define XCVR_EV_TX_STARTED 1u
#define XCVR_EV_TX_STOPPED 2u
#define XCVR_EV_RX_STARTED 3u
#define XCVR_EV_RX_STOPPED 4u
#define XCVR_EV_SILENCE_ON 5u
#define XCVR_EV_SILENCE_OFF 6u
#define XCVR_EV_RESET 7u
#define XCVR_EV_TUNED 8u
#define XCVR_EV_STATE 9u
#define XCVR_EV_STROBE 10u

#define XCVR_ERR_LATE_START 1u
#define XCVR_ERR_UNDERFLOW 2u
#define XCVR_ERR_OVERFLOW 3u
#define XCVR_ERR_OVERLAP 4u
#define XCVR_ERR_LATE_TUNING 5u
#define XCVR_ERR_UNKNOWN_BURST 6u
#define XCVR_ERR_UNSUPPORTED 7u
#define XCVR_ERR_BAD_PARAM 8u
#define XCVR_ERR_SILENCED 9u
#define XCVR_ERR_STROBE_TIMEOUT 10u
#define XCVR_ERR_BUSY 11u

#define XCVR_POLICY_REPORT 0u
#define XCVR_POLICY_STOP_BURST 1u
#define XCVR_POLICY_RESET_CHANNEL 2u

#define XCVR_STATE_IDLE 0u        /* channel state; tx_state / rx_state: of the channel group */
#define XCVR_STATE_TUNING 1u      /* the front end settles after a tuning */
#define XCVR_STATE_PROCESSING 2u  /* a burst on this channel is on */
#define XCVR_STATE_RESETTING 3u   /* a reset is in progress */

#define XCVR_NO_PRESET 65535u
#define XCVR_BLOCK_MAX_SAMPLES 256u
#define XCVR_DEFAULT_RATE_HZ 1000000u
#define XCVR_OPEN_END UINT64_MAX
#define XCVR_AGC_REF_MDB 30000    /* the converter level is the block level + gain - 30 dB */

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

/* ---- channels ----------------------------------------------------------------------- */
static inline uint32_t xcvr_channels(Transceiver *self, uint8_t direction)
{
    const uint32_t n = direction == 0u ? Transceiver_get_tx_channels(self) : Transceiver_get_rx_channels(self);
    return n < 1u ? 1u : (n > XCVR_MAX_CHANNELS ? XCVR_MAX_CHANNELS : n);
}

static inline uint8_t xcvr_all_channels(Transceiver *self, uint8_t direction)
{
    return (uint8_t)((1u << xcvr_channels(self, direction)) - 1u);
}

/* ---- level and AGC arithmetic (integers only, deterministic) ------------------------ */
/* log2(x) in Q16 for x >= 1 (bit-by-bit squaring of the normalised mantissa). */
static inline int32_t xcvr_log2_q16(uint32_t x)
{
    uint32_t n = 0u;
    while (n < 31u && (x >> (n + 1u)) != 0u) {
        n++;
    }
    uint64_t m = n <= 30u ? ((uint64_t)x << (30u - n)) : ((uint64_t)x >> (n - 30u));   /* [1,2) in Q30 */
    int32_t frac = 0;
    for (uint32_t i = 0; i < 16u; i++) {
        m = (m * m) >> 30;
        frac <<= 1;
        if (m >= (2ull << 30)) {
            m >>= 1;
            frac |= 1;
        }
    }
    return (int32_t)(n << 16) + frac;
}

/* Peak level of a block in mdBFS (16-bit full scale is 0); INT32_MIN for a silent block.
 * 20 log10(peak / 32768) = 6.0206 dB per factor 2, truncated toward zero. */
static inline int32_t xcvr_block_level_mdbfs(const XcvrSampleBlock *blk)
{
    uint32_t peak = 0u;
    const uint32_t n = 2u * (blk->count > XCVR_BLOCK_MAX_SAMPLES ? XCVR_BLOCK_MAX_SAMPLES : blk->count);
    for (uint32_t i = 0; i < n; i++) {
        const int32_t v = blk->iq[i];
        const uint32_t a = (uint32_t)(v < 0 ? -v : v);
        if (a > peak) {
            peak = a;
        }
    }
    if (peak == 0u) {
        return INT32_MIN;
    }
    return (int32_t)(((int64_t)xcvr_log2_q16(peak) - (15 << 16)) * 60206 / 655360);
}

/* ---- notifications ------------------------------------------------------------------ */
static inline uint8_t xcvr_state_of_channel(Transceiver *self, uint8_t direction, uint32_t ch, uint64_t now)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    if (now < s->resetting_until[direction][ch]) {
        return XCVR_STATE_RESETTING;
    }
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        const xcvr_burst *b = &s->bursts[i];
        if (b->used && b->started && !b->done && b->direction == direction && (b->channel_mask & (1u << ch)) != 0u) {
            return XCVR_STATE_PROCESSING;
        }
    }
    return now < s->settled_ns ? XCVR_STATE_TUNING : XCVR_STATE_IDLE;
}

/* State of the channel group of one direction: resetting, else processing, else tuning. */
static inline uint8_t xcvr_group_state(Transceiver *self, uint8_t direction, uint64_t now)
{
    uint8_t g = XCVR_STATE_IDLE;
    const uint32_t n = xcvr_channels(self, direction);
    for (uint32_t ch = 0; ch < n; ch++) {
        const uint8_t st = xcvr_state_of_channel(self, direction, ch, now);
        if (st == XCVR_STATE_RESETTING || (st == XCVR_STATE_PROCESSING && g != XCVR_STATE_RESETTING) ||
            (st == XCVR_STATE_TUNING && g == XCVR_STATE_IDLE)) {
            g = st;
        }
    }
    return g;
}

static inline void xcvr_event_full(Transceiver *self, uint8_t kind, uint8_t mask, uint32_t burst_id, uint64_t time_ns,
                                   uint8_t direction, uint8_t state)
{
    XcvrEvent ev;
    memset(&ev, 0, sizeof ev);
    ev.kind = kind;
    ev.channel_mask = mask;
    ev.burst_id = burst_id;
    ev.time_ns = time_ns;
    ev.direction = direction;
    ev.state = state;
    if (Transceiver_events_send(self, &ev) == WF_OK) {
        Transceiver_state_of(self)->events_sent++;
    }
}

static inline void xcvr_event(Transceiver *self, uint8_t kind, uint8_t mask, uint32_t burst_id, uint64_t time_ns)
{
    xcvr_event_full(self, kind, mask, burst_id, time_ns, 0u, 0u);
}

/* Publish the counters and the channel states; one event of kind 9 per channel whose state
 * changed since the last call. */
static inline void xcvr_publish_counters(Transceiver *self)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    uint32_t packed = 0u;
    for (uint8_t dir = 0u; dir < 2u; dir++) {
        const uint32_t n = xcvr_channels(self, dir);
        for (uint32_t ch = 0; ch < n; ch++) {
            const uint8_t st = xcvr_state_of_channel(self, dir, ch, now);
            packed |= (uint32_t)st << (16u * dir + 4u * ch);
            if (st != s->last_state[dir][ch]) {
                s->last_state[dir][ch] = st;
                xcvr_event_full(self, XCVR_EV_STATE, (uint8_t)(1u << ch), 0u, now, dir, st);
            }
        }
    }
    Transceiver_set_channel_states(self, packed);
    Transceiver_set_tx_state(self, xcvr_group_state(self, 0u, now));
    Transceiver_set_rx_state(self, xcvr_group_state(self, 1u, now));
    Transceiver_set_bursts_started(self, s->bursts_started);
    Transceiver_set_bursts_done(self, s->bursts_done);
    Transceiver_set_late_requests(self, s->late_requests);
    Transceiver_set_tx_blocks(self, s->tx_blocks);
    Transceiver_set_rx_blocks(self, s->rx_blocks);
    Transceiver_set_tx_underflows(self, s->tx_underflows);
    Transceiver_set_rx_overflows(self, s->rx_overflows);
    Transceiver_set_tx_discarded(self, s->tx_discarded);
    Transceiver_set_strobes(self, s->strobes);
    Transceiver_set_strobe_timeouts(self, s->strobe_timeouts);
    Transceiver_set_policy_actions(self, s->policy_actions);
    Transceiver_set_agc_changes(self, s->agc_changes);
    Transceiver_set_rx_packet_length(self, s->rx_packet_length);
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

static inline void xcvr_gain_report(Transceiver *self, uint8_t channel, uint64_t from_ns)
{
    const Transceiver_state *s = Transceiver_state_of(self);
    XcvrGainReport g;
    memset(&g, 0, sizeof g);
    g.channel = channel;
    g.gain_mdb = s->rx_gain_mdb[channel];
    g.from_ns = from_ns;
    g.locked = (s->gain_lock_mask & (1u << channel)) != 0u;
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

/* The live, scheduled burst whose interval meets [start, end), or NULL: of the same direction
 * on a shared channel, or of the other direction when the transceiver is half duplex
 * (full_duplex false). Bursts still waiting for a strobe have no interval yet. */
static inline const xcvr_burst *xcvr_overlapping(const Transceiver_state *s, uint8_t direction, uint8_t mask,
                                                 bool full_duplex, uint64_t start, uint64_t end)
{
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        const xcvr_burst *b = &s->bursts[i];
        const bool conflicts = b->direction == direction ? (b->channel_mask & mask) != 0u : !full_duplex;
        if (b->used && !b->done && !b->strobed && conflicts && start < b->end_ns && b->start_ns < end) {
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
    b->strobed = false;
    b->end_ns = at_ns;
    if (aborted) {
        xcvr_drop_held(self, b->id, 0u);
    }
    s->bursts_done++;
    if (s->has_last[b->direction] && s->last_end_ns[b->direction] > at_ns) {
        s->last_end_ns[b->direction] = at_ns;
    }
}

/* Abort the live bursts of a direction (-1: both) that use a channel of mask. */
static inline void xcvr_abort_all(Transceiver *self, int direction, uint8_t mask, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (b->used && !b->done && (direction < 0 || b->direction == (uint8_t)direction) &&
            (b->channel_mask & mask) != 0u) {
            xcvr_end_burst(self, b, now, true);
        }
    }
}

/* True when a channel of mask in that direction is RESETTING at `now`. */
static inline bool xcvr_resetting(const Transceiver_state *s, uint8_t direction, uint8_t mask, uint64_t now)
{
    for (uint32_t ch = 0; ch < XCVR_MAX_CHANNELS; ch++) {
        if ((mask & (1u << ch)) != 0u && now < s->resetting_until[direction][ch]) {
            return true;
        }
    }
    return false;
}

/* Reset the channels of mask (direction -1: both): abort their bursts and keep them
 * RESETTING for reset_duration_ns. Event 7 is sent when the reset is done (at once for a
 * zero duration). */
static inline void xcvr_reset_channels(Transceiver *self, int direction, uint8_t mask, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t until = now + Transceiver_get_reset_duration_ns(self);
    xcvr_abort_all(self, direction, mask, now);
    for (uint8_t dir = 0u; dir < 2u; dir++) {
        if (direction >= 0 && (uint8_t)direction != dir) {
            continue;
        }
        for (uint32_t ch = 0; ch < XCVR_MAX_CHANNELS; ch++) {
            if ((mask & (1u << ch)) != 0u && until > s->resetting_until[dir][ch]) {
                s->resetting_until[dir][ch] = until;
            }
        }
    }
    if (until == now) {
        xcvr_event(self, XCVR_EV_RESET, mask, 0u, now);
    } else {
        s->reset_pending = true;
        s->reset_mask = (uint8_t)(s->reset_mask | mask);
        if (until > s->reset_done_ns) {
            s->reset_done_ns = until;
        }
    }
}

/* Error reaction policy (2 bits per error code). */
static inline uint32_t xcvr_policy(Transceiver *self, uint16_t code)
{
    const uint32_t p = code == 0u || code > 16u ? 0u : (Transceiver_get_error_policy(self) >> (2u * (code - 1u))) & 3u;
    return p == 3u ? XCVR_POLICY_REPORT : p;
}

static inline void xcvr_react(Transceiver *self, uint16_t code, uint32_t burst_id, uint8_t direction, uint8_t mask,
                              uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint32_t p = xcvr_policy(self, code);
    if (p == XCVR_POLICY_STOP_BURST) {
        xcvr_burst *b = xcvr_find_burst(s, burst_id, true);
        if (b != NULL) {
            xcvr_end_burst(self, b, now, true);
            s->policy_actions++;
        }
    } else if (p == XCVR_POLICY_RESET_CHANNEL) {
        xcvr_reset_channels(self, direction, mask == 0u ? 0x01u : mask, now);
        s->policy_actions++;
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
    xcvr_event(self, XCVR_EV_TUNED, xcvr_all_channels(self, 0u), 0u, effective_ns);
    for (uint8_t ch = 0u; ch < xcvr_channels(self, 1u); ch++) {
        if ((s->gain_lock_mask & (1u << ch)) == 0u) {
            s->rx_gain_mdb[ch] = p->gain_mdb;
        }
        xcvr_gain_report(self, ch, effective_ns);
    }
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

/* One AGC step on receive channel ch for a block received at time at_ns. */
static inline void xcvr_agc(Transceiver *self, uint8_t ch, const XcvrSampleBlock *blk, uint64_t at_ns)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const int32_t level = xcvr_block_level_mdbfs(blk);
    if (level == INT32_MIN) {
        return;
    }
    s->last_level_mdbfs[ch] = level;
    if (!Transceiver_get_agc_enabled(self) || (s->gain_lock_mask & (1u << ch)) != 0u) {
        return;
    }
    const int64_t adc = (int64_t)level + s->rx_gain_mdb[ch] - XCVR_AGC_REF_MDB;
    const int64_t err = (int64_t)Transceiver_get_agc_target_mdbfs(self) - adc;
    int64_t g = s->rx_gain_mdb[ch];
    if (err < 0) {
        const int64_t step = (int64_t)Transceiver_get_agc_attack_mdb(self);
        g -= -err < step ? -err : step;
    } else if (err > 0) {
        const int64_t step = (int64_t)Transceiver_get_agc_decay_mdb(self);
        g += err < step ? err : step;
    }
    if (g < Transceiver_get_min_gain_mdb(self)) {
        g = Transceiver_get_min_gain_mdb(self);
    }
    if (g > Transceiver_get_max_gain_mdb(self)) {
        g = Transceiver_get_max_gain_mdb(self);
    }
    if (g != s->rx_gain_mdb[ch]) {
        s->rx_gain_mdb[ch] = (int32_t)g;
        s->agc_changes++;
        xcvr_gain_report(self, ch, at_ns);
    }
}

/* ---- lifecycle ---------------------------------------------------------------------- */
static inline wf_status xcvr_initialize(Transceiver *self)
{
    Transceiver_state *s = Transceiver_state_of(self);
    memset(s, 0, sizeof *s);
    s->sample_rate_hz = XCVR_DEFAULT_RATE_HZ;
    s->rx_packet_length = XCVR_BLOCK_MAX_SAMPLES;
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
           "underflows %lu, overflows %lu, discarded %lu, errors %lu, events %lu, strobes %lu, "
           "strobe timeouts %lu, policy actions %lu, agc changes %lu",
           Transceiver_instance_id(self), (unsigned long)s->bursts_started, (unsigned long)s->bursts_done,
           (unsigned long)s->late_requests, (unsigned long)s->tx_blocks, (unsigned long)s->rx_blocks,
           (unsigned long)s->tx_underflows, (unsigned long)s->rx_overflows, (unsigned long)s->tx_discarded,
           (unsigned long)s->errors_sent, (unsigned long)s->events_sent, (unsigned long)s->strobes,
           (unsigned long)s->strobe_timeouts, (unsigned long)s->policy_actions, (unsigned long)s->agc_changes);
    return WF_OK;
}

static inline wf_status xcvr_configure(Transceiver *self, uint32_t prop_index)
{
    (void)prop_index;   /* ranges are checked by the generated code */
    xcvr_publish_counters(self);   /* channel counts may have changed */
    return WF_OK;
}

/* ---- strobes ------------------------------------------------------------------------ */
/* A strobe captured at transceiver time t on the channels of mask: every strobed burst
 * waiting on one of them is scheduled at t + its delay (refused as late when that has
 * passed, or as an overlap). Returns how many bursts it scheduled. */
static inline uint32_t xcvr_strobe(Transceiver *self, uint8_t mask, uint64_t t, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    uint32_t scheduled = 0u;
    s->strobes++;
    s->has_last_strobe = true;
    s->last_strobe_ns = t;
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (!b->used || b->done || !b->strobed || (b->channel_mask & mask) == 0u) {
            continue;
        }
        const uint64_t start = t + b->delay_ns;
        const uint64_t end = b->length == 0u ? XCVR_OPEN_END : start + xcvr_samples_ns(b->length, b->rate_hz);
        if (start < now) {
            s->late_requests++;
            xcvr_error(self, XCVR_ERR_LATE_START, b->channel_mask, b->id, now, now - start);
            xcvr_end_burst(self, b, now, true);
            continue;
        }
        const xcvr_burst *other =
            xcvr_overlapping(s, b->direction, b->channel_mask, Transceiver_get_full_duplex(self), start, end);
        if (other != NULL) {
            xcvr_error(self, XCVR_ERR_OVERLAP, b->channel_mask, b->id, now, other->id);
            xcvr_end_burst(self, b, now, true);
            continue;
        }
        b->strobed = false;
        b->start_ns = start;
        b->end_ns = end;
        s->has_last[b->direction] = true;
        s->last_end_ns[b->direction] = end;
        scheduled++;
    }
    return scheduled;
}

/* ---- receive packets ------------------------------------------------------------------ */
/* Deliver a released block on rx0 as packets of rx_packet_length samples (see the top of this
 * file). The AGC measures the whole block once, with the first packet. When rx0 refuses a
 * packet, the rest of the block is lost: one overflow, whose detail is the number of packets
 * lost. When rx0 is not connected nothing is delivered and nothing counts as lost. */
static inline void xcvr_deliver(Transceiver *self, const xcvr_hold *h, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const XcvrSampleBlock *blk = &h->block;
    const uint8_t ch = blk->channel;
    const uint32_t len = s->rx_packet_length;   /* read at release: a new length applies from the next block */
    const uint32_t count = blk->count;
    const uint32_t packets = (count + len - 1u) / len;
    for (uint32_t k = 0; k < packets; k++) {
        const uint32_t off = k * len;
        const uint32_t n = count - off < len ? count - off : len;
        const bool last = k + 1u == packets;
        XcvrSampleBlock *out = NULL;
        const wf_status st = Transceiver_rx0_loan(self, &out);
        if (st == WF_UNAVAILABLE) {
            return;   /* rx0 not connected: nothing is delivered, nothing is lost */
        }
        bool sent = false;
        if (st == WF_OK) {
            memset(out, 0, sizeof *out);   /* the I/Q pairs after count are zero */
            out->channel = ch;
            out->burst_id = blk->burst_id;
            out->block_seq = blk->block_seq;
            out->first_sample = blk->first_sample + off;
            /* base + sample index / rate: for k = 0 this is the block's release time */
            out->time_ns = h->base_ns + xcvr_samples_ns(out->first_sample, h->rate_hz);
            out->count = (uint16_t)n;
            out->flags = (uint8_t)(XCVR_FLAG_TIME_VALID | (k == 0u ? (blk->flags & XCVR_FLAG_BURST_START) : 0u) |
                                   (last ? ((blk->flags & XCVR_FLAG_BURST_END) | XCVR_FLAG_LAST_PACKET) : 0u));
            memcpy(out->iq, &blk->iq[2u * off], 2u * n * sizeof out->iq[0]);
            if (k == 0u) {
                xcvr_agc(self, ch, blk, h->release_ns);
            }
            sent = Transceiver_rx0_commit(self, out) == WF_OK;
        }
        if (!sent) {
            s->rx_overflows++;
            xcvr_error(self, XCVR_ERR_OVERFLOW, (uint8_t)(1u << ch), h->burst_id, h->release_ns, packets - k);
            xcvr_react(self, XCVR_ERR_OVERFLOW, h->burst_id, 1u, (uint8_t)(1u << ch), now);
            return;
        }
    }
    s->rx_blocks++;
}

/* ---- the gate: time moves forward --------------------------------------------------- */
static inline void xcvr_service(Transceiver *self, uint64_t now)
{
    Transceiver_state *s = Transceiver_state_of(self);
    s->serviced_ns = now;

    if (s->reset_pending && now >= s->reset_done_ns) {
        s->reset_pending = false;
        xcvr_event(self, XCVR_EV_RESET, s->reset_mask, 0u, s->reset_done_ns);
        s->reset_mask = 0u;
    }

    /* Periodic strobe source (host simulation of an external strobe line). */
    const uint32_t period = Transceiver_get_strobe_period_ns(self);
    if (period == 0u) {
        s->next_strobe_ns = 0u;
    } else if (s->next_strobe_ns == 0u) {
        s->next_strobe_ns = (now / period + 1u) * period;
    } else if (now >= s->next_strobe_ns) {
        const uint64_t t = s->next_strobe_ns + (now - s->next_strobe_ns) / period * period;
        s->next_strobe_ns = t + period;
        if (xcvr_strobe(self, 0xFFu, t, now) > 0u) {
            xcvr_event(self, XCVR_EV_STROBE, 0xFFu, 0u, t);
        }
    }

    /* Strobed bursts that waited too long. */
    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (b->used && !b->done && b->strobed && now >= b->strobe_deadline_ns) {
            s->strobe_timeouts++;
            xcvr_error(self, XCVR_ERR_STROBE_TIMEOUT, b->channel_mask, b->id, b->strobe_deadline_ns,
                       Transceiver_get_strobe_timeout_ns(self));
            xcvr_end_burst(self, b, b->strobe_deadline_ns, true);
            xcvr_react(self, XCVR_ERR_STROBE_TIMEOUT, b->id, b->direction, b->channel_mask, now);
        }
    }

    for (uint32_t i = 0; i < XCVR_MAX_PENDING_TUNES; i++) {
        xcvr_pending_tune *t = &s->pending[i];
        if (t->used && now >= t->apply_at_ns) {
            t->used = false;
            xcvr_apply_preset(self, t->preset, t->apply_at_ns + Transceiver_get_tuning_duration_ns(self));
        }
    }

    for (uint32_t i = 0; i < XCVR_MAX_BURSTS; i++) {
        xcvr_burst *b = &s->bursts[i];
        if (!b->used || b->done || b->strobed) {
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
        s->tx_blocks++;
        next->used = false;   /* the slot is free; its contents stay valid for the delivery */
        if (next->block.channel >= xcvr_channels(self, 1u)) {
            continue;   /* no receive channel of that number: on air, not returned */
        }
        xcvr_deliver(self, next, now);
    }
    xcvr_publish_counters(self);
}

/* ---- the one-shot `due` timer ------------------------------------------------------- */
/* Earliest future event: a pending tuning, a burst start or end, a strobe timeout or the
 * next periodic strobe, the end of RESETTING, a held block's release. 0 when there is none. */
static inline uint64_t xcvr_next_deadline(const Transceiver_state *s)
{
    uint64_t next = s->settled_ns > s->serviced_ns ? s->settled_ns : UINT64_MAX;   /* end of TUNING */
    bool waiting = false;
    if (s->reset_pending && s->reset_done_ns < next) {
        next = s->reset_done_ns;
    }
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
        if (b->strobed) {
            waiting = true;
            if (b->strobe_deadline_ns < next) {
                next = b->strobe_deadline_ns;
            }
        } else if (!b->started && b->start_ns < next) {
            next = b->start_ns;
        } else if (b->started && b->end_ns != XCVR_OPEN_END && b->end_ns < next) {
            next = b->end_ns;
        }
    }
    if (waiting && s->next_strobe_ns != 0u && s->next_strobe_ns < next) {
        next = s->next_strobe_ns;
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
    const uint8_t chmask = blk->channel < 8u ? (uint8_t)(1u << blk->channel) : 0u;

    if (s->silenced) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_SILENCED, chmask, blk->burst_id, now, 1u);
    } else if (b == NULL || b->direction != 0u || b->aborted || b->strobed) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_UNKNOWN_BURST, chmask, blk->burst_id, now, 0u);
    } else if (blk->count == 0u || blk->count > XCVR_BLOCK_MAX_SAMPLES || blk->first_sample > UINT32_MAX ||
               blk->channel >= xcvr_channels(self, 0u) || (b->channel_mask & chmask) == 0u ||
               (b->length != 0u && blk->first_sample + blk->count > b->length)) {
        s->tx_discarded++;
        xcvr_error(self, XCVR_ERR_BAD_PARAM, chmask, blk->burst_id, now, blk->count);
    } else {
        const uint64_t air = b->start_ns + xcvr_samples_ns(blk->first_sample, b->rate_hz);
        if (air < now) {
            s->tx_underflows++;
            xcvr_error(self, XCVR_ERR_UNDERFLOW, chmask, blk->burst_id, now, now - air);
            xcvr_react(self, XCVR_ERR_UNDERFLOW, blk->burst_id, 0u, b->channel_mask, now);
        } else {
            xcvr_hold *slot = NULL;
            for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS && slot == NULL; i++) {
                if (!s->hold[i].used) {
                    slot = &s->hold[i];
                }
            }
            if (slot == NULL) {
                s->rx_overflows++;
                xcvr_error(self, XCVR_ERR_OVERFLOW, chmask, blk->burst_id, now, XCVR_HOLD_BLOCKS);
                xcvr_react(self, XCVR_ERR_OVERFLOW, blk->burst_id, 0u, b->channel_mask, now);
            } else {
                slot->used = true;
                slot->burst_id = blk->burst_id;
                slot->air_ns = air;
                slot->release_ns = air + Transceiver_get_loopback_delay_ns(self);
                slot->base_ns = b->start_ns + Transceiver_get_loopback_delay_ns(self);
                slot->rate_hz = b->rate_hz;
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

    if (dir > 1u || req->when > XCVR_WHEN_STROBED || req->channel_mask == 0u ||
        (req->channel_mask & (uint8_t)~xcvr_all_channels(self, dir)) != 0u ||
        (req->tuning_preset != XCVR_NO_PRESET &&
         (req->tuning_preset >= XCVR_MAX_PRESETS || !s->presets[req->tuning_preset].valid)) ||
        xcvr_find_burst(s, req->burst_id, true) != NULL) {
        xcvr_error(self, XCVR_ERR_BAD_PARAM, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_BAD_PARAM, 0u);
        return;
    }
    if (xcvr_resetting(s, dir, req->channel_mask, now)) {
        xcvr_error(self, XCVR_ERR_BUSY, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_BUSY, 0u);
        return;
    }
    if (dir == 0u && s->silenced) {
        xcvr_error(self, XCVR_ERR_SILENCED, req->channel_mask, req->burst_id, now, 0u);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_SILENCED, 0u);
        return;
    }
    const uint32_t rate = req->tuning_preset != XCVR_NO_PRESET ? s->presets[req->tuning_preset].sample_rate_hz
                                                                : s->sample_rate_hz;
    if (req->when == XCVR_WHEN_STROBED) {
        xcvr_burst *b = xcvr_new_slot(s);
        if (b == NULL) {
            xcvr_ack(self, true, req->burst_id, XCVR_ST_NO_ROOM, 0u);
            return;
        }
        memset(b, 0, sizeof *b);
        b->used = true;
        b->strobed = true;
        b->id = req->burst_id;
        b->direction = dir;
        b->channel_mask = req->channel_mask;
        b->preset = req->tuning_preset;
        b->rate_hz = rate;
        b->length = req->length_samples;
        b->delay_ns = req->delay_ns;
        b->start_ns = XCVR_OPEN_END;
        b->end_ns = XCVR_OPEN_END;
        b->strobe_deadline_ns = now + Transceiver_get_strobe_timeout_ns(self);
        xcvr_ack(self, true, req->burst_id, XCVR_ST_OK, 0u);   /* the start is known at the strobe */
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
    const uint64_t end = req->length_samples == 0u ? XCVR_OPEN_END
                                                   : start + xcvr_samples_ns(req->length_samples, rate);
    const xcvr_burst *other =
        xcvr_overlapping(s, dir, req->channel_mask, Transceiver_get_full_duplex(self), start, end);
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
    if (req->after_samples == 0u || b->strobed) {
        xcvr_end_burst(self, b, now, true);   /* a burst still waiting for its strobe is cancelled */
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
    const uint64_t now = xcvr_now(self);
    for (uint8_t ch = 0u; ch < xcvr_channels(self, 1u); ch++) {
        if ((req->channel_mask & (1u << ch)) == 0u) {
            continue;
        }
        if (req->lock) {
            s->gain_lock_mask = (uint8_t)(s->gain_lock_mask | (1u << ch));
        } else {
            s->gain_lock_mask = (uint8_t)(s->gain_lock_mask & ~(1u << ch));
        }
        xcvr_gain_report(self, ch, now);
    }
}

static inline void xcvr_on_reset(Transceiver *self, const XcvrReset *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    (void)req;
    xcvr_reset_channels(self, -1, xcvr_all_channels(self, 0u) | xcvr_all_channels(self, 1u), now);
    for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
        if (s->hold[i].used) {
            s->hold[i].used = false;
            s->tx_discarded++;
        }
    }
    memset(s->pending, 0, sizeof s->pending);
    s->has_last[0] = false;
    s->has_last[1] = false;
    xcvr_publish_counters(self);
}

static inline void xcvr_on_silence(Transceiver *self, const XcvrSilence *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    const uint64_t now = xcvr_now(self);
    if (req->on && !s->silenced) {
        s->silenced = true;
        xcvr_abort_all(self, 0, 0xFFu, now);
        xcvr_event(self, XCVR_EV_SILENCE_ON, xcvr_all_channels(self, 0u), 0u, now);
    } else if (!req->on && s->silenced) {
        s->silenced = false;
        xcvr_event(self, XCVR_EV_SILENCE_OFF, xcvr_all_channels(self, 0u), 0u, now);
    }
    xcvr_publish_counters(self);
}

/* mgmt.strobe: an application strobe now (time_ns 0) or an external strobe captured at
 * time_ns (not in the future). channel_mask 0 means every channel. */
static inline void xcvr_on_strobe(Transceiver *self, const XcvrStrobe *req)
{
    const uint64_t now = xcvr_now(self);
    const uint64_t t = req->time_ns == 0u ? now : req->time_ns;
    const uint8_t mask = req->channel_mask == 0u ? 0xFFu : req->channel_mask;
    if (t > now) {
        xcvr_error(self, XCVR_ERR_BAD_PARAM, mask, 0u, now, t - now);
    } else {
        (void)xcvr_strobe(self, mask, t, now);
        xcvr_event(self, XCVR_EV_STROBE, mask, 0u, t);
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
    } else if (req->which == 2u && s->has_last_strobe) {
        r.time_ns = s->last_strobe_ns;
        r.valid = true;
    }
    (void)Transceiver_time_call_reply_send(self, &r);
}

/* rx_packets.set_length (TS-0008 setRxPacketsLength): the length of the receive packets, from
 * the next block released on rx0. A length outside 1..256 is refused: error 8 (detail 0), status
 * -1. The reply carries the length in force either way. */
static inline void xcvr_packet_length_ack(Transceiver *self, int32_t status)
{
    XcvrRxPacketAck ack;
    memset(&ack, 0, sizeof ack);
    ack.status = status;
    ack.length = Transceiver_state_of(self)->rx_packet_length;
    (void)Transceiver_rx_packets_set_length_reply_send(self, &ack);
}

static inline void xcvr_on_set_packet_length(Transceiver *self, const XcvrRxPacketLength *req)
{
    Transceiver_state *s = Transceiver_state_of(self);
    if (req->length < 1u || req->length > XCVR_BLOCK_MAX_SAMPLES) {   /* also refused by the generated check */
        xcvr_error(self, XCVR_ERR_BAD_PARAM, 0u, 0u, xcvr_now(self), 0u);
        xcvr_packet_length_ack(self, XCVR_ST_BAD_PARAM);
    } else {
        s->rx_packet_length = req->length;
        xcvr_packet_length_ack(self, XCVR_ST_OK);
    }
    xcvr_publish_counters(self);
}

/* ---- messages outside their declared field ranges ------------------------------------ */
/* The generated receive shim checks the field ranges declared in the model (channel, count,
 * direction, when, channel_mask, preset, apply, sample_rate_hz, which, length) before on_<port>;
 * a message outside them arrives here instead. It is reported as error 8 (bad parameter) and
 * every request is still answered: status -1 for create, tune and set_length (with the length in
 * force), valid false for a time query. */
static inline void xcvr_out_of_range(Transceiver *self, const char *field, uint8_t mask, uint32_t burst_id)
{
    wf_log("%s: message field '%s' outside its declared range", Transceiver_instance_id(self), field);
    xcvr_error(self, XCVR_ERR_BAD_PARAM, mask, burst_id, xcvr_now(self), 0u);
}

static inline void xcvr_on_tx_out_of_range(Transceiver *self, const XcvrSampleBlock *blk, const char *field)
{
    Transceiver_state *s = Transceiver_state_of(self);
    s->tx_discarded++;
    xcvr_out_of_range(self, field, blk->channel < 8u ? (uint8_t)(1u << blk->channel) : 0u, blk->burst_id);
    xcvr_publish_counters(self);
}

static inline void xcvr_on_create_out_of_range(Transceiver *self, const XcvrBurstReq *req, const char *field)
{
    xcvr_out_of_range(self, field, req->channel_mask, req->burst_id);
    xcvr_ack(self, true, req->burst_id, XCVR_ST_BAD_PARAM, 0u);
}

static inline void xcvr_on_tune_out_of_range(Transceiver *self, const XcvrTuneReq *req, const char *field)
{
    XcvrTuneAck ack;
    memset(&ack, 0, sizeof ack);
    ack.preset = req->preset;
    ack.status = XCVR_ST_BAD_PARAM;
    xcvr_out_of_range(self, field, req->channel_mask, 0u);
    (void)Transceiver_tuning_tune_reply_send(self, &ack);
}

static inline void xcvr_on_lock_gain_out_of_range(Transceiver *self, const XcvrGainLock *req, const char *field)
{
    xcvr_out_of_range(self, field, req->channel_mask, 0u);
}

static inline void xcvr_on_strobe_out_of_range(Transceiver *self, const XcvrStrobe *req, const char *field)
{
    xcvr_out_of_range(self, field, req->channel_mask, 0u);
}

static inline void xcvr_on_time_out_of_range(Transceiver *self, const XcvrTimeQuery *req, const char *field)
{
    XcvrTimeReply r;
    xcvr_out_of_range(self, field, 0u, 0u);
    memset(&r, 0, sizeof r);
    r.which = req->which;
    r.uncertainty_ns = Transceiver_get_time_uncertainty_ns(self);
    r.valid = false;   /* no such time */
    (void)Transceiver_time_call_reply_send(self, &r);
}

static inline void xcvr_on_set_packet_length_out_of_range(Transceiver *self, const XcvrRxPacketLength *req,
                                                          const char *field)
{
    (void)req;
    xcvr_out_of_range(self, field, 0u, 0u);
    xcvr_packet_length_ack(self, XCVR_ST_BAD_PARAM);
    xcvr_publish_counters(self);
}

#endif /* TRANSCEIVER_LOGIC_H */
