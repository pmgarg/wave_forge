// Verilator testbench for hdl/wf_cmd_mailbox.sv (IDX_W=10, BASE=16, WORDS=4) (FPGA-XCVR task 1).
// The bench plays both software (register writes and reads, as the generated register block
// would drive them) and a core (command consumer, reply producer). Cases: reset state and
// decode, a request/reply round trip with the interrupt, 200 back-to-back commands with random
// core readiness and replies under back-pressure, the busy/overflow case, a doorbell in the
// cycle the core takes the previous command, and reply back-pressure (nothing lost).
#include <cstdint>
#include <cstdio>
#include <deque>
#include <memory>
#include <vector>

#include "Vwf_cmd_mailbox.h"
#include "verilated.h"

static const unsigned kBase = 16, kWords = 4;
enum : unsigned { STATUS = 0, DOORBELL = 1, IRQ_EN = 2, CMD_OP = 3, CMD_LEN = 4, REP_OP = 5, REP_LEN = 6, COUNT = 7, ARG = 8,
                  REP = 8 + kWords };
static const uint32_t ST_BUSY = 1, ST_OVERFLOW = 2, ST_REP_VALID = 4, ST_IRQ = 8;

static uint32_t rng_state = 0x0BADC0DEu;
static uint32_t rnd() {
    rng_state ^= rng_state << 13;
    rng_state ^= rng_state >> 17;
    rng_state ^= rng_state << 5;
    return rng_state;
}

struct Cmd {
    uint8_t op;
    uint16_t len;
    uint32_t args[kWords];
};

struct Bench {
    std::unique_ptr<VerilatedContext> ctx{new VerilatedContext};
    std::unique_ptr<Vwf_cmd_mailbox> top;
    uint64_t cycle = 0;
    unsigned long errors = 0;
    // core model
    unsigned ready_pct = 100;            // chance per cycle that the core is ready for a command
    bool echo = true;                    // answer every command with a reply
    std::deque<Cmd> taken;               // commands the core took, in order
    std::deque<Cmd> replies;             // replies the core still has to offer
    unsigned long rep_handshakes = 0;

    Bench() : top(new Vwf_cmd_mailbox{ctx.get()}) {}

    void fail(const char *what) {
        if (errors < 12) std::printf("  error at cycle %llu: %s\n", (unsigned long long)cycle, what);
        errors++;
    }

    void drive_core() {
        top->cmd_ready = (rnd() % 100) < ready_pct;
        top->rep_valid = !replies.empty();
        if (!replies.empty()) {
            const Cmd &r = replies.front();
            top->rep_op = r.op;
            top->rep_len = r.len;
            for (unsigned i = 0; i < kWords; i++) top->rep_data[i] = r.args[i];
        }
    }

    // One clock; the core model samples the handshakes of this cycle.
    void step() {
        top->eval();
        const bool cmd_fire = top->cmd_valid && top->cmd_ready;
        const bool rep_fire = top->rep_valid && top->rep_ready;
        Cmd c{};
        if (cmd_fire) {
            c.op = top->cmd_op;
            c.len = top->cmd_len;
            for (unsigned i = 0; i < kWords; i++) c.args[i] = top->cmd_args[i];
        }
        top->clk = 1;
        top->eval();
        top->clk = 0;
        top->eval();
        cycle++;
        if (cmd_fire) {
            taken.push_back(c);
            if (echo) {
                Cmd r = c;
                r.op = static_cast<uint8_t>(c.op | 0x80u);
                for (unsigned i = 0; i < kWords; i++) r.args[i] = c.args[i] + 1u;
                replies.push_back(r);
            }
        }
        if (rep_fire) {
            replies.pop_front();
            rep_handshakes++;
        }
        top->wr_en = 0;
        drive_core();
    }

