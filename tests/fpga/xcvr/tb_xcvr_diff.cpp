// Differential testbench: the RTL Transceiver core (fpga_sv) against the C reference logic.
//
// Both receive the same random request sequence as wire bytes, at the same transceiver time.
// Time is frozen while the RTL works on a request; the C model gets its service pass (the gate
// timer) at that same time, which the RTL's continuous service loop also performs. After every
// step, every output stream (rx0, the five replies, events, errors, gain reports) and every
// counter property must be identical, byte for byte. Outputs see random back-pressure and long
// stalls; the testbench also resets the core and the C model in the middle of a run.
//
// A second part checks what has no C equivalent: mailbox commands of the wrong length or with an
// unknown op, transmit packets of the wrong length, enable low; and it checks the receive packets
// (rx_packets.set_length) against values worked out here rather than against the C model.
//
// A step's rx0 messages are compared through the C harness, which keeps 64 of them: before a step
// that can release blocks, the testbench sets the packet length back to 256 when the blocks held
// would come out as more than 64 packets.
//
// Usage: tb_xcvr_diff [seed=N] [steps=N] [config=N] [-v]
//   config 0: the component's default properties; other values: random properties per seed.
//   -v: outcome histograms (error codes, event kinds, create statuses, scenarios).
//   TB_DEBUG=1 in the environment: the levels of the received blocks of a failing step.
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <algorithm>
#include <deque>
#include <random>
#include <string>
#include <vector>

#include "VTransceiver_core.h"
#include "verilated.h"
#include "xcvr_ref.h"

using Bytes = std::vector<uint8_t>;

static const char *kStreamName[XREF_STREAMS] = {"rx0", "create_reply", "stop_reply", "tune_reply",
                                                "time_reply", "events", "errors", "gain", "pkt_len_reply"};
static const size_t kMsgBytes[XREF_STREAMS] = {1052, 16, 16, 34, 14, 16, 19, 14, 8};
static const size_t kReqBytes[XREF_OPS] = {29, 8, 32, 2, 1, 1, 9, 1, 4};
static const char *kOpName[XREF_OPS] = {"create", "stop", "tune", "lock_gain", "reset", "silence", "strobe", "time",
                                        "set_length"};

static VTransceiver_core *top;
static std::mt19937_64 rng;
static uint64_t cycles = 0, T = 0;
static uint64_t failures = 0;
static std::deque<Bytes> rtl_out[XREF_STREAMS];
static uint64_t compared[XREF_STREAMS];
static uint64_t err_hist[16], ev_hist[16], ack_hist[16];
static uint64_t len_hist[4];           // set_length: refused, 1..63, 64..255, 256
static uint64_t rx0_hist[2];           // rx0 messages: the last packet of a block, an earlier one
static int32_t last_create_status = 1;
static int32_t st_of(const std::vector<uint8_t> &b, size_t at);
static uint64_t passes = 0;            // RTL engine pass boundaries (status bit 0 low)
static bool activity = false;          // an output handshake since the last pass boundary
static std::deque<std::string> history;
static uint32_t ready_pct = 100;       // percent of cycles a consumer is ready
static uint64_t stats_steps = 0, stats_stalls = 0, stats_resets = 0;

static uint64_t urand(uint64_t lo, uint64_t hi) { return lo + rng() % (hi - lo + 1); }
static bool chance(unsigned pct) { return rng() % 100 < pct; }

static void note(const std::string &s)
{
    history.push_back(s);
    if (history.size() > 40) history.pop_front();
}

static void fail(const char *what)
{
    failures++;
    if (failures <= 3) {
        std::fprintf(stderr, "FAIL at T=%" PRIu64 " cycle %" PRIu64 ": %s\n  recent steps:\n", T, cycles, what);
        for (const auto &h : history) std::fprintf(stderr, "    %s\n", h.c_str());
    }
}

static std::string hex(const Bytes &b, size_t max = 40)
{
    std::string s;
    char t[4];
    for (size_t i = 0; i < b.size() && i < max; i++) {
        std::snprintf(t, sizeof t, "%02x", b[i]);
        s += t;
    }
    if (b.size() > max) s += "...";
    return s;
}

// ---- little-endian packing ---------------------------------------------------------------------
struct Packer {
    Bytes b;
    Packer &u8(uint64_t v) { b.push_back((uint8_t)v); return *this; }
    Packer &u16(uint64_t v) { for (int i = 0; i < 2; i++) b.push_back((uint8_t)(v >> (8 * i))); return *this; }
    Packer &u32(uint64_t v) { for (int i = 0; i < 4; i++) b.push_back((uint8_t)(v >> (8 * i))); return *this; }
    Packer &u64(uint64_t v) { for (int i = 0; i < 8; i++) b.push_back((uint8_t)(v >> (8 * i))); return *this; }
};

// ---- stream collectors -----------------------------------------------------------------------------
struct Collector {
    unsigned stream;
    Bytes cur;
    void beat(uint32_t data, uint32_t keep, bool last)
    {
        bool gap = false;
        for (int i = 0; i < 4; i++) {
            if (keep & (1u << i)) {
                if (gap) fail("tkeep with a hole");
                cur.push_back((uint8_t)(data >> (8 * i)));
            } else {
                gap = true;
            }
        }
        if (!last && keep != 0xF) fail("partial beat before tlast");
        if (last) {
            if (cur.size() != kMsgBytes[stream]) {
                char m[96];
                std::snprintf(m, sizeof m, "%s: packet of %zu bytes", kStreamName[stream], cur.size());
                fail(m);
            }
            rtl_out[stream].push_back(cur);
            cur.clear();
        }
    }
};
static Collector col_rx0{XREF_RX0, {}}, col_ev{XREF_EVENTS, {}}, col_er{XREF_ERRORS, {}}, col_gn{XREF_GAIN, {}};

// ---- clocking ------------------------------------------------------------------------------------
static bool force_stall = false;

