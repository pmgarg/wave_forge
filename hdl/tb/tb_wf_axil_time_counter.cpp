// Verilator testbench for hdl/wf_axil_time_counter.sv (FPGA-XCVR): the PL time counter behind
// an AXI4-Lite slave, as the generated PL top instantiates it.
// Built twice (see Makefile):
//   TB_COUPLED=1  HOST_COUPLED=1: the count advances by adv_ns per cycle (host-coupled simulation),
//                 TIME_INCR has no effect;
//   TB_COUPLED=0  HOST_COUPLED=0, RESET_INCR=TB_RESET_INCR: the count advances by TIME_INCR,
//                 adv_ns is ignored.
// Every cycle the count is compared with a software model. Also checked: VERSION and INCR reset
// value through AXI4-Lite, SLVERR for indices >= 14 and for writes without all four strobes
// (nothing changes), W before AW, B and R back-pressure, a read and a write in the same cycle
// (ARREADY waits for the register port), the TIME_LO/TIME_HI latch across a 32-bit carry, LOAD
// refused while the counter runs, and reset.
// FPGA-XCVR: the PPS_CAP and STROBE_CAP pairs through AXI4-Lite with a second capture (another
// high word) landing between the LO and the HI read, or in the LO read's AR cycle: the pair must
// be the first capture (version 1, which returned the live HI word, fails). The software
// accessors of the generated include/wf_pl_time_regs.h (staged by the Makefile from the FPGA
// backend's templates) are used for the pairs, the load and the alarm.
#include <cstdint>
#include <cstdio>
#include <memory>

#include "Vwf_axil_time_counter.h"
#include "verilated.h"
#include "wf_pl_time_regs.h"

#ifndef TB_COUPLED
#define TB_COUPLED 1
#endif
#ifndef TB_RESET_INCR
#define TB_RESET_INCR 0x04000000u
#endif
#ifndef TB_NAME
#define TB_NAME tb_wf_axil_time_counter
#endif
#define TB_STR2(x) #x
#define TB_STR(x) TB_STR2(x)

typedef unsigned __int128 u128;

enum { TIME_LO = 0, TIME_HI, INCR, CTRL, LOAD_LO, LOAD_HI, PPS_LO, PPS_HI, STB_LO, STB_HI, ALARM_LO, ALARM_HI, STATUS,
       VERSION };
enum { OKAY = 0, SLVERR = 2 };

static uint32_t rng_state = 0x1357BDF1u;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

struct Tb {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vwf_axil_time_counter> top;
    unsigned long errors = 0, cycles = 0, checks = 0, stalls = 0;
    u128 acc = 0;                 // model: {time, frac}
    uint32_t incr = TB_RESET_INCR;
    bool incr_pending = false;    // an INCR write in flight: takes effect with its BVALID edge
    uint32_t incr_next = 0;
    bool random_adv = true;
    uint64_t ar_time = 0;         // model time in the cycle the last AR was accepted
    // capture model: strobe in the cycle of its rising edge; PPS through a 2-flop synchroniser
    bool stb_prev = false, pps_s0 = false, pps_s1 = false, pps_prev = false, pps_en = false;
    uint64_t stb_cap = 0, pps_cap = 0;
    unsigned long stb_caps = 0, pps_caps = 0;
    uint64_t time_lo_at = 0;      // model time of the last TIME_LO read made through the accessors

