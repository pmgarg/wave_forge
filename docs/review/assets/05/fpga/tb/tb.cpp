// Independent reviewer's testbench for a WaveForge-generated <Comp>_wrapper (through harness.sv).
// Constrained-random AXI4-Lite master with protocol checks and a register model derived from
// the model, AXI4-Stream drivers/monitors with random stalls on both sides and a scoreboard,
// combinational-path probes, random hard resets. Not part of WaveForge.
//
//   Vharness [--seed N] [--cycles N] [--resets] [--probe FILE] [--softreset] [--quiet]
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdint>
#include <deque>
#include <map>
#include <random>
#include <string>
#include <vector>

#include "Vharness.h"
#include "verilated.h"
#include "expect_map.h"

static const int KW = DATA_W / 8;
static uint64_t g_cycle = 0;
static uint64_t g_err = 0;
static bool g_quiet = false;

#define FAIL(...) do { ++g_err; if (g_err <= 40) { std::printf("ERROR @%llu: ", (unsigned long long)g_cycle); std::printf(__VA_ARGS__); std::printf("\n"); } } while (0)

struct Rng {
    std::mt19937_64 g;
    explicit Rng(uint64_t s) : g(s) {}
    uint32_t u32() { return (uint32_t)g(); }
    bool chance(double p) { return p >= 1.0 ? true : (p <= 0.0 ? false : (g() >> 11) * (1.0 / 9007199254740992.0) < p); }
    int range(int a, int b) { return a + (int)(g() % (uint64_t)(b - a + 1)); }
    template <class T, size_t N> T pick(const T (&a)[N]) { return a[g() % N]; }
};

enum { K_CONST = 0, K_CONTROL = 1, K_STATUS = 2, K_RW = 3, K_RO_CORE = 4, K_RO_MIRROR = 5, K_RO_MIRROR_HI = 6 };
static const bool IS_PHY = (std::strcmp(COMP_ID, "PhyLoopback") == 0);

struct Beat { uint8_t d[16]; uint16_t keep; bool last; };
struct Packet { std::vector<uint8_t> bytes; };

struct StreamIf {
    WData *s_tdata; SData *s_tkeep; CData *s_tlast; CData *s_tvalid; CData *s_tready;
    WData *m_tdata; SData *m_tkeep; CData *m_tlast; CData *m_tvalid; CData *m_tready;
};

struct Source {
    std::deque<Beat> beats;      // beats of the packet being sent (front = next)
    bool valid = false;          // TVALID currently asserted
    Beat cur{};
    uint64_t beats_sent = 0, pkts_sent = 0;
    bool stop = false;
};
struct Sink {
    std::deque<Packet> expect;
    std::vector<uint8_t> cur;
    bool prev_valid = false, prev_fire = false;
    Beat prev{};
    uint64_t beats = 0, pkts = 0, stalls_seen = 0;
};

struct WrTxn { uint32_t addr, data; uint8_t strb; };
struct RdExp { uint32_t addr, data, mask; uint8_t resp; bool range; uint64_t lo, hi; };

static void set_wide(WData *w, const uint8_t *d) {
    for (int i = 0; i < 4; ++i) w[i] = (uint32_t)d[4 * i] | ((uint32_t)d[4 * i + 1] << 8) | ((uint32_t)d[4 * i + 2] << 16) | ((uint32_t)d[4 * i + 3] << 24);
}
static void get_wide(const WData *w, uint8_t *d) {
    for (int i = 0; i < 16; ++i) d[i] = (uint8_t)(w[i / 4] >> (8 * (i % 4)));
}

