// Reviewer's unit testbench for wf_sync_fifo: cycle-exact model of level, s_ready, m_valid, m_data.
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <random>
#include "Vwf_sync_fifo.h"
#include "verilated.h"
#ifndef DEPTH
#error
#endif
int main(int argc, char **argv) {
    uint64_t seed = argc > 1 ? strtoull(argv[1], 0, 0) : 1, cycles = argc > 2 ? strtoull(argv[2], 0, 0) : 1000000;
    std::mt19937_64 g(seed);
    Verilated::randReset(2); Verilated::randSeed((int)seed | 1);
    Vwf_sync_fifo *t = new Vwf_sync_fifo;
    std::deque<uint64_t> q; uint64_t err = 0, pushes = 0, pops = 0, fulls = 0, empties = 0, resets = 0, full_and_pop_push = 0;
    const uint64_t mask = (WIDTH >= 64) ? ~0ull : ((1ull << WIDTH) - 1);
    t->clk = 0; t->rst_n = 0; t->s_valid = 0; t->m_ready = 0; t->eval();
    for (int i = 0; i < 2; i++) { t->clk = 1; t->eval(); t->clk = 0; t->eval(); }
    t->rst_n = 1;
    double ps = 0.5, pm = 0.5; uint64_t phase = 0;
    for (uint64_t c = 0; c < cycles && err < 20; c++) {
        if (phase == 0) { static const double P[] = {0.0, 0.05, 0.5, 0.95, 1.0}; ps = P[g() % 5]; pm = P[g() % 5]; phase = 50 + g() % 2000; }
        --phase;
        bool rst = (g() % 20000) == 0;
        t->rst_n = !rst;
        t->s_valid = (g() % 1000) < ps * 1000; t->m_ready = (g() % 1000) < pm * 1000;
        uint64_t d = g() & mask; t->s_data = d;
        t->eval();
        // checks against the model (pre-edge)
        if (t->level != q.size()) { printf("ERR @%llu level=%u model=%zu\n", (unsigned long long)c, (unsigned)t->level, q.size()); err++; }
        if ((bool)t->s_ready != (q.size() < DEPTH)) { printf("ERR @%llu s_ready=%d level=%zu\n", (unsigned long long)c, t->s_ready, q.size()); err++; }
        if ((bool)t->m_valid != !q.empty()) { printf("ERR @%llu m_valid=%d level=%zu\n", (unsigned long long)c, t->m_valid, q.size()); err++; }
        if (!q.empty() && (uint64_t)t->m_data != q.front()) { printf("ERR @%llu m_data\n", (unsigned long long)c); err++; }
        if (q.size() == DEPTH) fulls++; if (q.empty()) empties++;
        bool push = t->s_valid && t->s_ready, pop = t->m_valid && t->m_ready;
        if (q.size() == DEPTH && t->s_valid && pop) full_and_pop_push++;
        t->clk = 1; t->eval(); t->clk = 0; t->eval();
        if (rst) { q.clear(); resets++; }
        else { if (pop) { q.pop_front(); pops++; } if (push) { q.push_back(d); pushes++; } }
    }
    printf("fifo DEPTH=%d WIDTH=%d seed=%llu cycles=%llu pushes=%llu pops=%llu full_cycles=%llu empty_cycles=%llu resets=%llu errors=%llu %s\n", DEPTH, WIDTH,
           (unsigned long long)seed, (unsigned long long)cycles, (unsigned long long)pushes, (unsigned long long)pops, (unsigned long long)fulls, (unsigned long long)empties, (unsigned long long)resets, (unsigned long long)err, err ? "FAIL" : "PASS");
    delete t; return err ? 1 : 0;
}
