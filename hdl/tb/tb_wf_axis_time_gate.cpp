// Verilator testbench for hdl/wf_axis_time_gate.sv (DATA_W=32) (WINNF-XCVR).
// The transceiver time advances 4 ns per cycle. Directed cases: on time, start 0, late
// (forwarded and dropped), underflow (a gap in the source after release), then a random
// phase with downstream back-pressure. Checks: no beat leaves before its start time, the
// release time in m_tuser, beat order and content, and the status counters.
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <vector>

#include "Vwf_axis_time_gate.h"
#include "verilated.h"

struct Beat {
    uint32_t data;
    bool last;
    bool first;
    uint64_t start;      // start time of the packet (s_tuser of the first beat)
    unsigned gap_before; // idle source cycles before offering this beat
};

struct OutBeat {
    uint32_t data;
    bool last;
    uint64_t tuser;
    uint64_t time;       // time_ns of the cycle in which it left
};

static uint32_t rng_state = 0x5EED1234u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

static const uint64_t kNsPerCycle = 4;

struct Bench {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vwf_axis_time_gate> top;
    uint64_t cycle = 0;
    std::deque<Beat> src;
    unsigned gap_left = 0;
    bool gap_armed = false;
    std::vector<OutBeat> out;
    unsigned ready_pct = 100;
    unsigned late_pulses = 0;
    unsigned long packets_out = 0;
    unsigned long errors = 0;
    uint32_t next_data = 1;

    Bench() : top(new Vwf_axis_time_gate{ctx.get()}) {}

    uint64_t now() const { return 1000000 + cycle * kNsPerCycle; }

    void fail(const char *what) {
        if (errors < 12) std::printf("  error at cycle %llu: %s\n", (unsigned long long)cycle, what);
        errors++;
    }

    void push_packet(uint64_t start, unsigned beats, unsigned gap_at = 0, unsigned gap = 0) {
        for (unsigned i = 0; i < beats; i++) {
            src.push_back(Beat{next_data++, i + 1 == beats, i == 0, start, (gap_at != 0 && i == gap_at) ? gap : 0u});
        }
    }

    void step() {
        top->time_ns = now();
        // source: honour a gap before the head beat
        if (!src.empty() && !gap_armed) {
            gap_left = src.front().gap_before;
            gap_armed = true;
        }
        const bool offer = !src.empty() && gap_left == 0;
        top->s_tvalid = offer;
        top->s_tdata = offer ? src.front().data : rnd();
        top->s_tlast = offer ? src.front().last : (rnd() & 1);
        top->s_tkeep = 0xF;
        top->s_tuser = offer ? (src.front().first ? src.front().start : 0xDEADBEEFull) : rnd();
        top->m_tready = (rnd() % 100) < ready_pct;
        top->eval();
        const bool s_fire = offer && top->s_tready;
        const bool m_fire = top->m_tvalid && top->m_tready;
        if (m_fire) {
            out.push_back(OutBeat{static_cast<uint32_t>(top->m_tdata), static_cast<bool>(top->m_tlast), top->m_tuser, now()});
            if (top->m_tlast) packets_out++;
            if (!s_fire) fail("a beat left without being taken from the source");
        }
        if (top->late) late_pulses++;
        top->clk = 1;
        top->eval();
        top->clk = 0;
        top->eval();
        if (s_fire) {
            src.pop_front();
            gap_armed = false;
        } else if (!src.empty() && gap_left > 0) {
            gap_left--;
        }
        cycle++;
    }

    void run_until_drained(unsigned max_cycles = 100000) {
        for (unsigned i = 0; i < max_cycles && !src.empty(); i++) step();
        for (int i = 0; i < 4; i++) step();
        if (!src.empty()) fail("source not drained");
    }
};