static void cycle()
{
    // consumer readiness for this cycle
    const bool stall = force_stall;
    top->m_rx0_tready = !stall && chance(ready_pct);
    top->m_events_tready = !stall && chance(ready_pct);
    top->m_errors_tready = !stall && chance(ready_pct);
    top->m_gain_tready = !stall && chance(ready_pct);
    top->rep_ready = !stall && chance(ready_pct);
    top->time_ns = T;
    top->clk = 0;
    top->eval();
    if (top->m_rx0_tvalid && top->m_rx0_tready) {
        col_rx0.beat(top->m_rx0_tdata, top->m_rx0_tkeep, top->m_rx0_tlast);
        activity = true;
    }
    if (top->m_events_tvalid && top->m_events_tready) {
        col_ev.beat(top->m_events_tdata, top->m_events_tkeep, top->m_events_tlast);
        activity = true;
    }
    if (top->m_errors_tvalid && top->m_errors_tready) {
        col_er.beat(top->m_errors_tdata, top->m_errors_tkeep, top->m_errors_tlast);
        activity = true;
    }
    if (top->m_gain_tvalid && top->m_gain_tready) {
        col_gn.beat(top->m_gain_tdata, top->m_gain_tkeep, top->m_gain_tlast);
        activity = true;
    }
    if (top->rep_valid && top->rep_ready) {
        static const unsigned map[5] = {XREF_CREATE_REPLY, XREF_STOP_REPLY, XREF_TUNE_REPLY, XREF_TIME_REPLY,
                                        XREF_PKT_LEN_REPLY};
        if (top->rep_op > 4) {
            fail("reply with an unknown op");
        } else {
            const unsigned s = map[top->rep_op];
            if (top->rep_len != kMsgBytes[s]) fail("reply length");
            Bytes b(kMsgBytes[s]);
            for (size_t i = 0; i < b.size(); i++) b[i] = (uint8_t)(top->rep_data[i / 4] >> (8 * (i % 4)));
            rtl_out[s].push_back(b);
        }
        activity = true;
    }
    top->clk = 1;
    top->eval();
    cycles++;
    if ((top->status & 1u) == 0u) {
        passes++;
    }
}

static bool outputs_pending()
{
    return top->m_rx0_tvalid || top->m_events_tvalid || top->m_errors_tvalid || top->m_gain_tvalid || top->rep_valid;
}

// Run until the RTL is quiescent at the frozen time: several complete engine passes with no output
// handshake, nothing waiting on an output, no command or block in hand.
static void settle()
{
    const uint64_t start = cycles;
    if (chance(4)) {   // a long stall of every consumer: queues fill, the engine must wait
        force_stall = true;
        const uint64_t n = urand(2000, 30000);
        for (uint64_t i = 0; i < n; i++) cycle();
        force_stall = false;
        stats_stalls++;
    }
    unsigned quiet = 0;
    uint64_t last_pass = passes;
    activity = false;
    while (quiet < 4) {
        cycle();
        if (passes != last_pass) {
            last_pass = passes;
            const bool busy = (top->status & 0xEu) != 0u;   // busy_cmd, block waiting, rx0 egress
            quiet = (!activity && !busy && !outputs_pending()) ? quiet + 1 : 0;
            activity = false;
        }
        if (cycles - start > 4000000) {
            fail("the core does not settle");
            return;
        }
    }
}

// ---- requests ---------------------------------------------------------------------------------------
static void rtl_command(unsigned op, const Bytes &b, int len_override = -1)
{
    for (int w = 0; w < 9; w++) top->cmd_args[w] = 0;
    for (size_t i = 0; i < b.size() && i < 36; i++) top->cmd_args[i / 4] |= (uint32_t)b[i] << (8 * (i % 4));
    top->cmd_op = op;
    top->cmd_len = len_override >= 0 ? (uint16_t)len_override : (uint16_t)b.size();
    top->cmd_valid = 1;
    uint64_t guard = 0;
    for (;;) {
        top->clk = 0;
        top->eval();
        const bool fire = top->cmd_ready;
        cycle();
        if (fire) break;
        if (++guard > 2000000) {
            fail("command never accepted");
            break;
        }
    }
    top->cmd_valid = 0;
    for (int w = 0; w < 9; w++) top->cmd_args[w] = (uint32_t)rng();   // the bridge may change them now
    top->cmd_op = (uint8_t)rng();
    top->cmd_len = (uint16_t)rng();
}

static void rtl_packet(const Bytes &b, size_t beats_override = 0)
{
    const size_t words = (b.size() + 3) / 4;
    const size_t n = beats_override ? beats_override : words;
    for (size_t w = 0; w < n; w++) {
        uint32_t d = 0;
        for (int i = 0; i < 4; i++) {
            const size_t k = 4 * w + i;
            d |= (uint32_t)(k < b.size() ? b[k] : (uint8_t)rng()) << (8 * i);
        }
        while (chance(15)) {   // the source is not always valid
            top->s_tx0_tvalid = 0;
            top->s_tx0_tdata = (uint32_t)rng();
            cycle();
        }
        top->s_tx0_tdata = d;
        top->s_tx0_tkeep = 0xF;
        top->s_tx0_tlast = w + 1 == n;
        top->s_tx0_tvalid = 1;
        uint64_t guard = 0;
        for (;;) {
            top->clk = 0;
            top->eval();
            const bool fire = top->s_tx0_tready;
            cycle();
            if (fire) break;
            if (++guard > 4000000) {
                fail("tx0 beat never accepted");
                return;
            }
        }
    }
    top->s_tx0_tvalid = 0;
    top->s_tx0_tlast = 0;
}