struct Tb {
    Vharness *top;
    Rng rng;
    StreamIf sif[2];
    Source src[2];
    Sink snk[2];
    // AXI-Lite master state
    std::deque<WrTxn> aw_q, w_q;     // not yet sent on their channel
    int aw_delay = 0, w_delay = 0, ar_delay = 0;
    std::deque<uint32_t> ar_q;
    std::deque<uint32_t> acc_aw;     // accepted, waiting for B
    std::deque<WrTxn> acc_w;
    std::deque<RdExp> acc_r;
    bool prev_bvalid = false, prev_bfire = false, prev_rvalid = false, prev_rfire = false;
    uint8_t prev_bresp = 0, prev_rresp = 0; uint32_t prev_rdata = 0;
    int b_wait = 0, r_wait = 0;
    // register model
    std::map<uint32_t, const RegRow *> rows;
    std::map<uint32_t, uint32_t> reg;       // RW + CONTROL values
    std::map<uint32_t, uint32_t> shadow;    // RO 64-bit HI shadows
    // counters
    uint64_t pk_in_done = 0, pk_out_done = 0;
    uint64_t n_wr = 0, n_rd = 0, n_wr_slverr = 0, n_rd_slverr = 0, n_resets = 0, n_comb = 0, n_w_first = 0, n_aw_first = 0, n_same = 0, n_simul_rw = 0, n_b2b = 0;
    uint64_t n_rd_checked_range = 0, n_enable_toggles = 0;
    // phase parameters
    double p_src[2] = {1, 1}, p_snk[2] = {1, 1}, p_b = 1, p_r = 1, p_gw = 0.2, p_gr = 0.2;
    int delay_style = 0;
    uint64_t phase_left = 0;
    bool allow_resets = false, generating = true;
    bool force_enable = false;

    Tb(Vharness *t, uint64_t seed) : top(t), rng(seed) {
        sif[0] = {top->s0_tdata.data(), &top->s0_tkeep, &top->s0_tlast, &top->s0_tvalid, &top->s0_tready,
                  top->m0_tdata.data(), &top->m0_tkeep, &top->m0_tlast, &top->m0_tvalid, &top->m0_tready};
        sif[1] = {top->s1_tdata.data(), &top->s1_tkeep, &top->s1_tlast, &top->s1_tvalid, &top->s1_tready,
                  top->m1_tdata.data(), &top->m1_tkeep, &top->m1_tlast, &top->m1_tvalid, &top->m1_tready};
        for (const RegRow &r : EXPECT_MAP) rows[r.off] = &r;
        model_reset();
    }
    void model_reset() {
        reg.clear(); shadow.clear();
        for (const RegRow &r : EXPECT_MAP) {
            if (r.kind == K_RW || r.kind == K_CONTROL) reg[r.off] = r.reset;
            if (r.kind == K_RO_MIRROR_HI) shadow[r.off] = 0;
            if (r.kind == K_RO_CORE && r.link == 1) shadow[r.off] = 0;
        }
    }
    void tb_state_reset() {
        for (int k = 0; k < 2; ++k) {
            src[k].beats.clear(); src[k].valid = false;
            snk[k].expect.clear(); snk[k].cur.clear(); snk[k].prev_valid = false; snk[k].prev_fire = false;
        }
        aw_q.clear(); w_q.clear(); ar_q.clear(); acc_aw.clear(); acc_w.clear(); acc_r.clear();
        prev_bvalid = prev_bfire = prev_rvalid = prev_rfire = false; b_wait = r_wait = 0;
        pk_in_done = pk_out_done = 0;
        model_reset();
    }
    static uint32_t bitmask(int bits) { return bits >= 32 ? 0xFFFFFFFFu : ((1u << bits) - 1u); }
    bool enable() { return (reg[0x008] & 1u) != 0; }

