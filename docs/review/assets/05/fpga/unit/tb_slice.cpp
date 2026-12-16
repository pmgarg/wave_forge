// Reviewer's unit testbench for wf_axis_register_slice: scoreboard + protocol checks + comb-path probe.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <random>
#include "Vwf_axis_register_slice.h"
#include "verilated.h"
struct B { uint32_t d[4]; uint32_t keep; bool last; bool operator==(const B &o) const { return !memcmp(d, o.d, sizeof d) && keep == o.keep && last == o.last; } };
template <class T> static void setd(T &p, const uint32_t *d) { p = (T)d[0]; }
template <size_t N> static void setd(VlWide<N> &p, const uint32_t *d) { for (size_t i = 0; i < N; i++) p[i] = d[i]; }
static void setd(QData &p, const uint32_t *d) { p = (QData)d[0] | ((QData)d[1] << 32); }
template <class T> static void getd(const T &p, uint32_t *d) { d[0] = (uint32_t)p; }
template <size_t N> static void getd(const VlWide<N> &p, uint32_t *d) { for (size_t i = 0; i < N; i++) d[i] = p[i]; }
static void getd(const QData &p, uint32_t *d) { d[0] = (uint32_t)p; d[1] = (uint32_t)(p >> 32); }
int main(int argc, char **argv) {
    uint64_t seed = argc > 1 ? strtoull(argv[1], 0, 0) : 1, cycles = argc > 2 ? strtoull(argv[2], 0, 0) : 1000000;
    std::mt19937_64 g(seed);
    Verilated::randReset(2); Verilated::randSeed((int)seed | 1);
    auto *t = new Vwf_axis_register_slice;
    std::deque<B> q; uint64_t err = 0, in = 0, out = 0, stalls = 0, resets = 0, full_rate = 0;
    const int KW = DATA_W / 8;
    t->clk = 0; t->rst_n = 0; t->s_tvalid = 0; t->m_tready = 0; t->eval();
    for (int i = 0; i < 2; i++) { t->clk = 1; t->eval(); t->clk = 0; t->eval(); }
    t->rst_n = 1;
    double ps = 0.5, pm = 0.5; uint64_t phase = 0;
    bool sv = false; B cur{}; bool pv = false, pf = false; B prev{}; bool prev_out_fire = false;
    for (uint64_t c = 0; c < cycles && err < 20; c++) {
        if (phase == 0) { static const double P[] = {0.0, 0.05, 0.5, 0.95, 1.0, 1.0}; ps = P[g() % 6]; pm = P[g() % 6]; phase = 50 + g() % 2000; }
        --phase;
        bool rst = (g() % 20000) == 0;
        if (rst) { t->rst_n = 0; t->s_tvalid = 0; t->m_tready = 0; t->eval(); int n = 1 + (int)(g() % 3); for (int i = 0; i < n; i++) { t->clk = 1; t->eval(); t->clk = 0; t->eval(); }
                   t->rst_n = 1; t->eval(); q.clear(); sv = false; pv = pf = false; resets++; if (t->m_tvalid) { printf("ERR m_tvalid after reset\n"); err++; } continue; }
        if (!sv && (g() % 1000) < ps * 1000) { sv = true; memset(&cur, 0, sizeof cur); for (int i = 0; i < (DATA_W + 31) / 32; i++) cur.d[i] = (uint32_t)g(); if (DATA_W < 32) cur.d[0] &= (1u << DATA_W) - 1; cur.keep = (uint32_t)g() & ((1u << KW) - 1); cur.last = g() & 1; }
        if (sv) { setd(t->s_tdata, cur.d); t->s_tkeep = cur.keep; t->s_tlast = cur.last; t->s_tvalid = 1; }
        else { uint32_t j[4]; for (auto &x : j) x = (uint32_t)g(); if (DATA_W < 32) j[0] &= (1u << DATA_W) - 1; setd(t->s_tdata, j); t->s_tkeep = (uint32_t)g() & ((1u << KW) - 1); t->s_tlast = g() & 1; t->s_tvalid = 0; }
        t->m_tready = (g() % 1000) < pm * 1000;
        t->eval();
        // comb probe: outputs must not react to inputs within the cycle
        if ((g() & 7) == 0) { bool a1 = t->s_tready, a2 = t->m_tvalid; uint32_t d1[4] = {0}, d2[4] = {0}; getd(t->m_tdata, d1);
            t->s_tvalid ^= 1; t->m_tready ^= 1; t->s_tlast ^= 1; t->eval(); getd(t->m_tdata, d2);
            if (a1 != (bool)t->s_tready || a2 != (bool)t->m_tvalid || memcmp(d1, d2, sizeof d1)) { printf("ERR comb path\n"); err++; }
            t->s_tvalid ^= 1; t->m_tready ^= 1; t->s_tlast ^= 1; t->eval(); }
        B now{}; getd(t->m_tdata, now.d); now.keep = t->m_tkeep; now.last = t->m_tlast;
        if (pv && !pf) { stalls++; if (!t->m_tvalid) { printf("ERR @%llu tvalid dropped\n", (unsigned long long)c); err++; } else if (!(now == prev)) { printf("ERR @%llu payload changed while stalled\n", (unsigned long long)c); err++; } }
        bool ifire = t->s_tvalid && t->s_tready, ofire = t->m_tvalid && t->m_tready;
        if (ofire) { out++; if (q.empty()) { printf("ERR @%llu spurious beat\n", (unsigned long long)c); err++; } else { if (!(q.front() == now)) { printf("ERR @%llu beat mismatch\n", (unsigned long long)c); err++; } q.pop_front(); } if (prev_out_fire) full_rate++; }
        if (q.size() > 2) { printf("ERR @%llu more than 2 beats stored\n", (unsigned long long)c); err++; }
        pv = t->m_tvalid; pf = ofire; prev = now; prev_out_fire = ofire;
        t->clk = 1; t->eval(); t->clk = 0; t->eval();
        if (ifire) { q.push_back(cur); sv = false; in++; }
    }
    printf("slice DATA_W=%d seed=%llu cycles=%llu in=%llu out=%llu stalled=%llu back_to_back_out=%llu resets=%llu errors=%llu %s\n", DATA_W, (unsigned long long)seed, (unsigned long long)cycles,
           (unsigned long long)in, (unsigned long long)out, (unsigned long long)stalls, (unsigned long long)full_rate, (unsigned long long)resets, (unsigned long long)err, err ? "FAIL" : "PASS");
    delete t; return err ? 1 : 0;
}