// ---- comparison ------------------------------------------------------------------------------------
static void compare(const char *what)
{
    static uint8_t buf[2048];
    std::deque<Bytes> step_rx0 = rtl_out[XREF_RX0];
    for (unsigned s = 0; s < XREF_STREAMS; s++) {
        const uint32_t n = xref_count(s);
        std::deque<Bytes> ref;
        for (uint32_t i = 0; i < n; i++) {
            size_t len = 0;
            if (xref_take(s, i, buf, sizeof buf, &len) != 0) {
                fail("the C model output does not encode");
                continue;
            }
            ref.emplace_back(buf, buf + len);
        }
        if (ref.size() != rtl_out[s].size()) {
            std::string m = std::string(kStreamName[s]) + " after " + what + ": C model " + std::to_string(ref.size()) +
                            " message(s), RTL " + std::to_string(rtl_out[s].size());
            for (size_t i = 0; i < ref.size() && i < 12; i++) m += "\n      C:   " + hex(ref[i]);
            for (size_t i = 0; i < rtl_out[s].size() && i < 12; i++) m += "\n      RTL: " + hex(rtl_out[s][i]);
            if (getenv("TB_DEBUG")) {
                for (const Bytes &b : step_rx0) {
                    int cnt = b[26] | b[27] << 8, peak = 0;
                    for (int i = 0; i < 2 * (cnt > 256 ? 256 : cnt); i++) {
                        int v = (int16_t)(b[28 + 2 * i] | b[29 + 2 * i] << 8);
                        peak = std::max(peak, v < 0 ? -v : v);
                    }
                    m += "\n      rx0 ch " + std::to_string(b[0]) + " count " + std::to_string(cnt) + " peak " + std::to_string(peak) + " at " + hex(Bytes(b.begin() + 18, b.begin() + 26));
                }
            }
            fail(m.c_str());
        } else {
            for (size_t i = 0; i < ref.size(); i++) {
                if (ref[i] != rtl_out[s][i]) {
                    char m[640];
                    std::snprintf(m, sizeof m, "%s #%zu after %s differs\n      C:   %s\n      RTL: %s", kStreamName[s], i,
                                  what, hex(ref[i], 64).c_str(), hex(rtl_out[s][i], 64).c_str());
                    if (s == XREF_RX0) {   // show where
                        for (size_t k = 0; k < ref[i].size(); k++) {
                            if (ref[i][k] != rtl_out[s][i][k]) {
                                std::snprintf(m + std::strlen(m), sizeof m - std::strlen(m), " (first at byte %zu)", k);
                                break;
                            }
                        }
                    }
                    fail(m);
                    break;
                }
            }
        }
        compared[s] += ref.size();
        for (const Bytes &b : ref) {
            if (s == XREF_ERRORS) err_hist[b[0] < 16 ? b[0] : 15]++;
            if (s == XREF_EVENTS) ev_hist[b[0] < 16 ? b[0] : 15]++;
            if (s == XREF_RX0) rx0_hist[(b[1] & 8) ? 0 : 1]++;
            if (s == XREF_PKT_LEN_REPLY) {
                const uint32_t len = (uint32_t)st_of(b, 4);
                len_hist[st_of(b, 0) != 0 ? 0 : len < 64 ? 1 : len < 256 ? 2 : 3]++;
            }
            if (s == XREF_CREATE_REPLY) {
                ack_hist[(uint8_t)-st_of(b, 4) & 15]++;
                last_create_status = st_of(b, 4);
            }
        }
        rtl_out[s].clear();
    }
    xref_clear();
    xref_counters_t c;
    xref_counters(&c);
    const uint32_t r[16] = {top->prop_tx_state, top->prop_rx_state, top->prop_channel_states, top->prop_bursts_started,
                            top->prop_bursts_done, top->prop_late_requests, top->prop_tx_blocks, top->prop_rx_blocks,
                            top->prop_tx_underflows, top->prop_rx_overflows, top->prop_tx_discarded, top->prop_strobes,
                            top->prop_strobe_timeouts, top->prop_policy_actions, top->prop_agc_changes,
                            top->prop_rx_packet_length};
    const uint32_t e[16] = {c.tx_state, c.rx_state, c.channel_states, c.bursts_started, c.bursts_done,
                            c.late_requests, c.tx_blocks, c.rx_blocks, c.tx_underflows, c.rx_overflows,
                            c.tx_discarded, c.strobes, c.strobe_timeouts, c.policy_actions, c.agc_changes,
                            c.rx_packet_length};
    static const char *names[16] = {"tx_state", "rx_state", "channel_states", "bursts_started", "bursts_done",
                                    "late_requests", "tx_blocks", "rx_blocks", "tx_underflows", "rx_overflows",
                                    "tx_discarded", "strobes", "strobe_timeouts", "policy_actions", "agc_changes",
                                    "rx_packet_length"};
    for (int i = 0; i < 16; i++) {
        if (r[i] != e[i]) {
            char m[160];
            std::snprintf(m, sizeof m, "property %s after %s: C model %u, RTL %u", names[i], what, e[i], r[i]);
            fail(m);
        }
    }
    if (xref_refused_outputs() != 0) fail("the C model was refused an output");
}

// ---- configuration -----------------------------------------------------------------------------------
static xref_props props;

static void apply_props()
{
    top->prop_tx_channels = props.tx_channels;
    top->prop_rx_channels = props.rx_channels;
    top->prop_min_lead_time_ns = props.min_lead_time_ns;
    top->prop_loopback_delay_ns = props.loopback_delay_ns;
    top->prop_reset_duration_ns = props.reset_duration_ns;
    top->prop_strobe_timeout_ns = props.strobe_timeout_ns;
    top->prop_strobe_period_ns = props.strobe_period_ns;
    top->prop_error_policy = props.error_policy;
    top->prop_agc_enabled = props.agc_enabled;
    top->prop_agc_target_mdbfs = (uint32_t)props.agc_target_mdbfs;
    top->prop_agc_attack_mdb = props.agc_attack_mdb;
    top->prop_agc_decay_mdb = props.agc_decay_mdb;
}

static void choose_props(unsigned config)
{
    // config 0: the component defaults; others: random.
    props = xref_props{1, 1, 1000000, 20000, 10000, 100000000, 0, 0, 0, -12000, 3000, 500};
    if (config == 0) return;
    props.tx_channels = (uint8_t)urand(1, 4);
    props.rx_channels = (uint8_t)urand(1, 4);
    static const uint32_t lead[] = {0, 1000, 100000, 1000000};
    static const uint32_t loop[] = {0, 20000, 1000000, 3000000};
    static const uint32_t rst[] = {0, 10000, 2000000};
    static const uint32_t sto[] = {1000000, 5000000, 100000000};
    static const uint32_t sper[] = {0, 0, 1000000, 5000000};
    props.min_lead_time_ns = lead[rng() % 4];
    props.loopback_delay_ns = loop[rng() % 4];
    props.reset_duration_ns = rst[rng() % 3];
    props.strobe_timeout_ns = sto[rng() % 3];
    props.strobe_period_ns = sper[rng() % 4];
    props.error_policy = (uint32_t)rng() & 0x3FFFFFu;   // the declared range: 22 bits
    props.agc_enabled = chance(60);
    props.agc_target_mdbfs = -(int32_t)urand(0, 40000);
    props.agc_attack_mdb = (uint32_t)urand(0, 10000);
    props.agc_decay_mdb = (uint32_t)urand(0, 3000);
}