    void wr(unsigned reg, uint32_t data, uint8_t strb = 0xF) {
        top->wr_en = 1;
        top->wr_idx = kBase + reg;
        top->wr_data = data;
        top->wr_strb = strb;
        step();
    }
    uint32_t rd(unsigned reg) {
        top->rd_idx = kBase + reg;
        top->eval();
        if (!top->rd_hit) fail("read of a mailbox register is not a hit");
        const uint32_t v = top->rd_data;
        step();
        return v;
    }
    void stage(const Cmd &c) {
        wr(CMD_OP, c.op);
        wr(CMD_LEN, c.len);
        for (unsigned i = 0; i < kWords; i++) wr(ARG + i, c.args[i]);
    }
    Cmd read_reply() {
        Cmd r{};
        r.op = static_cast<uint8_t>(rd(REP_OP));
        r.len = static_cast<uint16_t>(rd(REP_LEN));
        for (unsigned i = 0; i < kWords; i++) r.args[i] = rd(REP + i);
        return r;
    }
    Cmd make(uint8_t op) {
        Cmd c{};
        c.op = op;
        c.len = static_cast<uint16_t>(1u + rnd() % (4u * kWords));
        for (unsigned i = 0; i < kWords; i++) c.args[i] = rnd();
        return c;
    }
    void reset() {
        top->rst_n = 0;
        top->wr_en = 0;
        drive_core();
        for (int i = 0; i < 4; i++) step();
        top->rst_n = 1;
        step();
        taken.clear();
        replies.clear();
    }
};

static bool same(const Cmd &a, const Cmd &b, bool reply) {
    if ((reply ? static_cast<uint8_t>(a.op | 0x80u) : a.op) != b.op || a.len != b.len) return false;
    for (unsigned i = 0; i < kWords; i++)
        if ((reply ? a.args[i] + 1u : a.args[i]) != b.args[i]) return false;
    return true;
}

