/* Checks the mailbox accessors of the generated EchoCore_regs.h against a software model of
 * hdl/wf_cmd_mailbox.sv (tests/fpga/test_fpga_mailbox.py builds and runs it, FPGA-XCVR).
 * Prints "PASS mbox_header checks=N" or the first failures, exit code 0 or 1. */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "EchoCore_regs.h"

#define IDX(off) ((off) / 4u)

typedef struct {
    uint32_t regs[64];
    bool busy, overflow, rep_valid;
    uint32_t irq_en;
    unsigned writes;       /* register writes seen */
    unsigned doorbells;
    uint32_t posted_op, posted_len, posted_args[ECHOCORE_MBOX_WORDS];
} model;

static uint32_t m_read(void *ctx, uint32_t off)
{
    model *m = (model *)ctx;
    if (off == ECHOCORE_REG_MBOX_STATUS_OFFSET) {
        bool irq = (m->rep_valid && (m->irq_en & 1u)) || (m->overflow && (m->irq_en & 2u));
        return (m->busy ? 1u : 0u) | (m->overflow ? 2u : 0u) | (m->rep_valid ? 4u : 0u) | (irq ? 8u : 0u);
    }
    if (off == ECHOCORE_REG_MBOX_DOORBELL_OFFSET) return 0u;
    return m->regs[IDX(off) % 64u];
}

static void m_write(void *ctx, uint32_t off, uint32_t v)
{
    model *m = (model *)ctx;
    m->writes++;
    if (off == ECHOCORE_REG_MBOX_STATUS_OFFSET) {
        if (v & 2u) m->overflow = false;
        if (v & 4u) m->rep_valid = false;
        return;
    }
    if (off == ECHOCORE_REG_MBOX_DOORBELL_OFFSET) {
        if (!(v & 1u)) return;
        m->doorbells++;
        if (m->busy) {
            m->overflow = true;
            return;
        }
        m->busy = true;
        m->posted_op = m->regs[IDX(ECHOCORE_REG_MBOX_CMD_OP_OFFSET)];
        m->posted_len = m->regs[IDX(ECHOCORE_REG_MBOX_CMD_LEN_OFFSET)];
        for (unsigned w = 0; w < ECHOCORE_MBOX_WORDS; w++) {
            m->posted_args[w] = m->regs[IDX(ECHOCORE_REG_MBOX_CMD_ARG0_OFFSET) + w];
        }
        return;
    }
    if (off == ECHOCORE_REG_MBOX_IRQ_EN_OFFSET) m->irq_en = v;
    m->regs[IDX(off) % 64u] = v;
}

static unsigned checks, failures;
#define CHECK(c)                                                                \
    do {                                                                        \
        checks++;                                                               \
        if (!(c)) {                                                             \
            failures++;                                                         \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c);                 \
        }                                                                       \
    } while (0)

static void hold_reply(model *m, uint32_t op, uint32_t len, const uint8_t *bytes)
{
    for (unsigned w = 0; w < ECHOCORE_MBOX_WORDS; w++) {
        uint32_t word = 0;
        for (unsigned b = 0; b < 4u; b++) {
            unsigned i = 4u * w + b;
            word |= (uint32_t)(i < len && bytes ? bytes[i] : 0u) << (8u * b);
        }
        m->regs[IDX(ECHOCORE_REG_MBOX_REP_DATA0_OFFSET) + w] = word;
    }
    m->regs[IDX(ECHOCORE_REG_MBOX_REP_OP_OFFSET)] = op;
    m->regs[IDX(ECHOCORE_REG_MBOX_REP_LEN_OFFSET)] = len;
    m->rep_valid = true;
}