    Tb() { top.reset(new Vwf_axil_time_counter{ctx.get()}); }
    uint64_t model_time() const { return (uint64_t)(acc >> 24); }
    void fail(const char *what) {
        if (errors < 10) std::printf("  error at cycle %lu: %s\n", cycles, what);
        errors++;
    }
    void check(bool ok, const char *what) {
        checks++;
        if (!ok) fail(what);
    }
    uint32_t next_adv() {
        if (!random_adv) return 0u;
        uint32_t r = rnd();
        if ((r & 0xFFu) == 0u) return 0xFFFFFFFFu;     // the largest step the coupler drives
        if ((r & 0x7u) == 0u) return 0u;               // no host time elapsed
        return (r >> 8) % 5000u;
    }
    // One clock. Before the edge: drive adv_ns, compare the count with the model, note an AR
    // handshake. After the edge: advance the model when the counter was running.
    void tick() {
        const uint32_t adv = next_adv();
        top->adv_ns = adv;
        top->eval();
        const bool running = top->time_running;
        if (running) check(top->time_ns == model_time(), "time_ns differs from the model");
        if (top->s_axi_arvalid && top->s_axi_arready) ar_time = top->time_ns;
        if (top->s_axi_arvalid && !top->s_axi_arready && !top->s_axi_rvalid) stalls++;
        if (top->strobe_in && !stb_prev) { stb_cap = top->time_ns; stb_caps++; }
        if (pps_en && pps_s1 && !pps_prev) { pps_cap = top->time_ns; pps_caps++; }
        stb_prev = top->strobe_in;
        pps_prev = pps_s1;
        pps_s1 = pps_s0;
        pps_s0 = top->pps_in;
        const bool bvalid_before = top->s_axi_bvalid;
        top->clk = 1; top->eval();
        top->clk = 0; top->eval();
        if (running) {
#if TB_COUPLED
            acc = (acc + ((u128)adv << 24)) & ((((u128)1) << 88) - 1);
#else
            acc = (acc + incr) & ((((u128)1) << 88) - 1);
#endif
        }
        if (incr_pending && !bvalid_before && top->s_axi_bvalid) {
            incr = incr_next;     // the counter took the new increment at this edge
            incr_pending = false;
        }
        cycles++;
    }
    // AXI4-Lite write; w_first sends W `skew` cycles before AW (or AW first when false).
    // b_wait: cycles BREADY stays low after BVALID.
    unsigned write(unsigned idx, uint32_t data, unsigned strb = 0xF, bool w_first = false, unsigned skew = 0,
                   unsigned b_wait = 0) {
        bool aw_done = false, w_done = false;
        unsigned n = 0;
        top->s_axi_bready = 0;
        while (!(aw_done && w_done)) {
            top->s_axi_awvalid = !aw_done && (!w_first || n >= skew);
            top->s_axi_awaddr = idx * 4u;
            top->s_axi_wvalid = !w_done && (w_first || n >= skew);
            top->s_axi_wdata = data;
            top->s_axi_wstrb = strb;
            top->eval();
            const bool aw_fire = top->s_axi_awvalid && top->s_axi_awready;
            const bool w_fire = top->s_axi_wvalid && top->s_axi_wready;
            tick();
            aw_done |= aw_fire;
            w_done |= w_fire;
            if (++n > 100) { fail("write not accepted"); break; }
        }
        top->s_axi_awvalid = 0;
        top->s_axi_wvalid = 0;
        for (n = 0; !top->s_axi_bvalid && n < 100; n++) tick();
        for (unsigned k = 0; k < b_wait; k++) {
            const unsigned resp = top->s_axi_bresp;
            tick();
            check(top->s_axi_bvalid && top->s_axi_bresp == resp, "BVALID or BRESP changed while BREADY was low");
        }
        const unsigned resp = top->s_axi_bresp;
        check(top->s_axi_bvalid, "no write response");
        top->s_axi_bready = 1;
        tick();
        top->s_axi_bready = 0;
        return resp;
    }
    uint32_t read(unsigned idx, unsigned *resp_out = nullptr, unsigned r_wait = 0) {
        top->s_axi_arvalid = 1;
        top->s_axi_araddr = idx * 4u;
        top->s_axi_rready = 0;
        unsigned n = 0;
        for (;;) {
            top->eval();
            const bool fire = top->s_axi_arready;
            tick();
            if (fire) break;
            if (++n > 100) { fail("read not accepted"); break; }
        }
        top->s_axi_arvalid = 0;
        for (n = 0; !top->s_axi_rvalid && n < 100; n++) tick();
        const uint32_t data = top->s_axi_rdata;
        const unsigned resp = top->s_axi_rresp;
        for (unsigned k = 0; k < r_wait; k++) {
            tick();
            check(top->s_axi_rvalid && top->s_axi_rdata == data && top->s_axi_rresp == resp,
                  "R channel changed while RREADY was low");
        }
        top->s_axi_rready = 1;
        tick();
        top->s_axi_rready = 0;
        if (resp_out) *resp_out = resp;
        return data;
    }
    void reset() {
        top->rst_n = 0;
        for (int i = 0; i < 3; i++) tick();
        top->rst_n = 1;
        tick();
        acc = 0;
        incr = TB_RESET_INCR;
    }
    void load(uint64_t value) {
        check(write(LOAD_LO, (uint32_t)value) == OKAY, "LOAD_LO write");
        check(write(LOAD_HI, (uint32_t)(value >> 32)) == OKAY, "LOAD_HI write");
        check(write(CTRL, 0x2u) == OKAY, "CTRL.LOAD write");
        acc = (u128)value << 24;
        check(top->time_ns == value, "LOAD did not set the count");
    }
};

