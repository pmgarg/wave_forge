/* Byte-level wrapper of the Transceiver C reference logic for the RTL differential testbench.
 *
 * The C model runs in its generated unit-test harness (no threads, captured outputs, clock
 * override). Requests arrive as wire bytes, decoded with the generated codecs, so the C model and
 * the RTL core consume exactly the same bytes; outputs leave as wire bytes, encoded with the
 * generated codecs, so they compare byte for byte with the RTL's AXI4-Stream and mailbox output.
 */
#include <string.h>

#include "Transceiver_harness.h"
#include "Transceiver_logic.h"
#include "xcvr_ref.h"

/* The harness declares the user test list; this program has none. */
void Transceiver_user_tests(void) {}

static uint64_t g_now;

static void set_clock(uint64_t ns)
{
    g_now = ns;
    Transceiver_state_of(Transceiver_harness_self())->clock_override_ns = ns;
}

int xref_runtime_init(void)
{
    return wf_runtime_init() == WF_OK ? 0 : -1;
}

int xref_init(const xref_props *p, uint64_t t0)
{
    Transceiver_harness_reset();
    if (Transceiver_harness_bring_up() != WF_OK) {
        return -1;
    }
    set_clock(t0);
    wf_status st = WF_OK;
#define CFG(name, v)                                                                               \
    if (st == WF_OK) {                                                                             \
        st = Transceiver_harness_configure_##name(v);                                              \
    }
    CFG(tx_channels, p->tx_channels)
    CFG(rx_channels, p->rx_channels)
    CFG(min_lead_time_ns, p->min_lead_time_ns)
    CFG(loopback_delay_ns, p->loopback_delay_ns)
    CFG(reset_duration_ns, p->reset_duration_ns)
    CFG(strobe_timeout_ns, p->strobe_timeout_ns)
    CFG(strobe_period_ns, p->strobe_period_ns)
    CFG(error_policy, p->error_policy)
    CFG(agc_enabled, p->agc_enabled != 0u)
    CFG(agc_target_mdbfs, p->agc_target_mdbfs)
    CFG(agc_attack_mdb, p->agc_attack_mdb)
    CFG(agc_decay_mdb, p->agc_decay_mdb)
#undef CFG
    xref_clear();
    return st == WF_OK ? 0 : -2;
}

void xref_shut_down(void)
{
    (void)Transceiver_harness_shut_down();
}

void xref_tick(uint64_t ns)
{
    set_clock(ns);
    Transceiver_harness_fire_gate(ns / 1000u);
}

int xref_command(unsigned op, const uint8_t *bytes, size_t len)
{
    union {
        XcvrBurstReq create;
        XcvrBurstStop stop;
        XcvrTuneReq tune;
        XcvrGainLock lock;
        XcvrReset reset;
        XcvrSilence silence;
        XcvrStrobe strobe;
        XcvrTimeQuery time;
        XcvrRxPacketLength pkt;
    } m;
    memset(&m, 0, sizeof m);
    switch (op) {
    case XREF_OP_CREATE:
        if (XcvrBurstReq_decode(bytes, len, &m.create) != WF_OK) return -1;
        Transceiver_harness_inject_burst_create(&m.create);
        return 0;
    case XREF_OP_STOP:
        if (XcvrBurstStop_decode(bytes, len, &m.stop) != WF_OK) return -1;
        Transceiver_harness_inject_burst_stop(&m.stop);
        return 0;
    case XREF_OP_TUNE:
        if (XcvrTuneReq_decode(bytes, len, &m.tune) != WF_OK) return -1;
        Transceiver_harness_inject_tuning_tune(&m.tune);
        return 0;
    case XREF_OP_LOCK:
        if (XcvrGainLock_decode(bytes, len, &m.lock) != WF_OK) return -1;
        Transceiver_harness_inject_tuning_lock_gain(&m.lock);
        return 0;
    case XREF_OP_RESET:
        if (XcvrReset_decode(bytes, len, &m.reset) != WF_OK) return -1;
        Transceiver_harness_inject_mgmt_reset(&m.reset);
        return 0;
    case XREF_OP_SILENCE:
        if (XcvrSilence_decode(bytes, len, &m.silence) != WF_OK) return -1;
        Transceiver_harness_inject_mgmt_silence(&m.silence);
        return 0;
    case XREF_OP_STROBE:
        if (XcvrStrobe_decode(bytes, len, &m.strobe) != WF_OK) return -1;
        Transceiver_harness_inject_mgmt_strobe(&m.strobe);
        return 0;
    case XREF_OP_TIME:
        if (XcvrTimeQuery_decode(bytes, len, &m.time) != WF_OK) return -1;
        Transceiver_harness_inject_time_call(&m.time);
        return 0;
    case XREF_OP_PKT_LEN:
        if (XcvrRxPacketLength_decode(bytes, len, &m.pkt) != WF_OK) return -1;
        Transceiver_harness_inject_rx_packets_set_length(&m.pkt);
        return 0;
    default:
        return -1;
    }
}

int xref_tx(const uint8_t *bytes, size_t len)
{
    static XcvrSampleBlock blk;   /* large: static, the harness runs in one thread */
    memset(&blk, 0, sizeof blk);
    if (XcvrSampleBlock_decode(bytes, len, &blk) != WF_OK) {
        return -1;
    }
    Transceiver_harness_inject_tx0(&blk);
    return 0;
}