static void reset_both()
{
    top->rst_n = 0;
    top->enable = 0;
    top->cmd_valid = 0;
    top->s_tx0_tvalid = 0;
    for (int i = 0; i < 4; i++) cycle();
    top->rst_n = 1;
    apply_props();
    cycle();
    top->enable = 1;
    for (auto &q : rtl_out) q.clear();
    col_rx0.cur.clear();
    col_ev.cur.clear();
    col_er.cur.clear();
    col_gn.cur.clear();
    xref_shut_down();
    if (xref_init(&props, T) != 0) {
        fail("the C model does not come up");
    }
    xref_tick(T);
    settle();
    compare("reset");
}

// ---- random requests --------------------------------------------------------------------------------
struct Known {
    uint32_t id;
    uint8_t dir;
    uint32_t len;
    uint32_t next_seq;
};
static std::vector<Known> known;   // bursts the C model accepted (recent first out)
static Known pending_create;

static uint8_t pick_mask(uint8_t n)
{
    const uint8_t all = (uint8_t)((1u << n) - 1u);
    if (chance(70)) return (uint8_t)(1u << (rng() % n));
    if (chance(70)) return (uint8_t)(urand(1, 15) & all ? urand(1, 15) & all : 1);
    if (chance(50)) return (uint8_t)urand(0, 15);
    return (uint8_t)urand(16, 255);   // outside the declared range
}

static Bytes gen_create()
{
    const uint32_t id = (uint32_t)urand(1, 24);
    uint8_t dir = chance(55) ? 0 : 1;
    if (chance(3)) dir = (uint8_t)urand(2, 255);
    const uint8_t mask = pick_mask(dir == 1 ? props.rx_channels : props.tx_channels);
    uint8_t when = (uint8_t)(rng() % 4);
    if (chance(3)) when = (uint8_t)urand(4, 255);
    uint64_t start = T + urand(0, 30000000);
    if (chance(15)) start = T - urand(0, 2000000);
    if (chance(10)) start = T + props.min_lead_time_ns;   // the boundary
    const uint64_t delay = chance(30) ? 0 : urand(0, 3000000);
    uint32_t len = 0;
    const unsigned k = rng() % 10;
    if (k < 5) len = 256u * (uint32_t)urand(1, 8);
    else if (k < 8) len = (uint32_t)urand(1, 3000);
    uint16_t preset = 65535;
    if (chance(25)) preset = (uint16_t)urand(0, 7);
    if (chance(4)) preset = (uint16_t)urand(8, 65534);
    pending_create = Known{id, dir, len, 0};
    return Packer().u32(id).u8(dir).u8(mask).u8(when).u64(start).u64(delay).u32(len).u16(preset).b;
}

static Bytes gen_stop()
{
    const uint32_t id = !known.empty() && chance(85) ? known[rng() % known.size()].id : (uint32_t)urand(1, 40);
    const uint32_t after = chance(50) ? 0 : (uint32_t)urand(1, 2500);
    return Packer().u32(id).u32(after).b;
}

static Bytes gen_tune()
{
    uint16_t preset = (uint16_t)urand(0, 7);
    if (chance(4)) preset = (uint16_t)urand(8, 65535);
    const uint8_t mask = pick_mask(props.tx_channels > props.rx_channels ? props.tx_channels : props.rx_channels);
    uint8_t apply = (uint8_t)(rng() % 3);
    if (chance(3)) apply = (uint8_t)urand(3, 255);
    uint64_t carrier = urand(70000000, 6000000000ull);
    if (chance(5)) carrier = urand(0, 69999999);
    if (chance(5)) carrier = urand(6000000001ull, 9000000000ull);
    if (chance(5)) carrier = chance(50) ? 70000000 : 6000000000ull;
    if (chance(3)) carrier = 5999999700ull;   // rounds above the maximum
    int32_t gain = (int32_t)urand(0, 90000) - 10000;
    if (chance(5)) gain = chance(50) ? INT32_MIN + (int32_t)urand(0, 1000) : INT32_MAX - (int32_t)urand(0, 1000);
    static const uint32_t rates[] = {1000000, 2000000, 500000, 61440000, 0, 70000000, 3000000, 1234567, 1, 999999937};
    const uint32_t rate = rates[rng() % 10];
    const uint32_t bw = (uint32_t)(chance(10) ? rng() : urand(0, 60000000));
    uint64_t at = T + urand(0, 8000000);
    if (chance(20)) at = T - urand(0, 1000000);
    if (chance(5)) at = T;
    return Packer().u16(preset).u8(mask).u8(apply).u64(carrier).u32((uint32_t)gain).u32(rate).u32(bw).u64(at).b;
}

static Bytes gen_lock() { return Packer().u8(chance(90) ? urand(0, 15) : urand(16, 255)).u8(rng() & 1).b; }
static Bytes gen_reset() { return Packer().u8(rng()).b; }
static Bytes gen_silence() { return Packer().u8(chance(30) ? 1 : 0).b; }

static Bytes gen_strobe()
{
    const uint8_t mask = chance(90) ? (uint8_t)urand(0, 15) : (uint8_t)urand(16, 255);
    uint64_t t = 0;
    const unsigned k = rng() % 10;
    if (k >= 5 && k < 9) t = T - urand(0, 3000000);
    if (k == 9) t = T + urand(1, 1000);
    return Packer().u8(mask).u64(t).b;
}

static Bytes gen_time() { return Packer().u8(chance(92) ? urand(0, 2) : urand(3, 255)).b; }

