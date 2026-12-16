/* Reviewer's check of the generated accessors against a little-endian byte image of the register window. */
#include <stdio.h>
#include <math.h>
#include "Dut_regs.h"
static unsigned char mem[4096];
static uint32_t rd(void *c, uint32_t off) { (void)c; return (uint32_t)mem[off] | (uint32_t)mem[off+1] << 8 | (uint32_t)mem[off+2] << 16 | (uint32_t)mem[off+3] << 24; }
static void wr(void *c, uint32_t off, uint32_t v) { (void)c; for (int i = 0; i < 4; i++) mem[off+i] = (unsigned char)(v >> (8*i)); }
int main(void) {
    wf_reg_io io = { rd, wr, 0 }; int bad = 0;
#define CK(c) do { if (!(c)) { printf("FAIL %s\n", #c); bad++; } } while (0)
    Dut_regs_set_w_i8(&io, -5);  CK(Dut_regs_get_w_i8(&io) == -5); CK(rd(0, DUT_REG_PROP_W_I8_OFFSET) == 0xFBu);
    Dut_regs_set_w_i16(&io, -1234); CK(Dut_regs_get_w_i16(&io) == -1234); CK(rd(0, DUT_REG_PROP_W_I16_OFFSET) == 0xFB2Eu);
    Dut_regs_set_w_i32(&io, -123456789); CK(Dut_regs_get_w_i32(&io) == -123456789);
    Dut_regs_set_w_i64(&io, -1234567890123456789LL); CK(Dut_regs_get_w_i64(&io) == -1234567890123456789LL);
    Dut_regs_set_w_u64(&io, 0x0123456789ABCDEFULL); CK(Dut_regs_get_w_u64(&io) == 0x0123456789ABCDEFULL);
    CK(rd(0, DUT_REG_PROP_W_U64_LO_OFFSET) == 0x89ABCDEFu); CK(rd(0, DUT_REG_PROP_W_U64_HI_OFFSET) == 0x01234567u);
    Dut_regs_set_w_bool(&io, true); CK(Dut_regs_get_w_bool(&io) == true); CK(rd(0, DUT_REG_PROP_W_BOOL_OFFSET) == 1u);
    Dut_regs_set_w_f32(&io, 1.5f); CK(Dut_regs_get_w_f32(&io) == 1.5f); CK(rd(0, DUT_REG_PROP_W_F32_OFFSET) == 0x3FC00000u);
    Dut_regs_set_w_f64(&io, -2.25); CK(Dut_regs_get_w_f64(&io) == -2.25); CK(rd(0, DUT_REG_PROP_W_F64_HI_OFFSET) == 0xC0020000u);
    Dut_regs_set_w_u8(&io, 0xA5); Dut_regs_set_w_u16(&io, 0xBEEF); CK(Dut_regs_get_w_u8(&io) == 0xA5); CK(Dut_regs_get_w_u16(&io) == 0xBEEF);
    wr(0, DUT_REG_CONTROL_OFFSET, 0); Dut_regs_enable(&io, true); Dut_regs_soft_reset(&io, true); CK(rd(0, DUT_REG_CONTROL_OFFSET) == 3u);
    Dut_regs_enable(&io, false); CK(rd(0, DUT_REG_CONTROL_OFFSET) == 2u);
    printf("header accessor checks: %d failed\n", bad); return bad;
}
