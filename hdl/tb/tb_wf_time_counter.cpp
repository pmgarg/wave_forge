// Verilator testbench for hdl/wf_time_counter.sv (WINNF-TIME).
// Checks the count against a fixed-point software model every cycle (Q8.24 increment, carry
// across the 32-bit boundary, rate changes without a jump), LOAD only while disabled, the
// atomic TIME_LO/TIME_HI latch, PPS capture through the synchroniser, strobe capture, the
// one-shot alarm, STATUS write-1-to-clear, VERSION and reset.
#include <cstdint>
#include <cstdio>
#include <memory>

#include "Vwf_time_counter.h"
#include "verilated.h"

typedef unsigned __int128 u128;

enum { TIME_LO = 0, TIME_HI, INCR, CTRL, LOAD_LO, LOAD_HI, PPS_LO, PPS_HI, STB_LO, STB_HI, ALARM_LO, ALARM_HI, STATUS,
       VERSION };

static uint32_t rng_state = 0x2468ACE1u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

struct Tb {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vwf_time_counter> top;
    unsigned long errors = 0, cycles = 0;
    // software model: {time, frac} as a 88-bit value
    u128 acc = 0;
    uint32_t incr = 0x04000000u;
    bool enabled = false;
    uint64_t last_pre_edge = 0;   // time_ns seen before the most recent posedge

    Tb() { top.reset(new Vwf_time_counter{ctx.get()}); }
    uint64_t model_time() const { return (uint64_t)(acc >> 24); }
    void fail(const char *what) {
        if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycles, what);
        errors++;
    }
    // One clock: checks the count against the model, then advances both.
    void tick() {
        top->eval();
        last_pre_edge = top->time_ns;
        if (enabled && top->time_ns != model_time()) fail("time_ns differs from the model");
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
        if (enabled) acc = (acc + incr) & ((((u128)1) << 88) - 1);
        cycles++;
    }
    void write(unsigned addr, uint32_t data) {
        top->reg_addr = addr; top->reg_wr = 1; top->reg_wdata = data;
        tick();
        top->reg_wr = 0;
    }
    uint32_t read(unsigned addr) {
        top->reg_addr = addr; top->reg_rd = 1;
        top->eval();
        uint32_t v = top->reg_rdata;
        tick();
        top->reg_rd = 0;
        return v;
    }
    uint64_t read64(unsigned lo) {
        uint32_t l = read(lo);
        uint32_t h = read(lo + 1);
        return ((uint64_t)h << 32) | l;
    }
};