static Bytes gen_set_length()
{
    static const uint32_t edges[] = {1, 2, 4, 64, 100, 127, 128, 255, 256};
    static const uint32_t refused[] = {0, 257, 0xFFFFFFFFu};
    const unsigned k = rng() % 100;
    uint32_t len;
    if (k < 40) len = edges[rng() % 9];
    else if (k < 88) len = (uint32_t)urand(1, 256);
    else if (k < 96) len = refused[rng() % 3];
    else len = (uint32_t)urand(258, 0xFFFFFFFEu);   // outside the declared range
    return Packer().u32(len).b;
}

static Bytes gen_block()
{
    Known *k = nullptr;
    if (!known.empty() && chance(90)) {
        std::vector<Known *> tx;
        for (auto &x : known)
            if (x.dir == 0) tx.push_back(&x);
        if (!tx.empty()) k = tx[rng() % tx.size()];
    }
    const uint32_t id = k ? k->id : (uint32_t)urand(1, 40);
    uint32_t seq = k ? k->next_seq++ : (uint32_t)urand(0, 8);
    if (k && k->len != 0 && (uint64_t)seq * 256u >= k->len && chance(80)) seq = k->next_seq = 0;   // wrap: duplicates are fine
    uint8_t ch = chance(80) ? 0 : (uint8_t)urand(0, props.tx_channels - 1);
    if (chance(3)) ch = (uint8_t)urand(4, 255);
    uint16_t count = 256;
    if (chance(20)) count = (uint16_t)urand(1, 256);
    if (chance(3)) count = chance(50) ? 0 : (uint16_t)urand(257, 65535);
    uint64_t first = (uint64_t)seq * 256u;
    if (chance(3)) first = urand(0, 1ull << 33);
    Packer p;
    p.u8(ch).u8(rng() & 0xFF).u32(id).u32(seq).u64(first).u64(rng()).u16(count);
    const unsigned amp_k = rng() % 6;
    const int amp = amp_k == 0 ? 0 : amp_k == 1 ? 1 : amp_k == 2 ? 300 : amp_k == 3 ? 5000 : amp_k == 4 ? 20000 : 32767;
    for (int i = 0; i < 512; i++) {
        int v = amp == 0 ? 0 : (int)(rng() % (2 * (uint64_t)amp + 1)) - amp;
        if (chance(1)) v = chance(50) ? -32768 : 32767;
        p.u16((uint16_t)(int16_t)v);
    }
    return p.b;
}

static void step_command(unsigned op, const Bytes &b)
{
    char h[160];
    std::snprintf(h, sizeof h, "T=%" PRIu64 " %s %s", T, kOpName[op], hex(b, 36).c_str());
    note(h);
    rtl_command(op, b);
    if (xref_command(op, b.data(), b.size()) != 0) fail("the C model cannot decode the request");
    xref_tick(T);
    settle();
    last_create_status = 1;
    compare(kOpName[op]);
    if (op == XREF_OP_CREATE && last_create_status == 0) {
        known.push_back(pending_create);
        if (known.size() > 12) known.erase(known.begin());
    }
}

// Keep the rx0 messages of the next step within the C harness's capture: when the blocks held
// (plus `extra` packets) would come out as more packets than it keeps, set the length to 256 first
// (a full block is then one packet, and the hold queue has 32 places).
static void guard_packets(uint32_t extra)
{
    if (xref_pending_packets() + extra <= xref_capture_max(XREF_RX0)) return;
    step_command(XREF_OP_PKT_LEN, Packer().u32(256).b);
}

static void step_block(const Bytes &b)
{
    const uint32_t count = (uint32_t)(b[26] | b[27] << 8), len = top->prop_rx_packet_length;
    guard_packets(count >= 1 && count <= 256 && len != 0 ? (count + len - 1) / len : 0);
    char h[160];
    std::snprintf(h, sizeof h, "T=%" PRIu64 " tx0 %s", T, hex(b, 28).c_str());
    note(h);
    rtl_packet(b);
    if (xref_tx(b.data(), b.size()) != 0) fail("the C model cannot decode the block");
    xref_tick(T);
    settle();
    compare("tx0");
}

static void step_advance(uint64_t dt)
{
    guard_packets(0);
    T += dt;
    char h[64];
    std::snprintf(h, sizeof h, "T=%" PRIu64 " time +%" PRIu64, T, dt);
    note(h);
    xref_tick(T);
    settle();
    compare("time");
}

static void step_time()
{
    const unsigned k = rng() % 100;
    uint64_t dt;
    if (k < 35) dt = urand(0, 50000);
    else if (k < 75) dt = urand(0, 1000000);
    else if (k < 97) dt = urand(0, 20000000);
    else dt = urand(0, 300000000);
    step_advance(dt);
}

// Scenarios that random requests rarely reach: a full hold queue (error 3 and its policy), a
// full burst table and a full pending-tuning table (status -7).
static uint32_t scen_id = 1000;
static uint64_t stats_scen[3];

static void scenario_flood()
{
    const uint32_t id = scen_id++;
    const uint8_t mask = 1;
    step_command(XREF_OP_SILENCE, Packer().u8(0).b);
    step_command(XREF_OP_CREATE, Packer().u32(id).u8(0).u8(mask).u8(2).u64(T + 60000000).u64(0).u32(0).u16(65535).b);
    if (last_create_status != 0) return;
    known.push_back(Known{id, 0, 0, 0});
    Known &k = known.back();
    const unsigned n = (unsigned)urand(30, 40);
    for (unsigned j = 0; j < n && failures == 0; j++) {
        Bytes b = gen_block();
        // this burst, channel 0, the next sequence number, a full block
        b[0] = 0;
        for (int i = 0; i < 4; i++) b[2 + i] = (uint8_t)(id >> (8 * i));
        const uint32_t seq = k.next_seq++;
        for (int i = 0; i < 4; i++) b[6 + i] = (uint8_t)(seq >> (8 * i));
        const uint64_t first = (uint64_t)seq * 256u;
        for (int i = 0; i < 8; i++) b[10 + i] = (uint8_t)(first >> (8 * i));
        b[26] = 0;
        b[27] = 1;
        step_block(b);
    }
    stats_scen[0]++;
}