int main(int argc, char **argv) {
    Bench b;
    b.ctx->commandArgs(argc, argv);
    Vwf_cmd_mailbox *top = b.top.get();
    b.reset();

    // 1. Reset state and decode.
    {
        if (b.rd(STATUS) != 0) b.fail("reset: STATUS not 0");
        if (b.rd(COUNT) != 0) b.fail("reset: COUNT not 0");
        if (top->cmd_valid || top->irq) b.fail("reset: cmd_valid or irq high");
        if (!top->rep_ready) b.fail("reset: rep_ready low with no reply held");
        top->rd_idx = kBase - 1;
        top->wr_idx = kBase + 8 + 2 * kWords;
        top->eval();
        if (top->rd_hit || top->wr_hit) b.fail("decode: an index outside the mailbox is a hit");
        top->rd_idx = kBase + 8 + 2 * kWords - 1;
        top->wr_idx = kBase;
        top->eval();
        if (!top->rd_hit || !top->wr_hit) b.fail("decode: first or last mailbox register is not a hit");
        b.wr(CMD_LEN, 0xABCDu, 0x1);
        if (b.rd(CMD_LEN) != 0xCDu) b.fail("byte strobes: CMD_LEN");
        if (b.rd(DOORBELL) != 0) b.fail("DOORBELL does not read as 0");
    }
    // 2. Round trip with the interrupt.
    {
        b.ready_pct = 0;
        b.wr(IRQ_EN, 1);
        Cmd c = b.make(3);
        b.stage(c);
        b.wr(DOORBELL, 1);
        if (!(b.rd(STATUS) & ST_BUSY)) b.fail("round trip: CMD_BUSY not set after the doorbell");
        if (!top->cmd_valid) b.fail("round trip: cmd_valid low after the doorbell");
        b.ready_pct = 100;
        for (int i = 0; i < 8; i++) b.step();
        if (b.taken.size() != 1 || !same(c, b.taken.front(), false)) b.fail("round trip: the core got another command");
        const uint32_t st = b.rd(STATUS);
        if ((st & ST_BUSY) || !(st & ST_REP_VALID) || !(st & ST_IRQ)) b.fail("round trip: STATUS after the reply");
        if (!top->irq) b.fail("round trip: irq low with a reply held and IRQ_EN.REPLY");
        const Cmd r = b.read_reply();
        if (!same(c, r, true)) b.fail("round trip: reply content");
        b.wr(STATUS, ST_REP_VALID);
        if (b.rd(STATUS) != 0 || top->irq) b.fail("round trip: REP_VALID or irq not cleared by W1C");
        if (b.rd(COUNT) != 0x00010001u) b.fail("round trip: COUNT");
        b.wr(IRQ_EN, 0);
        b.taken.clear();
    }
    // 3. 200 back-to-back commands, random core readiness, replies read as they come.
    {
        b.ready_pct = 40;
        std::vector<Cmd> sent;
        std::vector<Cmd> got;
        unsigned guard = 0;
        while ((sent.size() < 200 || got.size() < 200) && guard++ < 200000) {
            if (sent.size() < 200) {
                Cmd c = b.make(static_cast<uint8_t>(sent.size() & 0x7Fu));
                b.stage(c);                                   // staged while the previous one is in flight
                while (b.rd(STATUS) & ST_BUSY) {
                    if (b.rd(STATUS) & ST_REP_VALID) {
                        got.push_back(b.read_reply());
                        b.wr(STATUS, ST_REP_VALID);
                    }
                }
                b.wr(DOORBELL, 1);
                sent.push_back(c);
            }
            if (b.rd(STATUS) & ST_REP_VALID) {
                got.push_back(b.read_reply());
                b.wr(STATUS, ST_REP_VALID);
            }
        }
        if (b.taken.size() != 200) b.fail("back to back: the core did not take 200 commands");
        for (size_t i = 0; i < b.taken.size() && i < sent.size(); i++)
            if (!same(sent[i], b.taken[i], false)) { b.fail("back to back: command order or content"); break; }
        if (got.size() != 200) b.fail("back to back: not 200 replies");
        for (size_t i = 0; i < got.size() && i < sent.size(); i++)
            if (!same(sent[i], got[i], true)) { b.fail("back to back: reply order or content"); break; }
        if (b.rd(STATUS) & ST_OVERFLOW) b.fail("back to back: overflow although software waited for !BUSY");
        b.taken.clear();
    }
    // 4. Busy and overflow: a second doorbell while the core does not take the first.
    {
        b.ready_pct = 0;
        b.echo = false;
        b.wr(IRQ_EN, 2);
        Cmd first = b.make(10), second = b.make(11);
        b.stage(first);
        b.wr(DOORBELL, 1);
        b.stage(second);
        b.wr(DOORBELL, 1);
        uint32_t st = b.rd(STATUS);
        if (!(st & ST_BUSY) || !(st & ST_OVERFLOW)) b.fail("overflow: STATUS does not show BUSY and OVERFLOW");
        if (!top->irq) b.fail("overflow: irq low with IRQ_EN.OVERFLOW");
        b.wr(STATUS, ST_OVERFLOW);
        st = b.rd(STATUS);
        if (!(st & ST_BUSY) || (st & ST_OVERFLOW) || top->irq) b.fail("overflow: W1C of OVERFLOW");
        b.ready_pct = 100;
        for (int i = 0; i < 4; i++) b.step();
        if (b.taken.size() != 1 || !same(first, b.taken.front(), false)) b.fail("overflow: the posted command was replaced");
        b.wr(IRQ_EN, 0);
        b.taken.clear();
    }
    // 5. Doorbell in the cycle the core takes the previous command: accepted, no overflow.
    {
        b.ready_pct = 0;
        Cmd first = b.make(20), second = b.make(21);
        b.stage(first);
        b.wr(DOORBELL, 1);
        b.stage(second);
        b.ready_pct = 100;              // the core is ready in the doorbell cycle below
        top->cmd_ready = 1;
        b.wr(DOORBELL, 1);
        b.ready_pct = 100;
        for (int i = 0; i < 4; i++) b.step();
        if (b.rd(STATUS) & ST_OVERFLOW) b.fail("same cycle: overflow although the previous command left");
        if (b.taken.size() != 2 || !same(first, b.taken[0], false) || !same(second, b.taken[1], false))
            b.fail("same cycle: commands lost or reordered");
        b.taken.clear();
    }
    // 6. Reply back-pressure: two replies offered, software frees late; nothing lost.
    {
        b.echo = true;
        b.ready_pct = 100;
        Cmd a = b.make(30), c = b.make(31);
        b.stage(a);
        b.wr(DOORBELL, 1);
        b.stage(c);
        while (b.rd(STATUS) & ST_BUSY) {}
        b.wr(DOORBELL, 1);
        for (int i = 0; i < 50; i++) b.step();
        if (b.replies.size() != 1 || top->rep_ready) b.fail("back-pressure: the second reply did not wait");
        Cmd r1 = b.read_reply();
        b.wr(STATUS, ST_REP_VALID);
        for (int i = 0; i < 4; i++) b.step();
        Cmd r2 = b.read_reply();
        b.wr(STATUS, ST_REP_VALID);
        if (!same(a, r1, true) || !same(c, r2, true)) b.fail("back-pressure: reply content or order");
    }

    const bool ok = b.errors == 0;
    std::printf("%s tb_wf_cmd_mailbox: cycles=%llu replies=%lu errors=%lu\n", ok ? "PASS" : "FAIL",
                (unsigned long long)b.cycle, b.rep_handshakes, b.errors);
    top->final();
    return ok ? 0 : 1;
}
