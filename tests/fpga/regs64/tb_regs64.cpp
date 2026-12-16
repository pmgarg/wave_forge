// Review 05, F-10: 64-bit properties must be atomic for the core.
//
// Verilator testbench of the generated register block Framer_regs of the synthetic model in
// tests/fpga/fpga_support.py (read-write 64-bit properties epoch, ratio, bias; read-only 64-bit
// property samples). It drives the AXI4-Lite slave with the generated bus functional model and
// watches the core side of the block on EVERY clock cycle:
//
//   writes  software sets a 64-bit property as LO write, a random gap of 0..40 cycles (sometimes
//           with a read of the same property inside it), then HI write. On every cycle the value
//           the core sees must be either the old value or the complete new one, never a mix,
//           and it must be the new value once the HI write has been answered. A register block
//           that writes the LO word straight through shows a torn value in the gap.
//           Edge cases: LO and HI writes with random byte strobes (the LO strobes merge into
//           the shadow register, the HI strobes into the committed HI word), a HI write with no
//           LO write before it (commits the shadow, which holds the committed LO), and a
//           one- or two-cycle rst_n pulse between the LO and the HI write (the core sees the
//           reset value, never the half-written one; the shadow is reset too, so the next HI
//           write commits the reset LO word).
//   reads   the core drives `samples` with a counter whose HI word changes on every cycle.
//           Software reads LO, waits 0..40 cycles, reads HI; the pair must be a value the
//           counter held while the LO read was in progress.
//
// Arguments: seed=<n> ops=<n>. Exit 0 and a line "PASS tb_regs64: ..." on success.
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <string>

#include "VFramer_regs.h"
#include "verilated.h"
#include "wf_fpga_sim.hpp"