int main(int argc, char **argv) {
    Bench b;
    b.ctx->commandArgs(argc, argv);
    auto &top = b.top;
    top->clk = 0;
    top->rst_n = 0;
    top->late_threshold_ns = 1000;
    top->drop_late = 0;
    top->s_tvalid = 0;
    top->m_tready = 0;
    for (int i = 0; i < 4; i++) {
        top->time_ns = b.now();
        top->eval();
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
    }
    top->rst_n = 1;

    // 1. On time: start 400 ns ahead (100 cycles). Nothing leaves before; the gate opens in the
    //    cycle time reaches start and forwards from the next one.
    {
        const uint64_t start = b.now() + 400;
        b.push_packet(start, 8);
        bool waited = false;
        for (int i = 0; i < 50; i++) { b.step(); waited = waited || top->waiting; }
        if (!waited) b.fail("on time: the held first beat is not reported as waiting");
        b.run_until_drained();
        if (b.out.size() != 8) b.fail("on time: not all 8 beats came out");
        else {
            if (b.out[0].time < start) b.fail("on time: a beat left before the start time");
            if (b.out[0].time > start + 2 * kNsPerCycle) b.fail("on time: the first beat left more than 2 cycles late");
            if (b.out[0].tuser < start || b.out[0].tuser > start + kNsPerCycle) b.fail("on time: release time wrong");
            for (size_t i = 0; i < 8; i++) {
                if (b.out[i].tuser != b.out[0].tuser) b.fail("on time: m_tuser not constant over the packet");
                if (b.out[i].last != (i == 7)) b.fail("on time: tlast wrong");
            }
        }
        if (top->late_count != 0 || top->packet_count != 1 || top->underflow_count != 0) b.fail("on time: counters");
    }
    // 2. Start 0: at once.
    {
        b.out.clear();
        const uint64_t t = b.now();
        b.push_packet(0, 4);
        b.run_until_drained();
        if (b.out.size() != 4 || b.out[0].time > t + 2 * kNsPerCycle) b.fail("start 0: not released at once");
        if (top->packet_count != 2 || top->late_count != 0) b.fail("start 0: counters");
    }
    // 3. Late, forwarded (drop_late = 0).
    {
        b.out.clear();
        b.push_packet(b.now() - 10000, 4);
        b.run_until_drained();
        if (b.out.size() != 4) b.fail("late forwarded: beats missing");
        if (top->late_count != 1 || b.late_pulses != 1 || top->packet_count != 3) b.fail("late forwarded: counters");
    }
    // 4. Late within the threshold is not late.
    {
        b.out.clear();
        b.push_packet(b.now() - 500, 2);
        b.run_until_drained();
        if (b.out.size() != 2 || top->late_count != 1) b.fail("inside the threshold: counted as late");
    }
    // 5. Late, dropped (drop_late = 1).
    {
        b.out.clear();
        top->drop_late = 1;
        b.push_packet(b.now() - 10000, 6);
        b.run_until_drained();
        if (!b.out.empty()) b.fail("late dropped: beats came out");
        if (top->late_count != 2 || top->dropped_count != 1 || b.late_pulses != 2) b.fail("late dropped: counters");
        top->drop_late = 0;
    }
    // 6. Underflow: a 3-cycle gap in the source after release.
    {
        b.out.clear();
        b.push_packet(b.now() + 200, 8, 4, 3);
        b.run_until_drained();
        if (b.out.size() != 8) b.fail("underflow: beats missing");
        if (top->underflow_count != 1) b.fail("underflow: not counted once");
    }
    // 7. Random phase: back-pressure, start times 0 or up to 300 ns ahead.
    {
        b.out.clear();
        b.ready_pct = 50;
        const uint32_t before = top->packet_count;
        const uint32_t under_before = top->underflow_count;
        std::vector<uint32_t> expected;
        for (int p = 0; p < 400; p++) {
            const unsigned beats = 1 + (rnd() % 12);
            const uint64_t start = (rnd() & 3) == 0 ? 0 : b.now() + (rnd() % 300);
            const uint32_t first = b.next_data;
            b.push_packet(start, beats);
            for (unsigned i = 0; i < beats; i++) expected.push_back(first + i);
            for (unsigned i = 0; i < 200 && !b.src.empty(); i++) b.step();
            // the head may be waiting for its start; let it go
            b.run_until_drained();
        }
        if (b.out.size() != expected.size()) b.fail("random: beat count");
        for (size_t i = 0; i < b.out.size() && i < expected.size(); i++) {
            if (b.out[i].data != expected[i]) { b.fail("random: order or content"); break; }
        }
        if (top->packet_count - before != 400) b.fail("random: packet count");
        if (top->underflow_count != under_before) b.fail("random: back-pressure counted as underflow");
        if (top->late_count != 2) b.fail("random: a future packet counted as late");
    }
    // 8. Reset in the middle of a held packet: the gate forgets it and the counters clear.
    {
        b.push_packet(b.now() + 100000, 3);
        for (int i = 0; i < 10; i++) b.step();
        top->rst_n = 0;
        b.step();
        top->rst_n = 1;
        if (top->packet_count != 0 || top->late_count != 0) b.fail("reset: state not cleared");
        b.src.clear();
        b.gap_armed = false;
        for (int i = 0; i < 4; i++) b.step();
        if (top->m_tvalid) b.fail("reset: output valid with no packet");
    }

    const bool ok = b.errors == 0;
    std::printf("%s tb_wf_axis_time_gate: cycles=%llu packets_out=%lu late_pulses=%u errors=%lu\n",
                ok ? "PASS" : "FAIL", (unsigned long long)b.cycle, b.packets_out, b.late_pulses, b.errors);
    top->final();
    return b.errors == 0 ? 0 : 1;
}
