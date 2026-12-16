// Verilator testbench for hdl/wf_sync_fifo.sv (WIDTH=24, DEPTH=8).
// Random push/pop against a software queue; checks order, level, full/empty flags, and that
// nothing is written or offered during a one-cycle reset.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <memory>

#include "Vwf_sync_fifo.h"
#include "verilated.h"

static const unsigned kDepth = 8;
static const uint32_t kMask = 0xFFFFFFu;

static uint32_t rng_state = 0x1234ABCDu;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

int main(int argc, char **argv) {
    const std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    const std::unique_ptr<Vwf_sync_fifo> top{new Vwf_sync_fifo{ctx.get()}};
    std::deque<uint32_t> model;
    unsigned long errors = 0, pushed = 0, popped = 0, saw_full = 0, saw_empty = 0, resets = 0;

    auto fail = [&](const char *what, unsigned long cycle) {
        if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycle, what);
        errors++;
    };

    top->clk = 0;
    top->rst_n = 0;
    top->s_valid = 0;
    top->s_data = 0;
    top->m_ready = 0;
    for (int i = 0; i < 4; i++) {
        top->eval();
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
    }
    top->rst_n = 1;

    const unsigned long kCycles = 200000;
    for (unsigned long cycle = 0; cycle < kCycles; cycle++) {
        // Phases of different pressure so that both full and empty are exercised.
        const unsigned phase = (cycle / 5000) % 4;
        const unsigned push_pct = (phase == 0) ? 90 : (phase == 1) ? 20 : 50;
        const unsigned pop_pct = (phase == 0) ? 20 : (phase == 1) ? 90 : (phase == 2) ? 50 : 100;
        const uint32_t data = rnd() & kMask;
        top->s_valid = (rnd() % 100) < push_pct;
        top->s_data = data;
        top->m_ready = (rnd() % 100) < pop_pct;
        // Now and then a reset of one cycle (review 05, F-01/F-04): nothing may be written or
        // offered in it, and the FIFO is empty afterwards.
        const bool in_reset = cycle > 100 && (rnd() % 1000) == 0;
        top->rst_n = !in_reset;
        top->eval();
        if (in_reset) {
            if (top->s_ready) fail("s_ready high while rst_n is low", cycle);
            if (top->m_valid) fail("m_valid high while rst_n is low", cycle);
            resets++;
            model.clear();
            top->clk = 1; top->eval();
            top->clk = 0; top->eval();
            continue;
        }

        if (top->level != model.size()) fail("level differs from the model", cycle);
        if (top->s_ready != (model.size() < kDepth)) fail("s_ready wrong", cycle);
        if (top->m_valid != !model.empty()) fail("m_valid wrong", cycle);
        if (!model.empty() && top->m_data != model.front()) fail("m_data is not the oldest word", cycle);
        if (model.size() == kDepth) saw_full++;
        if (model.empty()) saw_empty++;

        const bool push = top->s_valid && top->s_ready;
        const bool pop = top->m_valid && top->m_ready;
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
        if (pop) { model.pop_front(); popped++; }
        if (push) { model.push_back(data); pushed++; }
    }
    top->final();

    if (saw_full == 0 || saw_empty == 0) { std::printf("  error: full/empty never reached\n"); errors++; }
    if (resets < 20) { std::printf("  error: only %lu resets during the run\n", resets); errors++; }
    const bool ok = errors == 0 && pushed > 1000 && popped > 1000;
    std::printf("%s tb_wf_sync_fifo: pushed=%lu popped=%lu full_cycles=%lu empty_cycles=%lu one_cycle_resets=%lu errors=%lu\n",
                ok ? "PASS" : "FAIL", pushed, popped, saw_full, saw_empty, resets, errors);
    return ok ? 0 : 1;
}