// wf_reg_io over the testbench's AXI4-Lite master (byte offsets, OKAY expected)
static uint32_t io_read32(void *ctx, uint32_t off) {
    Tb *tb = static_cast<Tb *>(ctx);
    unsigned resp = 0;
    const uint32_t v = tb->read(off / 4u, &resp);
    tb->check(resp == OKAY, "accessor read answered SLVERR");
    if (off == WF_PL_TIME_REG_TIME_LO) tb->time_lo_at = tb->ar_time;
    return v;
}
static void io_write32(void *ctx, uint32_t off, uint32_t v) {
    Tb *tb = static_cast<Tb *>(ctx);
    tb->check(tb->write(off / 4u, v) == OKAY, "accessor write answered SLVERR");
}

int main(int argc, char **argv) {
    Tb tb;
    tb.ctx->commandArgs(argc, argv);
    auto &top = tb.top;
    unsigned resp = 0;

    top->clk = 0; top->pps_in = 0; top->strobe_in = 0; top->adv_ns = 0;
    top->s_axi_awvalid = 0; top->s_axi_wvalid = 0; top->s_axi_bready = 0; top->s_axi_arvalid = 0; top->s_axi_rready = 0;
    top->s_axi_awprot = 0; top->s_axi_arprot = 0;
    tb.reset();

    // identity and reset values
    tb.check(tb.read(VERSION, &resp) == WF_PL_TIME_VERSION_VALUE && resp == OKAY, "VERSION");
    tb.check(tb.read(INCR, &resp) == TB_RESET_INCR && resp == OKAY, "INCR reset value");
    tb.check(top->time_ns == 0 && !top->time_running, "counter idle after reset");

    // decode errors: SLVERR, reads return 0, writes change nothing
    for (unsigned idx : {14u, 15u, 16u, 255u, 1023u}) {
        tb.check(tb.read(idx, &resp) == 0u && resp == SLVERR, "read of an unmapped index");
        tb.check(tb.write(idx, 0xFFFFFFFFu) == SLVERR, "write of an unmapped index");
    }
    tb.check(tb.write(LOAD_LO, 0x11111111u) == OKAY, "LOAD_LO");
    for (unsigned strb : {0x0u, 0x1u, 0x3u, 0x7u, 0xEu, 0x8u}) {
        tb.check(tb.write(LOAD_LO, 0xDEADBEEFu, strb) == SLVERR, "partial write answers SLVERR");
    }
    tb.check(tb.read(LOAD_LO) == 0x11111111u, "a refused write changed LOAD_LO");
    tb.check(tb.read(CTRL) == 0u && tb.read(ALARM_LO) == 0u, "unmapped writes reached a register");

    // W before AW, AW before W, B back-pressure, R back-pressure
    tb.check(tb.write(LOAD_HI, 0xA5A5A5A5u, 0xF, true, 3) == OKAY, "W before AW");
    tb.check(tb.read(LOAD_HI) == 0xA5A5A5A5u, "W before AW value");
    tb.check(tb.write(LOAD_HI, 0x5A5A5A5Au, 0xF, false, 4, 5) == OKAY, "AW before W with B back-pressure");
    tb.check(tb.read(LOAD_HI, &resp, 6) == 0x5A5A5A5Au && resp == OKAY, "R back-pressure");

    // load near a 32-bit carry, run, and check every cycle
    // Placed so that the low word wraps during the latch checks below.
#if TB_COUPLED
    const uint64_t start = 0x00000001FFFFC000ull;      // random adv_ns: many carries anyway
#else
    const uint64_t start = 0x0000000200000000ull - 33000u;   // ~31300 ns pass before the latch checks
#endif
    tb.load(start);
    tb.check(tb.write(CTRL, 0x1u) == OKAY, "enable");
    for (int i = 0; i < 3000; i++) tb.tick();
    tb.check(top->time_running, "counter running");
#if TB_COUPLED
    // the increment register does not move a host-coupled count
    tb.check(tb.write(INCR, 0x7F000000u) == OKAY, "INCR write");
    for (int i = 0; i < 500; i++) tb.tick();
#else
    // a rate change without a jump
    tb.incr_pending = true;
    tb.incr_next = 0x02800000u;
    tb.check(tb.write(INCR, 0x02800000u) == OKAY, "INCR write");
    tb.check(!tb.incr_pending, "INCR write not seen");
    for (int i = 0; i < 500; i++) tb.tick();   // adv_ns keeps changing and is ignored
#endif

    // TIME_LO latches TIME_HI: the pair is the count of the AR cycle, also across a carry
    unsigned latch_checks = 0;
    (void)tb.read(TIME_LO);
    const uint32_t hi_first = tb.read(TIME_HI);
    uint32_t hi_last = hi_first;
    for (int i = 0; i < 400; i++) {
        const uint32_t lo = tb.read(TIME_LO);
        const uint64_t at = tb.ar_time;
        for (unsigned k = 0; k < (rnd() % 5u); k++) tb.tick();
        const uint32_t hi = tb.read(TIME_HI);
        tb.check(lo == (uint32_t)at && hi == (uint32_t)(at >> 32), "TIME_LO/TIME_HI pair is not one count");
        hi_last = hi;
        latch_checks++;
    }
    tb.check(hi_last != hi_first, "the latch checks did not cross a carry into TIME_HI");

    // capture tear through AXI4-Lite, and the accessors of wf_pl_time_regs.h
    const wf_reg_io io{io_read32, io_write32, &tb};
    tb.check(wf_pl_time_version_ok(&io), "accessor VERSION");
    tb.check(!wf_pl_time_load(&io, 0u), "wf_pl_time_load accepted a running counter");
    unsigned tear_checks = 0;
    for (int n = 0; n < 40; n++) {
        const bool pps = (n & 1) != 0;
        const bool in_ar_cycle = (n & 2) != 0;   // the second capture's edge is the LO read's AR cycle
        const unsigned lo_reg = pps ? PPS_LO : STB_LO;
#if TB_COUPLED
        const uint64_t before_carry = 200000u;
#else
        const uint64_t before_carry = 200u;
#endif
        const uint64_t value = (((uint64_t)(n + 3)) << 32) - before_carry;
        wf_pl_time_write_ctrl(&io, 0u);
        tb.check(wf_pl_time_load(&io, value), "wf_pl_time_load refused a stopped counter");
        tb.acc = (u128)value << 24;
        tb.check(top->time_ns == value, "wf_pl_time_load did not set the count");
        wf_pl_time_write_ctrl(&io, WF_PL_TIME_CTRL_ENABLE | WF_PL_TIME_CTRL_PPS_EN);
        tb.pps_en = true;
        for (int i = 0; i < 4; i++) tb.tick();
        // first capture
        const unsigned long before = pps ? tb.pps_caps : tb.stb_caps;
        if (pps) top->pps_in = 1; else top->strobe_in = 1;
        for (int i = 0; i < 4; i++) tb.tick();
        top->pps_in = 0; top->strobe_in = 0;
        for (int i = 0; i < 4; i++) tb.tick();
        tb.check((pps ? tb.pps_caps : tb.stb_caps) == before + 1, "tear test: first capture missing");
        const uint64_t cap1 = pps ? tb.pps_cap : tb.stb_cap;
        // past the carry into the high word
        for (int i = 0; i < 100000 && (top->time_ns >> 32) == (cap1 >> 32); i++) tb.tick();
        tb.check((top->time_ns >> 32) != (cap1 >> 32), "tear test: no carry");
        uint32_t lo = 0;
        if (in_ar_cycle) {
            // pin high so that the capture edge is the cycle the AR is accepted (ARREADY is high)
            if (pps) { top->pps_in = 1; tb.tick(); tb.tick(); } else { top->strobe_in = 1; }
            lo = tb.read(lo_reg);
        } else {
            lo = tb.read(lo_reg);
            for (unsigned w = rnd() % 3; w > 0; w--) tb.tick();
            if (pps) top->pps_in = 1; else top->strobe_in = 1;
            for (int i = 0; i < 4; i++) tb.tick();
        }
        top->pps_in = 0; top->strobe_in = 0;
        for (unsigned w = rnd() % 3; w > 0; w--) tb.tick();
        const uint32_t hi = tb.read(lo_reg + 1);
        const uint64_t cap2 = pps ? tb.pps_cap : tb.stb_cap;
        tb.check((cap2 >> 32) != (cap1 >> 32), "tear test: the second capture has the same high word");
        tb.check((((uint64_t)hi << 32) | lo) == cap1, pps ? "PPS_CAP pair torn by a capture between its LO and HI reads"
                                                           : "STROBE_CAP pair torn by a capture between its LO and HI reads");
        const uint64_t next = pps ? wf_pl_time_read_pps_capture(&io) : wf_pl_time_read_strobe_capture(&io);
        tb.check(next == cap2, "the next capture pair (accessor) is not the second capture");
        const uint32_t sbit = pps ? WF_PL_TIME_STATUS_PPS : WF_PL_TIME_STATUS_STROBE;
        tb.check((wf_pl_time_read_status(&io) & sbit) != 0u, "tear test: STATUS bit not set");
        wf_pl_time_clear_status(&io, sbit);
        tb.check((wf_pl_time_read_status(&io) & sbit) == 0u, "tear test: STATUS bit not cleared");
        tear_checks++;
    }
    // accessor reads of the count follow the model
    for (int i = 0; i < 20; i++) {
        const uint64_t now = wf_pl_time_read_now(&io);
        tb.check(now == tb.time_lo_at, "wf_pl_time_read_now is not the count of its TIME_LO read");
        for (unsigned w = rnd() % 40; w > 0; w--) tb.tick();
    }
    // the alarm accessor: keeps ENABLE and PPS_EN, fires once, the arm bit clears
    {
        tb.random_adv = false;     // host-coupled: hold the count while arming (a step can be 4.3 s)
        const uint64_t when = wf_pl_time_read_now(&io) + 20000u;
        wf_pl_time_arm_alarm(&io, when);
        tb.check(wf_pl_time_read_ctrl(&io) == (WF_PL_TIME_CTRL_ENABLE | WF_PL_TIME_CTRL_PPS_EN | WF_PL_TIME_CTRL_ALARM_ARM),
                 "wf_pl_time_arm_alarm CTRL");
        tb.random_adv = true;
        unsigned pulses = 0;
        for (int i = 0; i < 100000 && pulses == 0; i++) {
            top->eval();
            if (top->alarm) pulses++;
            tb.tick();
        }
        tb.check(pulses == 1 && top->time_ns >= when, "alarm armed by the accessor did not fire");
        tb.check(wf_pl_time_read_ctrl(&io) == (WF_PL_TIME_CTRL_ENABLE | WF_PL_TIME_CTRL_PPS_EN), "ALARM_ARM not cleared");
        tb.check((wf_pl_time_read_status(&io) & WF_PL_TIME_STATUS_ALARM) != 0u, "STATUS.ALARM");
        wf_pl_time_clear_status(&io, WF_PL_TIME_STATUS_ALARM);
    }

    // LOAD while running is refused: no step
    {
        tb.check(tb.write(LOAD_LO, 0u) == OKAY && tb.write(LOAD_HI, 0u) == OKAY, "LOAD regs");
        tb.check(tb.write(CTRL, 0x3u) == OKAY, "CTRL ENABLE|LOAD");   // model keeps counting
        for (int i = 0; i < 50; i++) tb.tick();
        tb.check(tb.model_time() > start, "LOAD while running stepped the count");
    }

    // a read and a write offered in the same cycle: the read waits for the register port. Odd
    // rounds read another register than the one written, so a read served through the write's
    // register address shows up.
    tb.check(tb.write(ALARM_HI, 0x0BADF00Du) == OKAY, "ALARM_HI");
    uint32_t alarm_lo = tb.read(ALARM_LO);
    for (int i = 0; i < 60; i++) {
        const unsigned rd_idx = (i & 1) ? ALARM_HI : ALARM_LO;
        top->s_axi_awvalid = 1; top->s_axi_awaddr = ALARM_LO * 4u;
        top->s_axi_wvalid = 1;  top->s_axi_wdata = 0x1000u + (uint32_t)i; top->s_axi_wstrb = 0xF;
        top->s_axi_arvalid = 0; top->s_axi_araddr = rd_idx * 4u;
        top->s_axi_bready = 1;  top->s_axi_rready = 1;
        const int ar_delay = i % 3;     // 1: AR offered in the cycle the write reaches the counter
        bool aw = false, w = false, ar = false, b = false, r = false;
        uint32_t rdata = 0;
        for (int n = 0; n < 20 && !(b && r); n++) {
            if (n == ar_delay && !ar) top->s_axi_arvalid = 1;
            top->eval();
            const bool aw_f = top->s_axi_awvalid && top->s_axi_awready;
            const bool w_f = top->s_axi_wvalid && top->s_axi_wready;
            const bool ar_f = top->s_axi_arvalid && top->s_axi_arready;
            if (top->s_axi_bvalid) b = true;
            if (top->s_axi_rvalid) { r = true; rdata = top->s_axi_rdata; }
            tb.tick();
            if (aw_f) { aw = true; top->s_axi_awvalid = 0; }
            if (w_f) { w = true; top->s_axi_wvalid = 0; }
            if (ar_f) { ar = true; top->s_axi_arvalid = 0; }
        }
        top->s_axi_bready = 0; top->s_axi_rready = 0;
        tb.check(aw && w && ar && b && r, "concurrent read and write did not both complete");
        if (rd_idx == ALARM_HI) {
            tb.check(rdata == 0x0BADF00Du, "concurrent read of another register returned the written one");
        } else {
            // served either before the write reaches the counter or after it
            tb.check(rdata == 0x1000u + (uint32_t)i || rdata == alarm_lo,
                     "concurrent read returned neither the old nor the new value");
        }
        alarm_lo = 0x1000u + (uint32_t)i;
        tb.tick();
    }
    tb.check(tb.read(ALARM_LO) == 0x1000u + 59u, "last concurrent write");

    // reset stops and clears the counter
    tb.reset();
    tb.check(top->time_ns == 0 && !top->time_running && tb.read(CTRL) == 0u, "reset");
    tb.check(tb.read(PPS_HI) == 0u && tb.read(STB_HI) == 0u && tb.read(TIME_HI) == 0u, "HI latches not cleared by reset");
    tb.check(tb.read(INCR) == TB_RESET_INCR, "INCR back to its reset value");

    if (tb.stalls == 0) tb.fail("no read was ever held off by a write (concurrent test did not exercise the stall)");
    if (tear_checks != 40) tb.fail("not every capture tear round ran");
    if (tb.errors == 0) {
        std::printf("PASS %s: coupled=%d checks=%lu latch_checks=%u capture_tear_checks=%u read_stalls=%lu cycles=%lu errors=0\n",
                    TB_STR(TB_NAME), TB_COUPLED, tb.checks, latch_checks, tear_checks, tb.stalls, tb.cycles);
        return 0;
    }
    std::printf("FAIL %s: %lu errors in %lu checks\n", TB_STR(TB_NAME), tb.errors, tb.checks);
    return 1;
}