    void new_phase() {
        static const double PS[] = {1.0, 1.0, 0.9, 0.5, 0.1, 0.02};
        static const double PK[] = {1.0, 1.0, 0.9, 0.5, 0.1, 0.0};
        static const double PB[] = {1.0, 0.5, 0.1};
        static const double PG[] = {0.5, 0.1, 0.01, 0.0};
        phase_left = (uint64_t)rng.range(2000, 30000);
        bool stalled = false;
        for (int k = 0; k < 2; ++k) { p_src[k] = rng.pick(PS); p_snk[k] = rng.pick(PK); if (p_snk[k] == 0.0) stalled = true; }
        if (stalled) phase_left = (uint64_t)rng.range(200, 3000);
        p_b = rng.pick(PB); p_r = rng.pick(PB); p_gw = rng.pick(PG); p_gr = rng.pick(PG);
        if (p_gw == 0.0 && p_gr == 0.0 && rng.chance(0.7)) p_gw = 0.5;
        delay_style = rng.range(0, 2);
    }
    int draw_delay() {
        if (delay_style == 0) return 0;
        if (delay_style == 1) return rng.chance(0.5) ? 0 : rng.range(1, 3);
        return rng.chance(0.3) ? 0 : rng.range(1, 25);
    }
    int pkt_len() {
        int r = rng.range(0, 99);
        if (r < 20) return 1;
        if (r < 35) return KW;
        if (r < 45) return KW > 1 ? KW - 1 : 1;
        if (r < 55) return KW + 1;
        if (r < 65) return 2 * KW;
        if (r < 75) return rng.range(1, 3 * KW);
        if (r < 90) return rng.range(1, 64);
        return rng.range(1, 306);
    }
    void make_packet(int k) {
        int n = pkt_len();
        Packet p; p.bytes.resize((size_t)n);
        for (int i = 0; i < n; ++i) p.bytes[(size_t)i] = (uint8_t)rng.u32();
        for (int i = 0; i < n; i += KW) {
            Beat b{};
            int m = (n - i < KW) ? n - i : KW;
            for (int j = 0; j < 16; ++j) b.d[j] = (uint8_t)rng.u32();    // bytes without TKEEP are undefined: randomise them
            for (int j = 0; j < m; ++j) b.d[j] = p.bytes[(size_t)(i + j)];
            b.keep = (uint16_t)((1u << m) - 1u);
            b.last = (i + KW >= n);
            src[k].beats.push_back(b);
        }
        snk[k].expect.push_back(std::move(p));
    }
    uint32_t pick_addr() {
        int r = rng.range(0, 99);
        uint32_t a;
        if (r < 70) { a = EXPECT_MAP[rng.g() % (sizeof(EXPECT_MAP) / sizeof(EXPECT_MAP[0]))].off; }
        else if (r < 85) { a = (uint32_t)rng.range(0, (SPAN + 64) / 4) * 4u; }
        else { a = rng.u32() & 0xFFCu; }
        if (rng.chance(0.25)) a |= (rng.u32() & 3u);      // unaligned: the two low bits must be ignored
        return a & 0xFFFu;
    }
    void gen_axil() {
        if (force_enable) {
            WrTxn t; t.addr = 0x008; t.data = 1; t.strb = 0xF; aw_q.push_back(t); w_q.push_back(t); force_enable = false;
        }
        if (!generating) return;
        if (aw_q.size() < 4 && rng.chance(p_gw)) {
            WrTxn t; t.addr = pick_addr(); t.data = rng.u32();
            static const uint8_t ST[] = {0xF, 0xF, 0xF, 0xF, 0xF, 0xF, 0x1, 0x3, 0xC, 0x8, 0x0, 0x5, 0xA, 0x7, 0xE};
            t.strb = rng.chance(0.6) ? 0xF : rng.pick(ST);
            if ((t.addr & 0xFFCu) == 0x008u) {            // CONTROL: never set SOFT_RESET in the random run
                t.data &= ~2u;
                if (IS_PHY) { if (rng.chance(0.85)) t.data |= 1u; else t.data &= ~1u; }
            }
            aw_q.push_back(t); w_q.push_back(t);
        }
        if (ar_q.size() < 4 && rng.chance(p_gr)) ar_q.push_back(pick_addr());
    }
    RdExp expect_read(uint32_t addr) {
        RdExp e{}; e.addr = addr; e.mask = 0xFFFFFFFFu; e.resp = 0; e.range = false;
        uint32_t off = addr & 0xFFCu;
        auto it = rows.find(off);
        if (it == rows.end()) { e.data = 0; e.resp = 2; return e; }
        const RegRow &r = *it->second;
        switch (r.kind) {
        case K_CONST: e.data = r.reset; break;
        case K_CONTROL: e.data = reg[off] & 3u; break;
        case K_RW: e.data = reg[off] & bitmask(r.bits); break;
        case K_STATUS:
            if (IS_PHY) { e.mask = 0xFF000001u; e.data = ((reg[0x010] & 0xFFu) << 24) | (enable() ? 1u : 0u); }
            else { e.data = 0xC0DE0000u | (enable() ? 1u : 0u); }
            break;
        case K_RO_MIRROR: e.data = reg[r.link] & bitmask(r.bits);
            if (rows.count(off + 4) && rows[off + 4]->kind == K_RO_MIRROR_HI) shadow[off + 4] = reg[rows[off + 4]->link];
            break;
        case K_RO_MIRROR_HI: e.data = shadow[off]; break;
        case K_RO_CORE:
            if (IS_PHY && off == 0x014) { e.range = true; e.lo = pk_out_done; e.hi = pk_in_done; }
            else { e.mask = 0; }
            break;
        }
        return e;
    }
    void apply_write(const uint32_t addr, const WrTxn &w, uint8_t bresp) {
        uint32_t off = addr & 0xFFCu;
        auto it = rows.find(off);
        uint8_t want = (it == rows.end()) ? 2 : 0;
        if (bresp != want) FAIL("BRESP=%u for write to 0x%03X, expected %u", bresp, addr, want);
        if (want == 2) ++n_wr_slverr;
        ++n_wr;
        if (it == rows.end()) return;
        const RegRow &r = *it->second;
        if (r.kind != K_RW && r.kind != K_CONTROL) return;     // read-only: ignored, OKAY
        uint32_t v = reg[off];
        bool was_en = enable();
        for (int b = 0; b < 4; ++b) if (w.strb & (1u << b)) v = (v & ~(0xFFu << (8 * b))) | (w.data & (0xFFu << (8 * b)));
        reg[off] = v & bitmask(r.bits);
        if (off == 0x008 && was_en != enable()) ++n_enable_toggles;
    }