static void scenario_full_tables()
{
    const uint8_t dir = chance(50) ? 0 : 1;
    if (dir == 0) step_command(XREF_OP_SILENCE, Packer().u8(0).b);
    const uint64_t base = T + 20000000;
    for (unsigned j = 0; j < 18 && failures == 0; j++) {
        step_command(XREF_OP_CREATE, Packer().u32(scen_id++).u8(dir).u8(1).u8(2).u64(base + j * 1000000ull).u64(0)
                                         .u32(256).u16(65535).b);
    }
    for (unsigned j = 0; j < 6 && failures == 0; j++) {
        step_command(XREF_OP_TUNE, Packer().u16(j % 8).u8(1).u8(1).u64(900000000ull + j * 1000).u32(10000)
                                       .u32(1000000).u32(200000).u64(T + 5000000 + j).b);
    }
    stats_scen[1]++;
}

// Receive packets: a transmit burst whose few blocks come back split at a length set just before,
// under the step's back-pressure.
static void scenario_packets()
{
    static const uint32_t lens[] = {17, 32, 64, 100, 128, 255};
    const uint32_t id = scen_id++;
    step_command(XREF_OP_SILENCE, Packer().u8(0).b);
    step_command(XREF_OP_CREATE, Packer().u32(id).u8(0).u8(1).u8(2).u64(T + props.min_lead_time_ns + 2000000).u64(0)
                                     .u32(0).u16(65535).b);
    if (last_create_status != 0) return;
    known.push_back(Known{id, 0, 0, 0});
    step_command(XREF_OP_PKT_LEN, Packer().u32(lens[rng() % 6]).b);
    const unsigned n = (unsigned)urand(1, 4);
    for (unsigned j = 0; j < n && failures == 0; j++) {
        Bytes b = gen_block();
        const uint16_t count = chance(70) ? 256 : (uint16_t)urand(1, 256);
        b[0] = 0;
        for (int i = 0; i < 4; i++) b[2 + i] = (uint8_t)(id >> (8 * i));
        for (int i = 0; i < 4; i++) b[6 + i] = (uint8_t)(j >> (8 * i));
        for (int i = 0; i < 8; i++) b[10 + i] = (uint8_t)(((uint64_t)j * 256u) >> (8 * i));
        b[26] = (uint8_t)count;
        b[27] = (uint8_t)(count >> 8);
        step_block(b);
    }
    step_advance(urand(5000000, 40000000));
    stats_scen[2]++;
}

static void differential(unsigned steps, unsigned config)
{
    choose_props(config);
    T = 1000000000ull + urand(0, 1000000000ull);
    known.clear();
    reset_both();
    const unsigned reset_at = (unsigned)urand(steps / 3, 2 * steps / 3);
    for (unsigned i = 0; i < steps && failures == 0; i++) {
        stats_steps++;
        ready_pct = chance(50) ? 100 : (uint32_t)urand(20, 95);
        if (i == reset_at) {
            note("reset");
            reset_both();
            stats_resets++;
            continue;
        }
        const unsigned k = rng() % 100;
        if (k < 22) step_command(XREF_OP_CREATE, gen_create());
        else if (k < 27) step_command(XREF_OP_STOP, gen_stop());
        else if (k < 33) step_command(XREF_OP_TUNE, gen_tune());
        else if (k < 35) step_command(XREF_OP_LOCK, gen_lock());
        else if (k < 36) step_command(XREF_OP_RESET, gen_reset());
        else if (k < 37) step_command(XREF_OP_SILENCE, gen_silence());
        else if (k < 38) {
            const unsigned which = rng() % 3;
            if (which == 0) scenario_flood();
            else if (which == 1) scenario_full_tables();
            else scenario_packets();
        }
        else if (k < 41) step_command(XREF_OP_STROBE, gen_strobe());
        else if (k < 43) step_command(XREF_OP_TIME, gen_time());
        else if (k < 45) step_command(XREF_OP_PKT_LEN, gen_set_length());
        else if (k < 70) step_block(gen_block());
        else if (k < 74) {   // a run of blocks: fills the hold queue
            const unsigned n = (unsigned)urand(4, 40);
            for (unsigned j = 0; j < n && failures == 0; j++) step_block(gen_block());
        } else step_time();
    }
}

// ---- RTL-only checks ---------------------------------------------------------------------------------
static void expect_counts(const char *what, size_t replies, size_t errors, size_t others)
{
    size_t rep = 0, oth = 0;
    for (unsigned s = XREF_CREATE_REPLY; s <= XREF_TIME_REPLY; s++) rep += rtl_out[s].size();
    rep += rtl_out[XREF_PKT_LEN_REPLY].size();
    oth = rtl_out[XREF_RX0].size() + rtl_out[XREF_EVENTS].size() + rtl_out[XREF_GAIN].size();
    if (rep != replies || rtl_out[XREF_ERRORS].size() != errors || oth != others) {
        char m[200];
        std::snprintf(m, sizeof m, "%s: %zu replies, %zu errors, %zu others (want %zu, %zu, %zu)", what, rep,
                      rtl_out[XREF_ERRORS].size(), oth, replies, errors, others);
        fail(m);
    }
}

static uint16_t err_code(const Bytes &b) { return (uint16_t)(b[0] | b[1] << 8); }
static uint32_t err_detail(const Bytes &b) { return b[15] | b[16] << 8 | b[17] << 16 | (uint32_t)b[18] << 24; }
static uint64_t u64_of(const Bytes &b, size_t at)
{
    uint64_t v = 0;
    for (int i = 7; i >= 0; i--) v = v << 8 | b[at + i];
    return v;
}
static int32_t st_of(const std::vector<uint8_t> &b, size_t at) { return (int32_t)(b[at] | b[at + 1] << 8 | b[at + 2] << 16 | (uint32_t)b[at + 3] << 24); }