uint32_t xref_count(unsigned stream)
{
    switch (stream) {
    case XREF_RX0: return Transceiver_harness_rx0_count();
    case XREF_CREATE_REPLY: return Transceiver_harness_burst_create_reply_count();
    case XREF_STOP_REPLY: return Transceiver_harness_burst_stop_reply_count();
    case XREF_TUNE_REPLY: return Transceiver_harness_tuning_tune_reply_count();
    case XREF_TIME_REPLY: return Transceiver_harness_time_call_reply_count();
    case XREF_EVENTS: return Transceiver_harness_events_count();
    case XREF_ERRORS: return Transceiver_harness_errors_count();
    case XREF_GAIN: return Transceiver_harness_gain_count();
    case XREF_PKT_LEN_REPLY: return Transceiver_harness_rx_packets_set_length_reply_count();
    default: return 0u;
    }
}

int xref_take(unsigned stream, uint32_t index, uint8_t *buf, size_t cap, size_t *len)
{
    const void *m = NULL;
    wf_status (*enc)(const void *, uint8_t *, size_t, size_t *) = NULL;
    switch (stream) {
    case XREF_RX0: m = Transceiver_harness_rx0_at(index); enc = XcvrSampleBlock_encode; break;
    case XREF_CREATE_REPLY: m = Transceiver_harness_burst_create_reply_at(index); enc = XcvrBurstAck_encode; break;
    case XREF_STOP_REPLY: m = Transceiver_harness_burst_stop_reply_at(index); enc = XcvrBurstAck_encode; break;
    case XREF_TUNE_REPLY: m = Transceiver_harness_tuning_tune_reply_at(index); enc = XcvrTuneAck_encode; break;
    case XREF_TIME_REPLY: m = Transceiver_harness_time_call_reply_at(index); enc = XcvrTimeReply_encode; break;
    case XREF_EVENTS: m = Transceiver_harness_events_at(index); enc = XcvrEvent_encode; break;
    case XREF_ERRORS: m = Transceiver_harness_errors_at(index); enc = XcvrError_encode; break;
    case XREF_GAIN: m = Transceiver_harness_gain_at(index); enc = XcvrGainReport_encode; break;
    case XREF_PKT_LEN_REPLY:
        m = Transceiver_harness_rx_packets_set_length_reply_at(index);
        enc = XcvrRxPacketAck_encode;
        break;
    default: return -1;
    }
    if (m == NULL || enc(m, buf, cap, len) != WF_OK) {
        return -1;
    }
    return 0;
}

void xref_clear(void)
{
    Transceiver_harness_rx0_clear();
    Transceiver_harness_burst_create_reply_clear();
    Transceiver_harness_burst_stop_reply_clear();
    Transceiver_harness_tuning_tune_reply_clear();
    Transceiver_harness_time_call_reply_clear();
    Transceiver_harness_events_clear();
    Transceiver_harness_errors_clear();
    Transceiver_harness_gain_clear();
    Transceiver_harness_rx_packets_set_length_reply_clear();
}

void xref_counters(xref_counters_t *c)
{
    const Transceiver *self = Transceiver_harness_self();
    c->tx_state = Transceiver_get_tx_state(self);
    c->rx_state = Transceiver_get_rx_state(self);
    c->channel_states = Transceiver_get_channel_states(self);
    c->bursts_started = Transceiver_get_bursts_started(self);
    c->bursts_done = Transceiver_get_bursts_done(self);
    c->late_requests = Transceiver_get_late_requests(self);
    c->tx_blocks = Transceiver_get_tx_blocks(self);
    c->rx_blocks = Transceiver_get_rx_blocks(self);
    c->tx_underflows = Transceiver_get_tx_underflows(self);
    c->rx_overflows = Transceiver_get_rx_overflows(self);
    c->tx_discarded = Transceiver_get_tx_discarded(self);
    c->strobes = Transceiver_get_strobes(self);
    c->strobe_timeouts = Transceiver_get_strobe_timeouts(self);
    c->policy_actions = Transceiver_get_policy_actions(self);
    c->agc_changes = Transceiver_get_agc_changes(self);
    c->rx_packet_length = Transceiver_get_rx_packet_length(self);
}

uint64_t xref_refused_outputs(void)
{
    return Transceiver_harness_rx0_refused() + Transceiver_harness_burst_create_reply_refused() +
           Transceiver_harness_burst_stop_reply_refused() + Transceiver_harness_tuning_tune_reply_refused() +
           Transceiver_harness_time_call_reply_refused() + Transceiver_harness_events_refused() +
           Transceiver_harness_errors_refused() + Transceiver_harness_gain_refused() +
           Transceiver_harness_rx_packets_set_length_reply_refused();
}

uint32_t xref_pending_packets(void)
{
    const Transceiver_state *s = Transceiver_state_of(Transceiver_harness_self());
    const uint32_t len = s->rx_packet_length;
    uint32_t n = 0u;
    for (uint32_t i = 0; i < XCVR_HOLD_BLOCKS; i++) {
        if (s->hold[i].used) {
            n += (s->hold[i].block.count + len - 1u) / len;
        }
    }
    return n;
}

uint32_t xref_capture_max(unsigned stream)
{
    return stream == XREF_RX0 ? TRANSCEIVER_HARNESS_RX0_CAPTURE_MAX : 0u;
}