    struct Outs { uint8_t awready, wready, arready, bvalid, rvalid, bresp, rresp; uint32_t rdata;
                  uint8_t s_ready[2], m_valid[2], m_last[2]; uint16_t m_keep[2]; uint32_t m_data[2][4]; };
    Outs sample() {
        Outs o{};
        o.awready = top->awready; o.wready = top->wready; o.arready = top->arready; o.bvalid = top->bvalid; o.rvalid = top->rvalid;
        o.bresp = top->bresp; o.rresp = top->rresp; o.rdata = top->rdata;
        for (int k = 0; k < 2; ++k) {
            o.s_ready[k] = *sif[k].s_tready; o.m_valid[k] = *sif[k].m_tvalid; o.m_last[k] = *sif[k].m_tlast; o.m_keep[k] = *sif[k].m_tkeep;
            for (int i = 0; i < 4; ++i) o.m_data[k][i] = sif[k].m_tdata[i];
        }
        return o;
    }
    void comb_probe() {
        // Every output of the shell is documented as registered: no output may change when
        // only inputs change within a cycle.
        ++n_comb;
        Outs a = sample();
        Vharness &t = *top;
        const CData sv[] = {t.awvalid, t.wvalid, t.arvalid, t.bready, t.rready, t.s0_tvalid, t.s1_tvalid, t.m0_tready, t.m1_tready, t.s0_tlast, t.s1_tlast};
        const IData sa[] = {t.awaddr, t.araddr, t.wdata, t.wstrb};
        t.awvalid ^= 1; t.wvalid ^= 1; t.arvalid ^= 1; t.bready ^= 1; t.rready ^= 1; t.s0_tvalid ^= 1; t.s1_tvalid ^= 1; t.m0_tready ^= 1; t.m1_tready ^= 1;
        t.s0_tlast ^= 1; t.s1_tlast ^= 1; t.awaddr ^= 0xFFF; t.araddr ^= 0xFFF; t.wdata = ~t.wdata; t.wstrb ^= 0xF;
        t.eval();
        Outs b = sample();
        if (std::memcmp(&a, &b, sizeof a) != 0) FAIL("combinational path from an input to an output of the shell");
        t.awvalid = sv[0]; t.wvalid = sv[1]; t.arvalid = sv[2]; t.bready = sv[3]; t.rready = sv[4]; t.s0_tvalid = sv[5]; t.s1_tvalid = sv[6];
        t.m0_tready = sv[7]; t.m1_tready = sv[8]; t.s0_tlast = sv[9]; t.s1_tlast = sv[10];
        t.awaddr = sa[0]; t.araddr = sa[1]; t.wdata = sa[2]; t.wstrb = sa[3];
        t.eval();
    }
    void tick() { top->clk = 1; top->eval(); top->clk = 0; top->eval(); ++g_cycle; }

    void hard_reset(int cycles) {
        Vharness &t = *top;
        t.awvalid = t.wvalid = t.arvalid = 0; t.bready = t.rready = 0;
        for (int k = 0; k < 2; ++k) { *sif[k].s_tvalid = 0; *sif[k].m_tready = 0; }
        t.rst_n = 0; t.eval();
        for (int i = 0; i < cycles; ++i) tick();
        t.rst_n = 1; t.eval();
        tb_state_reset();
        ++n_resets;
        // AXI: after reset the slave must drive BVALID/RVALID low; AXI4-Stream: TVALID low.
        if (t.bvalid) FAIL("BVALID high after reset");
        if (t.rvalid) FAIL("RVALID high after reset");
        for (int k = 0; k < N_STREAMS; ++k) if (*sif[k].m_tvalid) FAIL("m%d TVALID high after reset", k);
        force_enable = true;
    }

