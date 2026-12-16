// Verilator testbench for hdl/wf_axis_msg_out.sv (FPGA-XCVR), built with BYTES=19, DEPTH=4,
// DATA_W=32 (5 beats, 3 bytes in the last). Random messages are pushed with random gaps while
// TREADY toggles at random; every packet must carry one message's bytes in order with TKEEP
// 1111 ... 0111 and TLAST on the fifth beat; TDATA/TKEEP/TLAST must not change while TVALID
// waits; s_ready must fall when DEPTH messages are queued; level counts them; a reset empties
// the queue.
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <vector>

#include "Vwf_axis_msg_out.h"
#include "verilated.h"

static const unsigned kBytes = 19, kDepth = 4, kBeats = 5;

static uint32_t rng_state = 0xC0FFEE11u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

int main(int argc, char **argv) {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    std::unique_ptr<Vwf_axis_msg_out> top{new Vwf_axis_msg_out{ctx.get()}};
    unsigned long errors = 0, cycles = 0, sent = 0, received = 0, full_cycles = 0, stalls = 0, resets = 0;
    auto fail = [&](const char *what) {
        if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycles, what);
        errors++;
    };
    std::deque<std::vector<uint8_t>> expect;
    std::vector<uint8_t> pending(kBytes), got;
    bool have_pending = false;
    bool prev_stall = false;
    uint32_t prev_data = 0, prev_keep = 0, prev_last = 0;

    auto set_msg = [&](const std::vector<uint8_t> &m) {
        for (unsigned w = 0; w < (kBytes + 3) / 4; w++) {
            uint32_t word = 0;
            for (unsigned b = 0; b < 4 && 4 * w + b < kBytes; b++) word |= (uint32_t)m[4 * w + b] << (8 * b);
            top->s_msg[w] = word;
        }
    };

    top->clk = 0; top->rst_n = 0; top->s_valid = 0; top->m_tready = 0;
    for (int i = 0; i < 3; i++) { top->clk = 1; top->eval(); top->clk = 0; top->eval(); }
    top->rst_n = 1;

    for (cycles = 0; cycles < 100000; cycles++) {
        const bool do_reset = cycles > 100 && (rnd() % 25000u) == 0u;
        if (!have_pending && (rnd() % 3u) == 0u) {
            for (auto &b : pending) b = (uint8_t)rnd();
            have_pending = true;
        }
        top->rst_n = do_reset ? 0 : 1;
        top->s_valid = have_pending;
        set_msg(pending);
        top->m_tready = (cycles / 2000) % 3 == 0 ? 0 : ((rnd() % 4u) != 0u);   // long stalls fill the queue
        top->eval();
        if (!do_reset) {
            if (top->level >= kDepth) {
                full_cycles++;
                if (top->s_ready) fail("s_ready high with DEPTH messages queued");
            }
            if (prev_stall && top->m_tvalid &&
                (top->m_tdata != prev_data || top->m_tkeep != prev_keep || top->m_tlast != prev_last))
                fail("output changed while TVALID waited for TREADY");
        }
        const bool push = !do_reset && top->s_valid && top->s_ready;
        const bool fire = !do_reset && top->m_tvalid && top->m_tready;
        if (fire) {
            const unsigned beat = (unsigned)got.size() / 4;
            const uint32_t want_keep = beat + 1 < kBeats ? 0xFu : 0x7u;
            if (top->m_tkeep != want_keep) fail("TKEEP");
            if ((top->m_tlast != 0) != (beat + 1 == kBeats)) fail("TLAST");
            for (unsigned b = 0; b < 4; b++)
                if (top->m_tkeep & (1u << b)) got.push_back((uint8_t)(top->m_tdata >> (8 * b)));
            if (top->m_tlast) {
                if (expect.empty()) fail("a packet that was never pushed");
                else if (got != expect.front()) fail("packet content or order");
                if (!expect.empty()) expect.pop_front();
                got.clear();
                received++;
            }
        }
        prev_stall = top->m_tvalid && !top->m_tready;
        prev_data = top->m_tdata; prev_keep = top->m_tkeep; prev_last = top->m_tlast;
        if (push) {
            expect.push_back(pending);
            have_pending = false;
            sent++;
        }
        top->clk = 1; top->eval(); top->clk = 0; top->eval();
        if (do_reset) {
            expect.clear();
            got.clear();
            prev_stall = false;
            resets++;
            top->rst_n = 1;
            top->eval();
            if (top->level != 0 || top->m_tvalid) fail("reset did not empty the queue");
        }
    }
    if (sent < 5000 || received + kDepth < sent - expect.size() || full_cycles == 0 || resets == 0)
        fail("the random traffic did not reach every case");
    if (errors == 0) {
        std::printf("PASS tb_wf_axis_msg_out: sent=%lu received=%lu full_cycles=%lu resets=%lu cycles=%lu errors=0\n", sent,
                    received, full_cycles, resets, cycles);
        return 0;
    }
    std::printf("FAIL tb_wf_axis_msg_out: %lu errors\n", errors);
    return 1;
}