static void directed()
{
    choose_props(0);
    T = 5000000000ull;
    reset_both();
    ready_pct = 100;
    uint32_t bad = 0;
    // commands of the wrong length: error 8 with the length as detail; create, stop, tune, the
    // time query and set_length are still answered (status -1, valid false)
    for (unsigned op = 0; op < XREF_OPS; op++) {
        std::vector<size_t> lens = {0, kReqBytes[op] + 1, 36};
        if (kReqBytes[op] > 1) lens.push_back(kReqBytes[op] - 1);
        for (size_t li = 0; li < lens.size(); li++) {
            Bytes b(36, 0x5A);
            rtl_command(op, b, (int)lens[li]);
            settle();
            bad++;
            const bool answered = op == 0 || op == 1 || op == 2 || op == 7 || op == XREF_OP_PKT_LEN;
            char what[64];
            std::snprintf(what, sizeof what, "%s with %zu bytes", kOpName[op], lens[li]);
            expect_counts(what, answered ? 1 : 0, 1, 0);
            if (!rtl_out[XREF_ERRORS].empty()) {
                const Bytes &e = rtl_out[XREF_ERRORS].back();
                if (err_code(e) != 8 || err_detail(e) != lens[li]) fail(what);
            }
            if (op <= 1 && !rtl_out[op == 0 ? XREF_CREATE_REPLY : XREF_STOP_REPLY].empty() &&
                st_of(rtl_out[op == 0 ? XREF_CREATE_REPLY : XREF_STOP_REPLY].back(), 4) != -1)
                fail("bad length: ack status");
            if (op == 2 && !rtl_out[XREF_TUNE_REPLY].empty() && st_of(rtl_out[XREF_TUNE_REPLY].back(), 2) != -1)
                fail("bad length: tune ack status");
            if (op == 7 && !rtl_out[XREF_TIME_REPLY].empty() && rtl_out[XREF_TIME_REPLY].back()[13] != 0)
                fail("bad length: time reply valid");
            if (op == XREF_OP_PKT_LEN && !rtl_out[XREF_PKT_LEN_REPLY].empty() &&
                (st_of(rtl_out[XREF_PKT_LEN_REPLY].back(), 0) != -1 || st_of(rtl_out[XREF_PKT_LEN_REPLY].back(), 4) != 256))
                fail("bad length: set_length ack (status -1, the length in force)");
            for (auto &q : rtl_out) q.clear();
            if ((top->status >> 16) != bad) fail("bad command count in status[31:16]");
        }
    }
    // unknown ops: counted, nothing answered, nothing reported
    for (unsigned op : {9u, 10u, 77u, 255u}) {
        rtl_command(op, Bytes(4, 1));
        settle();
        bad++;
        expect_counts("unknown op", 0, 0, 0);
        if ((top->status >> 16) != bad) fail("unknown op count in status[31:16]");
    }
    // the core still answers
    rtl_command(XREF_OP_TIME, Bytes{0});
    settle();
    if (rtl_out[XREF_TIME_REPLY].size() != 1 || rtl_out[XREF_TIME_REPLY][0][13] != 1) fail("time query after bad commands");
    for (auto &q : rtl_out) q.clear();

    // transmit packets of the wrong length: discarded as bad blocks (error 8)
    const uint64_t start7 = T + 50000000;
    Bytes create = Packer().u32(7).u8(0).u8(1).u8(2).u64(start7).u64(0).u32(0).u16(65535).b;
    rtl_command(XREF_OP_CREATE, create);
    settle();
    if (rtl_out[XREF_CREATE_REPLY].size() != 1 || st_of(rtl_out[XREF_CREATE_REPLY][0], 4) != 0) fail("create for the packet checks");
    for (auto &q : rtl_out) q.clear();
    uint32_t discarded = top->prop_tx_discarded;
    for (size_t beats : {1u, 7u, 8u, 100u, 262u, 264u, 400u, 600u}) {
        Bytes blk = Packer().u8(0).u8(0).u32(7).u32(0).u64(0).u64(0).u16(256).b;
        blk.resize(4 * beats > blk.size() ? 4 * beats : blk.size(), 0x11);
        rtl_packet(blk, beats);
        settle();
        char what[64];
        std::snprintf(what, sizeof what, "tx0 packet of %zu beats", beats);
        expect_counts(what, 0, 1, 0);
        if (!rtl_out[XREF_ERRORS].empty() && err_code(rtl_out[XREF_ERRORS][0]) != 8) fail(what);
        if (top->prop_tx_discarded != ++discarded) fail("tx_discarded after a packet of the wrong length");
        for (auto &q : rtl_out) q.clear();
    }
    // a good block after them is accepted and comes back
    {
        Packer p;
        p.u8(0).u8(0).u32(7).u32(0).u64(0).u64(0).u16(256);
        for (int i = 0; i < 512; i++) p.u16((uint16_t)(i * 37));
        rtl_packet(p.b);
        settle();
        const uint32_t tx_blocks = top->prop_tx_blocks;
        T += 60000000;
        settle();
        if (top->prop_tx_blocks != tx_blocks + 1 || rtl_out[XREF_RX0].size() != 1) fail("a good block after bad packets");
        else {
            Bytes &r = rtl_out[XREF_RX0][0];
            if (std::memcmp(r.data() + 28, p.b.data() + 28, 1024) != 0) fail("loopback payload");
            if ((r[1] & 4) == 0) fail("loopback flag 4");
        }
        for (auto &q : rtl_out) q.clear();
    }
    // receive packets, worked out here: the default rate is 1 MHz (1000 ns a sample) and the
    // default loopback delay 20 us, so a sample's stamp is start + 1000 * index + 20000
    {
        auto set_len = [&](uint32_t len, int32_t want_status, uint32_t want_len, bool want_error) {
            rtl_command(XREF_OP_PKT_LEN, Packer().u32(len).b);
            settle();
            char what[64];
            std::snprintf(what, sizeof what, "set_length %u", len);
            expect_counts(what, 1, want_error ? 1 : 0, 0);
            if (!rtl_out[XREF_PKT_LEN_REPLY].empty()) {
                const Bytes &a = rtl_out[XREF_PKT_LEN_REPLY][0];
                if (st_of(a, 0) != want_status || (uint32_t)st_of(a, 4) != want_len) fail(what);
            }
            if (want_error && !rtl_out[XREF_ERRORS].empty()) {
                const Bytes &e = rtl_out[XREF_ERRORS][0];
                // error 8, no channel, no burst, detail 0
                if (err_code(e) != 8 || e[2] != 0 || st_of(e, 3) != 0 || err_detail(e) != 0) fail(what);
            }
            if (top->prop_rx_packet_length != want_len) fail("rx_packet_length after set_length");
            for (auto &q : rtl_out) q.clear();
        };
        // one block of `count` samples from sample `first` comes back as packets of `len`
        auto packets = [&](uint32_t len, uint32_t first, uint16_t count) {
            set_len(len, 0, len, false);
            Packer p;
            p.u8(0).u8(0).u32(7).u32(first / 256).u64(first).u64(0).u16(count);
            for (int i = 0; i < 512; i++) p.u16((uint16_t)(i < 2 * count ? 1 + i * 7 : 0x7777));
            rtl_packet(p.b);
            settle();
            const uint32_t rx_blocks = top->prop_rx_blocks;
            T = start7 + 1000ull * (first + count) + 1000000;
            settle();
            const size_t n = (count + len - 1) / len;
            char what[96];
            std::snprintf(what, sizeof what, "packets of %u from a block of %u", len, count);
            if (rtl_out[XREF_RX0].size() != n || top->prop_rx_blocks != rx_blocks + 1) {
                fail(what);
            } else {
                for (size_t k = 0; k < n; k++) {
                    const Bytes &r = rtl_out[XREF_RX0][k];
                    const uint32_t off = (uint32_t)k * len, cnt = std::min<uint32_t>(len, count - off);
                    const uint8_t flags = (uint8_t)(4 | (k + 1 == n ? 8 : 0));   // not a burst's first or last block
                    bool ok = r[1] == flags && u64_of(r, 10) == first + off && (uint32_t)(r[26] | r[27] << 8) == cnt &&
                              u64_of(r, 18) == start7 + 1000ull * (first + off) + 20000 &&
                              std::memcmp(r.data() + 28, p.b.data() + 28 + 4 * off, 4 * cnt) == 0;
                    for (size_t i = 28 + 4 * cnt; i < r.size(); i++) ok = ok && r[i] == 0;   // zero after count
                    if (!ok) {
                        char m[160];
                        std::snprintf(m, sizeof m, "%s: packet %zu (flags %02x count %u)", what, k, r[1], r[26] | r[27] << 8);
                        fail(m);
                    }
                }
            }
            for (auto &q : rtl_out) q.clear();
        };
        packets(100, 20000, 256);   // 100 + 100 + 56
        packets(1, 30000, 3);       // one sample each
        packets(256, 40000, 200);   // one short packet
        packets(64, 50000, 256);    // four whole packets
        // refused: the length in force stays, error 8
        set_len(0, -1, 64, true);
        set_len(257, -1, 64, true);
        set_len(0xFFFFFFFFu, -1, 64, true);
        set_len(256, 0, 256, false);
    }
    // enable low: no command is taken and time does not move the engine
    top->enable = 0;
    top->cmd_op = XREF_OP_TIME;
    top->cmd_len = 1;
    top->cmd_valid = 1;
    for (int i = 0; i < 200; i++) {
        top->clk = 0;
        top->eval();
        if (top->cmd_ready || top->s_tx0_tready) fail("ready while disabled");
        cycle();
    }
    top->cmd_valid = 0;
    top->enable = 1;
    settle();
    expect_counts("enable low", 0, 0, 0);
}