    void cycle() {
        Vharness &t = *top;
        if (phase_left == 0) new_phase();
        --phase_left;
        // ---- 1. drive inputs
        gen_axil();
        if (!aw_q.empty()) { if (!t.awvalid) { if (aw_delay > 0) --aw_delay; else { t.awvalid = 1; t.awaddr = aw_q.front().addr; t.awprot = rng.u32() & 7; } } }
        if (!w_q.empty()) { if (!t.wvalid) { if (w_delay > 0) --w_delay; else { t.wvalid = 1; t.wdata = w_q.front().data; t.wstrb = w_q.front().strb; } } }
        if (!ar_q.empty()) { if (!t.arvalid) { if (ar_delay > 0) --ar_delay; else { t.arvalid = 1; t.araddr = ar_q.front(); t.arprot = rng.u32() & 7; } } }
        if (!t.awvalid) t.awaddr = rng.u32() & 0xFFF;     // junk while idle
        if (!t.wvalid) { t.wdata = rng.u32(); t.wstrb = rng.u32() & 0xF; }
        if (!t.arvalid) t.araddr = rng.u32() & 0xFFF;
        t.bready = rng.chance(p_b); t.rready = rng.chance(p_r);
        for (int k = 0; k < N_STREAMS; ++k) {
            Source &s = src[k];
            if (!s.valid) {
                if (s.beats.empty() && generating && !s.stop) make_packet(k);
                if (!s.beats.empty() && rng.chance(p_src[k])) { s.valid = true; s.cur = s.beats.front(); }
            }
            if (s.valid) { set_wide(sif[k].s_tdata, s.cur.d); *sif[k].s_tkeep = s.cur.keep; *sif[k].s_tlast = s.cur.last; *sif[k].s_tvalid = 1; }
            else { uint8_t junk[16]; for (auto &j : junk) j = (uint8_t)rng.u32(); set_wide(sif[k].s_tdata, junk); *sif[k].s_tkeep = (SData)rng.u32(); *sif[k].s_tlast = rng.u32() & 1; *sif[k].s_tvalid = 0; }
            *sif[k].m_tready = rng.chance(p_snk[k]);
        }
        t.eval();
        if ((rng.u32() & 15u) == 0) comb_probe();
        // ---- 2. sample (pre-edge) and check
        Outs o = sample();
        // B channel
        if (prev_bvalid && !prev_bfire) {
            if (!o.bvalid) FAIL("BVALID dropped before BREADY");
            else if (o.bresp != prev_bresp) FAIL("BRESP changed while BVALID waited");
        }
        if (o.bvalid && (!prev_bvalid || prev_bfire)) {          // a new write response
            if (acc_aw.empty() || acc_w.empty()) FAIL("BVALID without an accepted AW and W");
            else { apply_write(acc_aw.front(), acc_w.front(), o.bresp); acc_aw.pop_front(); acc_w.pop_front(); }
            b_wait = 0;
        }
        if (!o.bvalid && !acc_aw.empty() && !acc_w.empty()) { if (++b_wait > 3) { FAIL("no BVALID 3 cycles after AW and W were accepted"); b_wait = 0; } } else if (!o.bvalid) b_wait = 0;
        // R channel
        if (prev_rvalid && !prev_rfire) {
            if (!o.rvalid) FAIL("RVALID dropped before RREADY");
            else if (o.rdata != prev_rdata || o.rresp != prev_rresp) FAIL("RDATA/RRESP changed while RVALID waited");
        }
        if (o.rvalid && (!prev_rvalid || prev_rfire)) {
            if (acc_r.empty()) FAIL("RVALID without an accepted AR");
            else {
                RdExp e = acc_r.front(); acc_r.pop_front();
                ++n_rd;
                if (o.rresp != e.resp) FAIL("RRESP=%u for read of 0x%03X, expected %u", o.rresp, e.addr, e.resp);
                if (e.resp == 2) ++n_rd_slverr;
                if (e.range) { ++n_rd_checked_range; if (o.rdata < e.lo || o.rdata > e.hi) FAIL("loop_count=%u outside [%llu,%llu]", o.rdata, (unsigned long long)e.lo, (unsigned long long)e.hi); }
                else if ((o.rdata & e.mask) != (e.data & e.mask)) FAIL("RDATA=0x%08X for read of 0x%03X, expected 0x%08X (mask 0x%08X)", o.rdata, e.addr, e.data, e.mask);
            }
            r_wait = 0;
        }
        if (!o.rvalid && !acc_r.empty()) { if (++r_wait > 1) { FAIL("no RVALID after AR was accepted"); r_wait = 0; } }
        // streams: master-side stability, TKEEP legality, scoreboard
        for (int k = 0; k < N_STREAMS; ++k) {
            Sink &s = snk[k];
            Beat now{}; uint32_t w[4]; for (int i = 0; i < 4; ++i) w[i] = o.m_data[k][i];
            get_wide(w, now.d); now.keep = o.m_keep[k]; now.last = o.m_last[k];
            if (s.prev_valid && !s.prev_fire) {
                ++s.stalls_seen;
                if (!o.m_valid[k]) FAIL("m%d TVALID dropped before TREADY", k);
                else if (std::memcmp(now.d, s.prev.d, (size_t)KW) != 0 || now.keep != s.prev.keep || now.last != s.prev.last) FAIL("m%d TDATA/TKEEP/TLAST changed while stalled", k);
            }
            bool fire = o.m_valid[k] && *sif[k].m_tready;
            if (fire) {
                ++s.beats;
                int n = 0; while (n < KW && (now.keep >> n) & 1) ++n;
                if (now.keep != (uint16_t)((1u << n) - 1u) || n == 0) FAIL("m%d illegal TKEEP 0x%X", k, now.keep);
                if (!now.last && n != KW) FAIL("m%d partial TKEEP 0x%X on a beat that is not last", k, now.keep);
                for (int i = 0; i < n; ++i) s.cur.push_back(now.d[i]);
                if (now.last) {
                    ++s.pkts; ++pk_out_done;
                    if (s.expect.empty()) FAIL("m%d packet with no expected packet (duplicate or spurious), %zu bytes", k, s.cur.size());
                    else {
                        if (s.cur != s.expect.front().bytes) FAIL("m%d packet %llu differs: got %zu bytes, expected %zu", k, (unsigned long long)s.pkts, s.cur.size(), s.expect.front().bytes.size());
                        s.expect.pop_front();
                    }
                    s.cur.clear();
                }
            }
            s.prev_valid = o.m_valid[k]; s.prev_fire = fire; s.prev = now;
        }
        // ---- 3. handshakes that will happen at this edge
        bool aw_hs = t.awvalid && o.awready, w_hs = t.wvalid && o.wready, ar_hs = t.arvalid && o.arready;
        bool b_hs = o.bvalid && t.bready, r_hs = o.rvalid && t.rready;
        tick();   // the edge; the bookkeeping below only changes what is driven in the next cycle
        { size_t na = acc_aw.size(), nw = acc_w.size();
          if (aw_hs && w_hs && na == nw) ++n_same;
          else { if (aw_hs && na < nw) ++n_w_first; if (w_hs && nw < na) ++n_aw_first; } }
        if (aw_hs) { if (o.bvalid) ++n_b2b;
                     acc_aw.push_back(aw_q.front().addr); aw_q.pop_front(); t.awvalid = 0; aw_delay = draw_delay(); }
        if (w_hs) { acc_w.push_back(w_q.front()); w_q.pop_front(); t.wvalid = 0; w_delay = draw_delay(); }
        if (ar_hs) { acc_r.push_back(expect_read(ar_q.front())); ar_q.pop_front(); t.arvalid = 0; ar_delay = draw_delay();
                     if (!acc_aw.empty() || aw_hs || w_hs || o.bvalid) ++n_simul_rw; }
        prev_bvalid = o.bvalid; prev_bfire = b_hs; prev_bresp = o.bresp;
        prev_rvalid = o.rvalid; prev_rfire = r_hs; prev_rdata = o.rdata; prev_rresp = o.rresp;
        for (int k = 0; k < N_STREAMS; ++k) {
            Source &s = src[k];
            if (s.valid && o.s_ready[k]) {
                ++s.beats_sent;
                if (s.cur.last) { ++s.pkts_sent; ++pk_in_done; }
                s.beats.pop_front(); s.valid = false;
            }
        }
    }
};