namespace {

using Top = VFramer_regs;

struct Wide {
    const char *name;
    uint32_t lo_offset;
    const QData *port;      // core side of the register
    uint64_t reset = 0;     // reset value (the component default)
    uint64_t committed = 0; // value the core must see
    uint64_t next = 0;      // value being written (valid while pending)
    uint32_t shadow = 0;    // model of the LO shadow register
    bool pending = false;   // LO written, HI not yet answered
};

uint32_t merge(uint32_t old, uint32_t data, unsigned strb) {
    uint32_t lanes = 0;
    for (unsigned lane = 0; lane < 4; lane++)
        if (strb & (1u << lane)) lanes |= 0xFFu << (8 * lane);
    return (old & ~lanes) | (data & lanes);
}

// Samples the core-facing outputs every cycle (after they settled, before the clock edge).
struct Monitor final : wfsim::Bfm {
    Wide *wides;
    unsigned count;
    uint64_t torn = 0, exposed = 0, samples = 0;
    bool in_reset = false;  // rst_n pulse: the reset value is allowed as well
    std::string first_error;
    Monitor(Wide *w, unsigned n) : wides(w), count(n) {}
    void drive() override {}
    void sample() override {
        for (unsigned i = 0; i < count; i++) {
            Wide &w = wides[i];
            const uint64_t v = *w.port;
            samples++;
            if (w.pending) exposed++;
            if (v == w.committed) continue;
            if (in_reset && v == w.reset) {
                w.committed = v;
                w.pending = false;
                continue;
            }
            if (w.pending && v == w.next) {     // the HI write committed both words: accept from now on
                w.committed = v;
                w.pending = false;
                continue;
            }
            torn++;
            if (first_error.empty()) {
                char buf[200];
                std::snprintf(buf, sizeof buf, "torn value of %s seen by the core: 0x%016llX (old 0x%016llX, new 0x%016llX)",
                              w.name, static_cast<unsigned long long>(v), static_cast<unsigned long long>(w.committed),
                              static_cast<unsigned long long>(w.next));
                first_error = buf;
            }
        }
    }
    void update() override {}
};

// Drives the read-only 64-bit input with a counter: HI changes every cycle, LO by kStep.
struct Counter final : wfsim::Bfm {
    QData &port;
    uint64_t cycle = 0;
    static constexpr uint64_t kBase = 0x7FFFFFF0FFFFFFF0ull;
    static constexpr uint64_t kStep = 0x0000000100000003ull;
    explicit Counter(QData &p) : port(p) {}
    uint64_t value(uint64_t c) const { return kBase + c * kStep; }
    void drive() override { port = value(cycle); }
    void sample() override {}
    void update() override { cycle++; }
};

unsigned long g_errors = 0;

void error(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void error(const char *fmt, ...) {
    if (g_errors++ >= 10) return;
    va_list ap;
    va_start(ap, fmt);
    std::printf("  error: ");
    std::vprintf(fmt, ap);
    std::printf("\n");
    va_end(ap);
}

}   // namespace

int main(int argc, char **argv) {
    uint64_t seed = 1;
    unsigned ops = 3000;
    for (int i = 1; i < argc; i++) {
        const std::string arg = argv[i];
        if (arg.rfind("seed=", 0) == 0) seed = std::strtoull(arg.c_str() + 5, nullptr, 0);
        else if (arg.rfind("ops=", 0) == 0) ops = static_cast<unsigned>(std::strtoul(arg.c_str() + 4, nullptr, 0));
        else {
            std::printf("FAIL tb_regs64: unknown argument '%s' (seed= ops=)\n", arg.c_str());
            return 1;
        }
    }
    VerilatedContext ctx;
    const std::unique_ptr<Top> top{new Top{&ctx}};
    wfsim::Harness<Top> h{top.get()};
    wfsim::Rng rng{seed};
    wfsim::AxilMaster<wfsim::sig_t<decltype(Top::s_axi_awaddr)>> axil{
        top->s_axi_awaddr, top->s_axi_awprot, top->s_axi_awvalid, top->s_axi_awready, top->s_axi_wdata, top->s_axi_wstrb,
        top->s_axi_wvalid, top->s_axi_wready, top->s_axi_bresp, top->s_axi_bvalid, top->s_axi_bready, top->s_axi_araddr,
        top->s_axi_arprot, top->s_axi_arvalid, top->s_axi_arready, top->s_axi_rdata, top->s_axi_rresp, top->s_axi_rvalid,
        top->s_axi_rready};
    axil.rng = &rng;
    Wide wides[] = {{"epoch", 0x020u, &top->prop_epoch_o}, {"ratio", 0x028u, &top->prop_ratio_o},
                    {"bias", 0x030u, &top->prop_bias_o}};
    const unsigned kWides = sizeof(wides) / sizeof(wides[0]);
    const uint32_t kSamplesLo = 0x03Cu;
    Monitor mon{wides, kWides};
    Counter counter{top->prop_samples_i};
    h.add(&counter);
    h.add(&axil);
    unsigned long writes = 0, reads = 0, pending_reads = 0;
    using ull = unsigned long long;
    auto fatal = [&](const char *what) {
        std::printf("FAIL tb_regs64: %s (cycle %llu)\n", what, static_cast<unsigned long long>(h.cycles));
        std::exit(1);
    };
    auto wr = [&](uint32_t addr, uint32_t data, unsigned strb = 0xF) {
        uint8_t resp = 0;
        if (!wfsim::axil_write(h, axil, addr, data, static_cast<uint8_t>(strb), &resp)) fatal("AXI4-Lite write timed out");
        if (resp != 0) error("write of 0x%03X answered BRESP %u", addr, resp);
    };
    auto rd = [&](uint32_t addr) {
        uint32_t data = 0;
        uint8_t resp = 0;
        if (!wfsim::axil_read(h, axil, addr, &data, &resp)) fatal("AXI4-Lite read timed out");
        if (resp != 0) error("read of 0x%03X answered RRESP %u", addr, resp);
        return data;
    };

    top->s_axi_bready = 0;
    h.reset(8);
    for (Wide &w : wides) {                           // the reset values
        w.reset = w.committed = *w.port;
        w.shadow = static_cast<uint32_t>(w.reset);
    }
    h.add(&mon);                                      // from now on: every cycle
    unsigned long strobed = 0, hi_only = 0, resets = 0;

    for (unsigned op = 0; op < ops; op++) {
        if (rng.chance(70)) {
            // ---- atomic write of a 64-bit read-write property
            Wide &w = wides[rng.below(kWides)];
            const uint64_t old = w.committed;
            const unsigned kind = rng.below(100);   // <60 full words, <80 strobed, <90 HI only, else reset in between
            const unsigned lo_strb = kind < 60 ? 0xFu : rng.below(16u), hi_strb = kind < 60 ? 0xFu : rng.below(16u);
            uint32_t lo_data, hi_data;
            do {
                lo_data = rng.next();
                hi_data = rng.next();
            } while (lo_data == static_cast<uint32_t>(old) || hi_data == static_cast<uint32_t>(old >> 32));
            const bool write_lo = kind < 80 || kind >= 90;
            if (write_lo) {
                w.shadow = merge(w.shadow, lo_data, lo_strb);
                w.next = (static_cast<uint64_t>(merge(static_cast<uint32_t>(old >> 32), hi_data, hi_strb)) << 32) | w.shadow;
                w.pending = true;
                wr(w.lo_offset, lo_data, lo_strb);
                h.run(rng.below(41u));
            }
            if (kind >= 90) {
                // rst_n pulse between the two writes: the core must go to the reset value (never the
                // half-written one), and the shadow register is reset with it.
                mon.in_reset = true;
                h.reset(1u + rng.below(2u));
                h.run(1);                    // the monitor samples the first cycle after the reset edge
                mon.in_reset = false;
                if (*w.port != w.reset || w.committed != w.reset)
                    error("%s: after a reset between LO and HI the core sees 0x%016llX, expected the reset value 0x%016llX",
                          w.name, (ull)*w.port, (ull)w.reset);
                for (Wide &x : wides) {      // every register block value is back at reset
                    x.committed = x.reset;
                    x.shadow = static_cast<uint32_t>(x.reset);
                    x.pending = false;
                }
                resets++;
            }
            const uint64_t before_hi = w.committed;
            w.next = (static_cast<uint64_t>(merge(static_cast<uint32_t>(before_hi >> 32), hi_data, hi_strb)) << 32) | w.shadow;
            const uint64_t next = w.next;
            if (write_lo && kind < 90 && rng.chance(30)) {
                // A read of the property between the two writes returns the old value, whole.
                const uint64_t lo = rd(w.lo_offset);
                const uint64_t got = lo | (static_cast<uint64_t>(rd(w.lo_offset + 4u)) << 32);
                if (got != old) error("%s: read between the LO and HI writes returned 0x%016llX, expected the old value 0x%016llX", w.name, (ull)got, (ull)old);
                pending_reads++;
                h.run(rng.below(10u));
            }
            if (write_lo && kind < 90 && !w.pending && next != old)
                error("%s: the core saw the new value 0x%016llX before the HI write (old 0x%016llX)", w.name, (ull)next, (ull)old);
            w.pending = true;
            wr(w.lo_offset + 4u, hi_data, hi_strb);
            if ((w.pending && next != before_hi) || w.committed != next || *w.port != next)
                error("%s: after the HI write the core sees 0x%016llX, expected 0x%016llX", w.name, (ull)*w.port, (ull)next);
            w.pending = false;
            w.committed = *w.port;
            const uint64_t back = static_cast<uint64_t>(rd(w.lo_offset)) | (static_cast<uint64_t>(rd(w.lo_offset + 4u)) << 32);
            if (back != next) error("%s: read-back 0x%016llX, expected 0x%016llX", w.name, (ull)back, (ull)next);
            writes++;
            if (kind >= 60 && kind < 80) strobed++;
            if (kind >= 80 && kind < 90) hi_only++;
        } else {
            // ---- read of the moving 64-bit read-only property: LO, gap, HI
            const uint64_t start = counter.cycle;
            const uint64_t lo = rd(kSamplesLo);
            const uint64_t end = counter.cycle;
            h.run(rng.below(41u));
            const uint64_t got = lo | (static_cast<uint64_t>(rd(kSamplesLo + 4u)) << 32);
            bool ok = false;
            for (uint64_t c = start; c <= end && !ok; c++) ok = counter.value(c) == got;
            if (!ok) error("torn read of samples: 0x%016llX is no value of the counter during the LO read (cycles %llu..%llu)",
                           (ull)got, (ull)start, (ull)end);
            reads++;
        }
    }
    h.run(20);
    top->final();
    if (mon.torn) {
        std::printf("  error: %s\n", mon.first_error.c_str());
        g_errors += mon.torn;
    }
    if (axil.protocol_errors) {
        std::printf("  error: AXI4-Lite handshake: %s\n", axil.first_error.c_str());
        g_errors++;
    }
    const bool ok = g_errors == 0 && writes > 0 && reads > 0 && mon.exposed > 0;
    std::printf("%s tb_regs64: writes=%lu strobed=%lu hi_only=%lu resets_between=%lu reads=%lu reads_between=%lu "
                "exposed_cycles=%llu core_samples=%llu torn=%llu cycles=%llu seed=%llu errors=%lu\n",
                ok ? "PASS" : "FAIL", writes, strobed, hi_only, resets, reads, pending_reads,
                static_cast<unsigned long long>(mon.exposed),
                static_cast<unsigned long long>(mon.samples), static_cast<unsigned long long>(mon.torn),
                static_cast<unsigned long long>(h.cycles), static_cast<unsigned long long>(seed), g_errors);
    return ok ? 0 : 1;
}