int main(int argc, char **argv) {
    Tb tb;
    tb.ctx->commandArgs(argc, argv);
    auto &top = tb.top;
    unsigned long pps_checks = 0, strobe_checks = 0, alarm_checks = 0, latch_checks = 0, rate_changes = 0;

    top->clk = 0; top->rst_n = 0; top->pps_in = 0; top->strobe_in = 0;
    top->reg_addr = 0; top->reg_wr = 0; top->reg_rd = 0; top->reg_wdata = 0;
    for (int i = 0; i < 4; i++) tb.tick();
    top->rst_n = 1;
    tb.tick();

    // after reset: stopped at 0, reset increment, version
    if (top->time_ns != 0 || top->time_running) tb.fail("not stopped at 0 after reset");
    if (tb.read(INCR) != 0x04000000u) tb.fail("INCR reset value");
    if (tb.read(VERSION) != 0x57540001u) tb.fail("VERSION");

    // LOAD near the 32-bit boundary, then run
    const uint64_t start = 0x00000001FFFFF000ull;
    tb.write(LOAD_LO, (uint32_t)start);
    tb.write(LOAD_HI, (uint32_t)(start >> 32));
    tb.write(CTRL, 0x2);              // LOAD while disabled
    top->eval();
    if (top->time_ns != start) tb.fail("LOAD did not set the count");
    tb.acc = (u128)start << 24;
    tb.enabled = true;
    tb.write(CTRL, 0x1);              // ENABLE (the model advances from the next edge)
    tb.acc = (u128)top->time_ns << 24; // the enabling edge did not count yet
    for (int i = 0; i < 2000; i++) tb.tick();   // crosses 2^33 boundary region with carries

    // LOAD while enabled is ignored (terminal time is never stepped)
    tb.write(CTRL, 0x3);
    for (int i = 0; i < 10; i++) tb.tick();

    // atomic latch: many LO/HI pairs, also across a low-word wrap
    for (int k = 0; k < 400; k++) {
        top->reg_addr = TIME_LO; top->reg_rd = 1; top->eval();
        uint64_t at_read = top->time_ns;
        uint32_t lo = top->reg_rdata;
        tb.tick();
        top->reg_rd = 0;
        for (unsigned w = rnd() % 5; w > 0; w--) tb.tick();   // HI may come later
        uint32_t hi = tb.read(TIME_HI);
        if ((((uint64_t)hi << 32) | lo) != at_read) tb.fail("TIME_LO/TIME_HI pair is not one count");
        latch_checks++;
        if (k == 200) {               // jump the model and the counter close to a low-word wrap
            tb.write(CTRL, 0x0); tb.enabled = false;
            uint64_t near = 0x00000005FFFFFF00ull;
            tb.write(LOAD_LO, (uint32_t)near); tb.write(LOAD_HI, (uint32_t)(near >> 32));
            tb.write(CTRL, 0x2);
            tb.write(CTRL, 0x1);
            tb.acc = (u128)top->time_ns << 24; tb.enabled = true;
        }
    }

    // rate changes without a jump: random increments around 4 ns
    for (int k = 0; k < 200; k++) {
        uint32_t inc = 0x03F00000u + (rnd() % 0x00200000u);
        top->reg_addr = INCR; top->reg_wr = 1; top->reg_wdata = inc;
        tb.tick();                    // this edge still used the old increment
        top->reg_wr = 0;
        tb.incr = inc;
        rate_changes++;
        for (unsigned w = 1 + rnd() % 50; w > 0; w--) tb.tick();
    }
    tb.write(INCR, 0x04000000u); tb.incr = 0x04000000u;

    // PPS: ignored while PPS_EN is 0, captured through the synchroniser when enabled
    top->pps_in = 1; for (int i = 0; i < 6; i++) tb.tick();
    top->pps_in = 0; for (int i = 0; i < 6; i++) tb.tick();
    if (tb.read(STATUS) & 1u) tb.fail("PPS captured while PPS_EN is 0");
    tb.write(CTRL, 0x5);              // ENABLE | PPS_EN
    for (int n = 0; n < 20; n++) {
        for (unsigned w = 3 + rnd() % 40; w > 0; w--) tb.tick();
        top->pps_in = 1;
        uint64_t seen[3];
        for (int i = 0; i < 3; i++) { tb.tick(); seen[i] = tb.last_pre_edge; }
        // the pin is sampled at the first edge; the capture is the count 2 cycles later
        uint64_t cap = tb.read64(PPS_LO);
        if (cap != seen[2]) tb.fail("PPS capture is not the count two cycles after the pin edge");
        if (!(tb.read(STATUS) & 1u)) tb.fail("STATUS.PPS not set");
        tb.write(STATUS, 0x1);
        if (tb.read(STATUS) & 1u) tb.fail("STATUS.PPS not cleared by writing 1");
        for (unsigned w = 3 + rnd() % 10; w > 0; w--) tb.tick();
        top->pps_in = 0;
        pps_checks++;
    }

    // strobe: captured in the cycle of its rising edge
    for (int n = 0; n < 50; n++) {
        for (unsigned w = 1 + rnd() % 20; w > 0; w--) tb.tick();
        top->strobe_in = 1;
        tb.tick();
        uint64_t at = tb.last_pre_edge;
        for (unsigned w = rnd() % 3; w > 0; w--) tb.tick();   // held high: one capture only
        top->strobe_in = 0;
        if (tb.read64(STB_LO) != at) tb.fail("strobe capture");
        if (!(tb.read(STATUS) & 2u)) tb.fail("STATUS.STROBE not set");
        tb.write(STATUS, 0x2);
        strobe_checks++;
    }

    // alarm: one pulse in the cycle after the count reaches ALARM; the arm bit clears
    for (int n = 0; n < 20; n++) {
        top->eval();
        uint64_t when = top->time_ns + 400 + (rnd() % 4000);
        tb.write(ALARM_LO, (uint32_t)when);
        tb.write(ALARM_HI, (uint32_t)(when >> 32));
        tb.write(CTRL, 0x9);          // ENABLE | ALARM_ARM
        unsigned pulses = 0;
        uint64_t hit_pre = 0;
        uint64_t prev_pre = 0;
        for (int i = 0; i < 2000; i++) {
            top->eval();
            if (top->alarm) { pulses++; hit_pre = prev_pre; }
            tb.tick();
            prev_pre = tb.last_pre_edge;
        }
        if (pulses != 1) tb.fail("alarm did not pulse exactly once");
        if (hit_pre < when || hit_pre >= when + 4) tb.fail("alarm not at the first count >= ALARM");
        if ((tb.read(CTRL) & 0x8u) != 0) tb.fail("ALARM_ARM not cleared");
        if (!(tb.read(STATUS) & 4u)) tb.fail("STATUS.ALARM not set");
        tb.write(STATUS, 0x4);
        if (tb.read(STATUS) != 0) tb.fail("STATUS not clear");
        alarm_checks++;
    }

    // a long run: the count never decreases
    uint64_t prev = top->time_ns;
    for (int i = 0; i < 100000; i++) {
        tb.tick();
        if (top->time_ns < prev) tb.fail("count went backwards");
        prev = top->time_ns;
    }

    // reset in the middle: back to stopped at 0
    tb.enabled = false;
    top->rst_n = 0; tb.tick(); top->rst_n = 1; top->eval();
    if (top->time_ns != 0 || top->time_running || top->alarm) tb.fail("reset did not clear the counter");
    tb.top->final();

    const bool ok = tb.errors == 0 && latch_checks >= 400 && pps_checks >= 20 && strobe_checks >= 50 && alarm_checks >= 20;
    std::printf("%s tb_wf_time_counter: cycles=%lu latch_pairs=%lu rate_changes=%lu pps=%lu strobes=%lu alarms=%lu errors=%lu\n",
                ok ? "PASS" : "FAIL", tb.cycles, latch_checks, rate_changes, pps_checks, strobe_checks, alarm_checks,
                tb.errors);
    return ok ? 0 : 1;
}
