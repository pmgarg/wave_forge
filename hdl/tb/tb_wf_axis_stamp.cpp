// Verilator testbench for hdl/wf_axis_stamp.sv (FPGA-XCVR): the TUSER time stamp of an
// AXI4-Stream master. A random source (packets of 1..6 beats, gaps between and inside packets,
// TVALID held until the handshake) and a random sink (TREADY) run against a time_ns that
// advances by 0..7 ns per cycle (sometimes not at all). Checked every cycle:
//   * from the first cycle a packet's first beat is offered to its last handshake, tuser is the
//     time_ns of that first cycle, also on the beats and in the gaps of the packet;
//   * outside packets, tuser follows time_ns;
//   * stamps never decrease from one packet to the next and equal the counter's value;
//   * back-to-back packets (first beat in the cycle after a TLAST handshake) get a new stamp;
//   * a reset in the middle of a packet drops the held stamp.
#include <cstdint>
#include <cstdio>
#include <memory>

#include "Vwf_axis_stamp.h"
#include "verilated.h"

static uint32_t rng_state = 0x9E3779B9u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

int main(int argc, char **argv) {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    ctx->commandArgs(argc, argv);
    std::unique_ptr<Vwf_axis_stamp> top{new Vwf_axis_stamp{ctx.get()}};
    unsigned long errors = 0, checks = 0, cycles = 0, packets = 0, beats = 0, back_to_back = 0, gap_checks = 0,
                  wait_checks = 0, resets = 0;
    auto check = [&](bool ok, const char *what) {
        checks++;
        if (!ok) {
            if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycles, what);
            errors++;
        }
    };

    uint64_t now = 1000;
    bool in_packet = false;       // the first beat has been offered, the last not yet taken
    uint64_t stamp = 0, last_stamp = 0;
    unsigned beats_left = 0;
    bool valid = false;
    bool last_fire_prev = false;  // a TLAST handshake in the previous cycle

    top->clk = 0; top->rst_n = 0; top->tvalid = 0; top->tready = 0; top->tlast = 0; top->time_ns = now;
    for (int i = 0; i < 3; i++) { top->clk = 1; top->eval(); top->clk = 0; top->eval(); }
    top->rst_n = 1;

    for (cycles = 0; cycles < 200000; cycles++) {
        // a reset now and then, possibly inside a packet
        const bool do_reset = cycles > 1000 && (rnd() % 20000u) == 0u;
        top->rst_n = do_reset ? 0 : 1;

        // source: start a packet or continue it; TVALID stays high until the handshake
        if (!valid) {
            if (!in_packet) {
                if ((rnd() % 4u) != 0u) {
                    beats_left = 1u + rnd() % 6u;
                    valid = true;
                }
            } else if ((rnd() % 3u) != 0u) {
                valid = true;                    // next beat of the packet after a gap
            }
        }
        top->tvalid = valid;
        top->tlast = valid && beats_left == 1u;
        top->tready = (rnd() % 3u) != 0u;
        top->time_ns = now;
        top->eval();

        const bool fire = top->tvalid && top->tready;
        if (top->rst_n) {
            if (valid && !in_packet) {
                // first offer of a first beat: the stamp is this cycle's time (combinational)
                check(top->tuser == now, "stamp is not the time of the first offer");
                check(top->tuser >= last_stamp, "stamp went back");
                if (last_fire_prev) back_to_back++;
                stamp = now;
                last_stamp = now;
                in_packet = true;
                packets++;
            } else if (in_packet) {
                check(top->tuser == stamp, "stamp not held for the whole packet");
                if (!valid) gap_checks++;
                else if (!top->tready) wait_checks++;
            } else {
                check(top->tuser == now, "tuser does not follow time_ns between packets");
            }
        }

        top->clk = 1; top->eval();
        top->clk = 0; top->eval();

        last_fire_prev = false;
        if (do_reset) {
            in_packet = false;           // the held stamp is dropped; the source restarts
            valid = false;
            resets++;
        } else if (fire) {
            beats++;
            beats_left--;
            valid = false;
            if (beats_left == 0u) {
                in_packet = false;
                last_fire_prev = true;
            }
        }
        // time: monotonic, 0..7 ns per cycle
        now += rnd() % 8u;
    }

    check(packets > 10000 && back_to_back > 100 && gap_checks > 100 && wait_checks > 100 && resets > 0,
          "the random traffic did not reach every case");
    if (errors == 0) {
        std::printf("PASS tb_wf_axis_stamp: packets=%lu beats=%lu back_to_back=%lu gap_checks=%lu wait_checks=%lu "
                    "resets=%lu checks=%lu cycles=%lu errors=0\n",
                    packets, beats, back_to_back, gap_checks, wait_checks, resets, checks, cycles);
        return 0;
    }
    std::printf("FAIL tb_wf_axis_stamp: %lu errors in %lu checks\n", errors, checks);
    return 1;
}