int main(void)
{
    static model m;
    wf_reg_io io = {m_read, m_write, &m};
    uint8_t req[16], rep[ECHOCORE_MBOX_MAX_BYTES], small[8];
    uint8_t op = 0xEE;
    uint32_t len = 0xEEEE;

    /* layout */
    CHECK(ECHOCORE_MBOX_WORDS == 5u && ECHOCORE_MBOX_MAX_BYTES == 20u);
    CHECK(ECHOCORE_MBOX_OP_CTL_ECHO == 0u && ECHOCORE_MBOX_OP_CTL_POKE == 1u);
    CHECK(ECHOCORE_MBOX_REP_CTL_ECHO_REPLY == 0u);
    CHECK(ECHOCORE_REG_MBOX_CMD_ARG0_OFFSET == ECHOCORE_REG_MBOX_STATUS_OFFSET + 32u);
    CHECK(ECHOCORE_REG_MBOX_REP_DATA0_OFFSET == ECHOCORE_REG_MBOX_CMD_ARG0_OFFSET + 4u * ECHOCORE_MBOX_WORDS);

    /* post: little-endian packing, doorbell last */
    for (unsigned i = 0; i < sizeof req; i++) req[i] = (uint8_t)(0x10u + i);
    CHECK(EchoCore_mbox_post(&io, ECHOCORE_MBOX_OP_CTL_ECHO, req, sizeof req) == 0);
    CHECK(m.busy && m.doorbells == 1u && m.posted_op == 0u && m.posted_len == 16u);
    CHECK(m.posted_args[0] == 0x13121110u && m.posted_args[3] == 0x1F1E1D1Cu);
    CHECK(m.writes == 2u + 4u + 1u);

    /* busy: nothing written, no doorbell, no overflow */
    unsigned writes = m.writes;
    CHECK(EchoCore_mbox_post(&io, ECHOCORE_MBOX_OP_CTL_POKE, req, 2u) == 1);
    CHECK(m.writes == writes && m.doorbells == 1u && !m.overflow);
    m.busy = false;                                  /* the core takes the command */

    /* odd length: partial last word, upper bytes zero */
    CHECK(EchoCore_mbox_post(&io, ECHOCORE_MBOX_OP_CTL_POKE, req, 2u) == 0);
    CHECK(m.posted_op == 1u && m.posted_len == 2u && (m.regs[IDX(ECHOCORE_REG_MBOX_CMD_ARG0_OFFSET)] == 0x1110u));
    m.busy = false;

    /* bad lengths are refused before any write */
    writes = m.writes;
    CHECK(EchoCore_mbox_post(&io, 0u, req, 0u) == -1);
    CHECK(EchoCore_mbox_post(&io, 0u, rep, ECHOCORE_MBOX_MAX_BYTES + 1u) == -1);
    CHECK(EchoCore_mbox_post(&io, 0u, NULL, 4u) == -1);
    CHECK(m.writes == writes);
    /* the largest message fits */
    memset(rep, 0xA5, sizeof rep);
    CHECK(EchoCore_mbox_post(&io, 0u, rep, ECHOCORE_MBOX_MAX_BYTES) == 0);
    CHECK(m.posted_args[ECHOCORE_MBOX_WORDS - 1u] == 0xA5A5A5A5u);
    m.busy = false;

    /* take: none held */
    CHECK(EchoCore_mbox_take_reply(&io, &op, rep, sizeof rep, &len) == 1);
    CHECK(op == 0xEE && len == 0xEEEEu);

    /* take: a 20-byte reply */
    uint8_t want[20];
    for (unsigned i = 0; i < sizeof want; i++) want[i] = (uint8_t)(0xC0u + i);
    hold_reply(&m, 0u, 20u, want);
    memset(rep, 0, sizeof rep);
    CHECK(EchoCore_mbox_take_reply(&io, &op, rep, sizeof rep, &len) == 0);
    CHECK(op == 0u && len == 20u && memcmp(rep, want, 20u) == 0 && !m.rep_valid);

    /* take: too long for the caller's buffer: stays held, op/len reported (peek) */
    hold_reply(&m, 0u, 20u, want);
    CHECK(EchoCore_mbox_take_reply(&io, &op, small, sizeof small, &len) == -1);
    CHECK(op == 0u && len == 20u && m.rep_valid);
    CHECK(EchoCore_mbox_take_reply(&io, &op, NULL, 0u, &len) == -1 && len == 20u && m.rep_valid);
    /* a reply longer than the mailbox (a broken core) is never copied */
    m.regs[IDX(ECHOCORE_REG_MBOX_REP_LEN_OFFSET)] = 0x1000u + ECHOCORE_MBOX_MAX_BYTES + 4u;
    CHECK(EchoCore_mbox_take_reply(&io, &op, rep, 0xFFFFu, &len) == -1 && len == ECHOCORE_MBOX_MAX_BYTES + 0x1004u);
    EchoCore_mbox_free_reply(&io);
    CHECK(!m.rep_valid);
    /* an empty reply */
    hold_reply(&m, 0u, 0u, NULL);
    CHECK(EchoCore_mbox_take_reply(&io, &op, NULL, 0u, &len) == 0 && len == 0u && !m.rep_valid);

    /* overflow is sticky until cleared */
    m.busy = true;
    m_write(&m, ECHOCORE_REG_MBOX_DOORBELL_OFFSET, 1u);
    CHECK(m.overflow);
    CHECK((EchoCore_mbox_status(&io) & ECHOCORE_MBOX_STATUS_OVERFLOW) != 0u);
    CHECK(EchoCore_mbox_clear_overflow(&io));
    CHECK(!EchoCore_mbox_clear_overflow(&io));

    /* irq enable keeps the two defined bits */
    EchoCore_mbox_irq_enable(&io, 0xFFFFFFFFu);
    CHECK(m.irq_en == 3u);
    hold_reply(&m, 0u, 4u, want);
    CHECK((EchoCore_mbox_status(&io) & ECHOCORE_MBOX_STATUS_IRQ) != 0u);
    EchoCore_mbox_irq_enable(&io, 0u);
    CHECK((EchoCore_mbox_status(&io) & ECHOCORE_MBOX_STATUS_IRQ) == 0u);

    if (failures == 0u) {
        printf("PASS mbox_header checks=%u\n", checks);
        return 0;
    }
    printf("FAILED mbox_header %u of %u checks\n", failures, checks);
    return 1;
}