// ---- behavioural probe of the whole 4 KiB window: derives the register map from the RTL
static uint32_t axil_read(Tb &tb, uint32_t addr, uint8_t &resp) {
    Vharness &t = *tb.top;
    t.araddr = addr; t.arvalid = 1; t.rready = 1; t.eval();
    int guard = 0;
    while (!t.arready && guard++ < 10) tb.tick();
    tb.tick(); t.arvalid = 0; t.eval();
    guard = 0; while (!t.rvalid && guard++ < 10) tb.tick();
    uint32_t d = t.rdata; resp = t.rresp;
    tb.tick(); t.rready = 0; t.eval();
    return d;
}
static uint8_t axil_write(Tb &tb, uint32_t addr, uint32_t data, uint8_t strb) {
    Vharness &t = *tb.top;
    t.awaddr = addr; t.awvalid = 1; t.wdata = data; t.wstrb = strb; t.wvalid = 1; t.bready = 1; t.eval();
    tb.tick(); t.awvalid = 0; t.wvalid = 0; t.eval();
    int guard = 0; while (!t.bvalid && guard++ < 10) tb.tick();
    uint8_t r = t.bresp;
    tb.tick(); t.bready = 0; t.eval();
    return r;
}
static int probe(Tb &tb, const char *path) {
    FILE *f = std::fopen(path, "w");
    if (!f) return 2;
    std::fprintf(f, "[\n");
    bool first = true;
    for (uint32_t a = 0; a < 0x1000; a += 4) {
        uint8_t r0, rw1, r1, rw2, r2;
        uint32_t v0 = axil_read(tb, a, r0);
        if (a == 0x008) { rw1 = axil_write(tb, a, 0xFFFFFFFFu, 0xF); } else rw1 = axil_write(tb, a, 0xFFFFFFFFu, 0xF);
        uint32_t v1 = axil_read(tb, a, r1);
        rw2 = axil_write(tb, a, 0, 0xF);
        uint32_t v2 = axil_read(tb, a, r2);
        // restore the reset value so later registers see the initial core inputs
        axil_write(tb, a, v0, 0xF);
        if (r0 == 0 || rw1 == 0) {
            std::fprintf(f, "%s {\"offset\": %u, \"read_resp\": %u, \"write_resp\": %u, \"reset\": %u, \"after_ones\": %u, \"after_zeros\": %u}", first ? "" : ",\n", a, r0, rw1, v0, v1, v2);
            first = false;
        } else if (v0 != 0 || v1 != 0 || rw2 != 2 || r1 != 2 || r2 != 2) {
            std::printf("probe: unmapped address 0x%03X misbehaves\n", a); ++g_err;
        }
    }
    std::fprintf(f, "\n]\n");
    std::fclose(f);
    return 0;
}