int main(int argc, char **argv)
{
    Verilated::commandArgs(argc, argv);
    uint64_t seed = 1;
    unsigned steps = 3000, config = 1;
    bool verbose = false;
    for (int i = 1; i < argc; i++) {
        if (!std::strncmp(argv[i], "seed=", 5)) seed = std::strtoull(argv[i] + 5, nullptr, 0);
        if (!std::strncmp(argv[i], "steps=", 6)) steps = (unsigned)std::strtoul(argv[i] + 6, nullptr, 0);
        if (!std::strcmp(argv[i], "-v")) verbose = true;
        if (!std::strncmp(argv[i], "config=", 7)) config = (unsigned)std::strtoul(argv[i] + 7, nullptr, 0);
    }
    rng.seed(seed);
    top = new VTransceiver_core;
    top->rst_n = 0;
    top->enable = 0;
    choose_props(0);
    if (xref_runtime_init() != 0 || xref_init(&props, 1000000000ull) != 0) {   // the harness wants an instance before shut_down
        std::fprintf(stderr, "FAIL: the C model does not come up\n");
        return 1;
    }
    directed();
    if (failures == 0) differential(steps, config);
    top->final();
    std::printf("%s tb_xcvr_diff: seed=%" PRIu64 " config=%u steps=%" PRIu64 " cycles=%" PRIu64 " stalls=%" PRIu64
                " resets=%" PRIu64 " rx0=%" PRIu64 " replies=%" PRIu64 " events=%" PRIu64 " errors=%" PRIu64
                " gain=%" PRIu64 " failures=%" PRIu64 "\n",
                failures ? "FAIL" : "PASS", seed, config, stats_steps, cycles, stats_stalls, stats_resets,
                compared[XREF_RX0],
                compared[XREF_CREATE_REPLY] + compared[XREF_STOP_REPLY] + compared[XREF_TUNE_REPLY] + compared[XREF_TIME_REPLY] +
                    compared[XREF_PKT_LEN_REPLY],
                compared[XREF_EVENTS], compared[XREF_ERRORS], compared[XREF_GAIN], failures);
    if (verbose) {
        std::printf("  error codes:");
        for (int i = 1; i < 16; i++) std::printf(" %d:%" PRIu64, i, err_hist[i]);
        std::printf("\n  event kinds:");
        for (int i = 1; i < 16; i++) std::printf(" %d:%" PRIu64, i, ev_hist[i]);
        std::printf("\n  create status (negated):");
        for (int i = 0; i < 16; i++) std::printf(" %d:%" PRIu64, i, ack_hist[i]);
        std::printf("\n  scenarios: flood %" PRIu64 " full tables %" PRIu64 " packets %" PRIu64 "\n", stats_scen[0],
                    stats_scen[1], stats_scen[2]);
        std::printf("  set_length: refused %" PRIu64 " 1..63 %" PRIu64 " 64..255 %" PRIu64 " 256 %" PRIu64 "\n",
                    len_hist[0], len_hist[1], len_hist[2], len_hist[3]);
        std::printf("  rx0 packets: last %" PRIu64 " earlier %" PRIu64 "\n", rx0_hist[0], rx0_hist[1]);
    }
    delete top;
    return failures ? 1 : 0;
}
