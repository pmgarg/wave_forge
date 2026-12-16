// Verilator testbench for hdl/wf_divu.sv (FPGA-XCVR), built with N=64, D=32.
// Checks quotient and remainder against C++ for edge operands (0, 1, all ones, divisor larger
// than the dividend, powers of two) and random operands of every magnitude; the division takes N
// cycles; a start while busy is ignored; a new start in the cycle after done; division by zero
// (quotient all ones, remainder the low bits, flag set, done after one cycle); reset mid-division.
#include <cstdint>
#include <cstdio>
#include <memory>

#include "Vwf_divu.h"
#include "verilated.h"

static uint64_t rng_state = 0x9E3779B97F4A7C15ull;
static uint64_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 7;
    rng_state ^= rng_state << 17;
    return rng_state;
}

int main(int argc, char **argv) {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    std::unique_ptr<Vwf_divu> top{new Vwf_divu{ctx.get()}};
    unsigned long errors = 0, divisions = 0, cycles = 0, zero_divs = 0, ignored_starts = 0;
    auto fail = [&](const char *what, uint64_t a, uint64_t b) {
        if (errors < 10) std::printf("  error at cycle %lu: %s (dividend %llu divisor %llu)\n", cycles, what,
                                     (unsigned long long)a, (unsigned long long)b);
        errors++;
    };
    auto tick = [&]() {
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
        cycles++;
    };

    top->clk = 0; top->rst_n = 0; top->start = 0; top->dividend = 0; top->divisor = 0;
    for (int i = 0; i < 3; i++) tick();
    top->rst_n = 1;
    tick();

    // one division; returns the number of cycles from start to done
    auto divide = [&](uint64_t a, uint32_t b, bool poke_while_busy) -> unsigned {
        top->eval();
        if (top->busy) fail("busy before start", a, b);
        top->dividend = a; top->divisor = b; top->start = 1;
        tick();
        top->start = 0;
        unsigned n = 1;
        while (!top->done && n < 200) {
            if (poke_while_busy && n == 5) {
                top->start = 1; top->dividend = ~a; top->divisor = b ^ 0x5Au;   // must be ignored
                ignored_starts++;
            }
            tick();
            top->start = 0;
            n++;
        }
        if (!top->done) { fail("no done", a, b); return n; }
        divisions++;
        if (b == 0) {
            zero_divs++;
            if (top->quotient != ~0ull || top->remainder != (uint32_t)a || !top->div_by_zero) fail("division by zero", a, b);
            if (n != 2) fail("division by zero takes one cycle", a, b);
        } else {
            if (top->quotient != a / b || top->remainder != a % b) fail("wrong result", a, b);
            if (top->div_by_zero) fail("div_by_zero set", a, b);
            if (n != 65) fail("division does not take N cycles", a, b);
        }
        return n;
    };

    const uint64_t edge_a[] = {0ull, 1ull, 2ull, 999ull, 1000ull, 0xFFFFFFFFull, 0x100000000ull, 0x7FFFFFFFFFFFFFFFull,
                               0x8000000000000000ull, ~0ull, 2400000499ull + 500ull, 1000000000ull * 512ull};
    const uint32_t edge_b[] = {1u, 2u, 3u, 500u, 1000u, 655360u, 1000000u, 0x7FFFFFFFu, 0x80000000u, 0xFFFFFFFFu, 0u};
    for (uint64_t a : edge_a)
        for (uint32_t b : edge_b) divide(a, b, false);
    for (int i = 0; i < 20000; i++) {
        const uint64_t a = rnd() >> (rnd() % 64u);
        uint32_t b = (uint32_t)(rnd() >> (32u + rnd() % 32u));
        if ((i & 63) == 0) b = 0;
        divide(a, b, (i % 7) == 0);
    }
    // the result holds until the next start
    divide(123456789012345ull, 1000u, false);
    for (int i = 0; i < 10; i++) tick();
    if (top->quotient != 123456789012ull || top->remainder != 345u) fail("result not held", 0, 0);
    // reset mid-division
    top->dividend = 77; top->divisor = 7; top->start = 1;
    tick();
    top->start = 0;
    for (int i = 0; i < 10; i++) tick();
    top->rst_n = 0;
    tick();
    top->rst_n = 1;
    top->eval();
    if (top->busy || top->done) fail("reset did not stop the division", 77, 7);
    divide(77, 7, false);

    if (errors == 0) {
        std::printf("PASS tb_wf_divu: divisions=%lu zero_divs=%lu ignored_starts=%lu cycles=%lu errors=0\n", divisions,
                    zero_divs, ignored_starts, cycles);
        return 0;
    }
    std::printf("FAIL tb_wf_divu: %lu errors\n", errors);
    return 1;
}
