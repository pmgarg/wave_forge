// Verilator testbench for hdl/wf_axis_register_slice.sv (DATA_W=32).
// Random TVALID gaps and TREADY backpressure against a software queue; checks beat order,
// content (tdata, tkeep, tlast), AXI4-Stream stability of the master side and that the
// slice reaches full throughput when both sides are always ready.
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>

#include "Vwf_axis_register_slice.h"
#include "verilated.h"

struct Beat {
    uint32_t data;
    uint8_t keep;
    bool last;
    bool operator==(const Beat &o) const { return data == o.data && keep == o.keep && last == o.last; }
};

static uint32_t rng_state = 0xC0FFEE11u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

int main(int argc, char **argv) {
    const std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    const std::unique_ptr<Vwf_axis_register_slice> top{new Vwf_axis_register_slice{ctx.get()}};
    std::deque<Beat> model;
    unsigned long errors = 0, sent = 0, received = 0, full_rate_received = 0;

    auto fail = [&](const char *what, unsigned long cycle) {
        if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycle, what);
        errors++;
    };

    top->clk = 0;
    top->rst_n = 0;
    top->s_tvalid = 0;
    top->s_tdata = 0;
    top->s_tkeep = 0;
    top->s_tlast = 0;
    top->m_tready = 0;
    for (int i = 0; i < 4; i++) {
        top->eval();
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
    }
    top->rst_n = 1;

    bool have_pending = false;      // a beat is being offered on the slave side
    Beat pending{0, 0, false};
    bool m_stalled = false;         // master side showed valid without ready last cycle
    unsigned long resets = 0, dropped = 0;
    Beat m_held{0, 0, false};

    const unsigned long kCycles = 200000;
    const unsigned long kFullRateFrom = 150000;   // last quarter: no gaps, no backpressure
    for (unsigned long cycle = 0; cycle < kCycles; cycle++) {
        const bool full_rate = cycle >= kFullRateFrom;
        const unsigned phase = (cycle / 5000) % 3;
        const unsigned valid_pct = full_rate ? 100 : (phase == 0) ? 90 : (phase == 1) ? 30 : 60;
        const unsigned ready_pct = full_rate ? 100 : (phase == 0) ? 30 : (phase == 1) ? 90 : 60;

        if (!have_pending && (rnd() % 100) < valid_pct) {
            pending = Beat{rnd(), static_cast<uint8_t>(rnd() & 0xF), (rnd() & 7) == 0};
            have_pending = true;
        }
        top->s_tvalid = have_pending;
        top->s_tdata = have_pending ? pending.data : rnd();   // garbage while not valid
        top->s_tkeep = have_pending ? pending.keep : (rnd() & 0xF);
        top->s_tlast = have_pending ? pending.last : (rnd() & 1);
        top->m_tready = (rnd() % 100) < ready_pct;
        // Now and then a reset of one cycle (review 05, F-01/F-04). The source is not reset
        // with the slice: its pending beat must not be accepted in reset, so it is not lost.
        const bool in_reset = !full_rate && cycle > 100 && (rnd() % 1000) == 0;
        top->rst_n = !in_reset;
        top->eval();
        if (in_reset) {
            if (top->s_tready) fail("s_tready high while rst_n is low", cycle);
            if (top->m_tvalid) fail("m_tvalid high while rst_n is low", cycle);
            resets++;
            dropped += model.size();       // the stored beats are cleared by the reset
            model.clear();
            m_stalled = false;
            top->clk = 1; top->eval();
            top->clk = 0; top->eval();
            continue;
        }

        const Beat out{top->m_tdata, top->m_tkeep, static_cast<bool>(top->m_tlast)};
        if (m_stalled) {
            if (!top->m_tvalid) fail("m_tvalid dropped before m_tready", cycle);
            else if (!(out == m_held)) fail("master beat changed while stalled", cycle);
        }
        const bool s_fire = top->s_tvalid && top->s_tready;
        const bool m_fire = top->m_tvalid && top->m_tready;
        if (m_fire) {
            if (model.empty()) {
                fail("beat produced out of nothing", cycle);
            } else {
                if (!(out == model.front())) fail("beat content or order wrong", cycle);
                model.pop_front();
            }
            received++;
            if (cycle >= kFullRateFrom + 4) full_rate_received++;
        }
        m_stalled = top->m_tvalid && !top->m_tready;
        m_held = out;
        if (model.size() > 2) fail("more than two beats stored", cycle);

        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
        if (s_fire) {
            model.push_back(pending);
            have_pending = false;
            sent++;
        }
    }
    top->final();

    // With both sides always ready the slice must pass one beat per cycle.
    const unsigned long full_rate_cycles = kCycles - (kFullRateFrom + 4);
    if (full_rate_received != full_rate_cycles) {
        std::printf("  error: full-rate phase moved %lu beats in %lu cycles\n", full_rate_received, full_rate_cycles);
        errors++;
    }
    if (resets < 20) {
        std::printf("  error: only %lu resets during the run\n", resets);
        errors++;
    }
    const bool ok = errors == 0 && received > 1000 && sent - received - dropped <= 2;
    std::printf("%s tb_wf_axis_register_slice: sent=%lu received=%lu one_cycle_resets=%lu dropped_in_reset=%lu errors=%lu\n",
                ok ? "PASS" : "FAIL", sent, received, resets, dropped, errors);
    return ok ? 0 : 1;
}