int main(int argc, char **argv) {
    Verilated::commandArgs(argc, argv);
    uint64_t seed = 1, cycles = 1000000;
    bool resets = false; const char *probe_path = nullptr; int min_reset = 1, max_reset = 4;
    for (int i = 1; i < argc; ++i) {
        if (!std::strcmp(argv[i], "--seed") && i + 1 < argc) seed = std::strtoull(argv[++i], nullptr, 0);
        else if (!std::strcmp(argv[i], "--cycles") && i + 1 < argc) cycles = std::strtoull(argv[++i], nullptr, 0);
        else if (!std::strcmp(argv[i], "--resets")) resets = true;
        else if (!std::strcmp(argv[i], "--probe") && i + 1 < argc) probe_path = argv[++i];
        else if (!std::strcmp(argv[i], "--quiet")) g_quiet = true;
        else if (!std::strcmp(argv[i], "--min-reset") && i + 1 < argc) min_reset = std::atoi(argv[++i]);
        else if (!std::strcmp(argv[i], "--max-reset") && i + 1 < argc) max_reset = std::atoi(argv[++i]);
    }
    Verilated::randReset(2); Verilated::randSeed((int)(seed & 0x7FFFFFFF) | 1);
    Vharness *top = new Vharness;
    Tb tb(top, seed);
    top->clk = 0; top->rst_n = 0;
    top->awvalid = top->wvalid = top->arvalid = top->bready = top->rready = 0;
    top->s0_tvalid = top->s1_tvalid = top->m0_tready = top->m1_tready = 0;
    top->eval();
    tb.hard_reset(3);
    tb.n_resets = 0;
    if (probe_path) { int rc = probe(tb, probe_path); std::printf("probe written to %s, errors=%llu\n", probe_path, (unsigned long long)g_err); delete top; return rc || g_err ? 1 : 0; }
    uint64_t next_reset = resets ? (uint64_t)tb.rng.range(5000, 60000) : ~0ull;
    while (g_cycle < cycles && g_err < 40) {
        if (g_cycle >= next_reset) { tb.hard_reset(tb.rng.range(min_reset, max_reset)); next_reset = g_cycle + (uint64_t)tb.rng.range(5000, 80000); continue; }
        tb.cycle();
    }
    // drain: stop generating, make everything ready, enable the core, wait for empty queues
    bool drained = false;
    if (g_err < 40) {
        tb.generating = false; tb.force_enable = true;
        for (int k = 0; k < 2; ++k) tb.src[k].stop = true;
        for (int i = 0; i < 40000 && !drained; ++i) {
            tb.phase_left = 10; for (int k = 0; k < 2; ++k) { tb.p_src[k] = 1; tb.p_snk[k] = 1; } tb.p_b = tb.p_r = 1; tb.delay_style = 0;
            tb.cycle();
            drained = tb.aw_q.empty() && tb.w_q.empty() && tb.ar_q.empty() && tb.acc_aw.empty() && tb.acc_w.empty() && tb.acc_r.empty() && !top->bvalid && !top->rvalid;
            for (int k = 0; k < N_STREAMS; ++k) drained = drained && tb.src[k].beats.empty() && tb.snk[k].expect.empty() && tb.snk[k].cur.empty();
        }
        if (!drained) FAIL("did not drain: data lost or stuck (expected packets left: %zu / %zu)", tb.snk[0].expect.size(), tb.snk[1].expect.size());
        for (int i = 0; i < 50; ++i) tb.cycle();
        for (int k = 0; k < N_STREAMS; ++k) if (tb.snk[k].pkts != tb.src[k].pkts_sent && !resets) FAIL("stream %d: %llu packets in, %llu out", k, (unsigned long long)tb.src[k].pkts_sent, (unsigned long long)tb.snk[k].pkts);
        if (IS_PHY && drained) {
            uint8_t resp; top->arvalid = 0; top->awvalid = 0; top->wvalid = 0;
            uint32_t lc = axil_read(tb, 0x014, resp);
            if (lc != (uint32_t)tb.pk_out_done) FAIL("final loop_count=%u, packets seen on the output since the last reset=%llu", lc, (unsigned long long)tb.pk_out_done);
        }
    }
    std::printf("RESULT comp=%s data_w=%d seed=%llu cycles=%llu resets=%llu errors=%llu | axil: writes=%llu (slverr %llu) reads=%llu (slverr %llu) aw_first=%llu w_first=%llu same_cycle=%llu aw_while_b_pending=%llu read_during_write=%llu enable_toggles=%llu loop_count_reads=%llu | comb_probes=%llu",
                COMP_ID, DATA_W, (unsigned long long)seed, (unsigned long long)g_cycle, (unsigned long long)tb.n_resets, (unsigned long long)g_err,
                (unsigned long long)tb.n_wr, (unsigned long long)tb.n_wr_slverr, (unsigned long long)tb.n_rd, (unsigned long long)tb.n_rd_slverr,
                (unsigned long long)tb.n_aw_first, (unsigned long long)tb.n_w_first, (unsigned long long)tb.n_same, (unsigned long long)tb.n_b2b, (unsigned long long)tb.n_simul_rw,
                (unsigned long long)tb.n_enable_toggles, (unsigned long long)tb.n_rd_checked_range, (unsigned long long)tb.n_comb);
    for (int k = 0; k < N_STREAMS; ++k)
        std::printf(" | s%d: pkts_in=%llu beats_in=%llu pkts_out=%llu beats_out=%llu stalled_cycles=%llu", k, (unsigned long long)tb.src[k].pkts_sent, (unsigned long long)tb.src[k].beats_sent,
                    (unsigned long long)tb.snk[k].pkts, (unsigned long long)tb.snk[k].beats, (unsigned long long)tb.snk[k].stalls_seen);
    std::printf(" | %s\n", g_err == 0 ? "PASS" : "FAIL");
    top->final(); delete top;
    return g_err == 0 ? 0 : 1;
}
