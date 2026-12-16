/* Shared test patterns of the TacNet review waveform (reviewer-written user code). */
#ifndef TACNET_PATTERN_H
#define TACNET_PATTERN_H

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "Frame.h"
#include "Big.h"
#include "AllScalars.h"

#define TACNET_CTL_ARG (-(INT64_C(1) << 40) - 7)

static inline void tacnet_fill_frame(Frame *f, uint32_t seq)
{
    f->seq = seq;
    f->src = 0;
    f->payload_len = (uint16_t)(1u + seq % 200u);
    for (uint16_t i = 0; i < f->payload_len; i++) {
        f->payload[i] = (uint8_t)(seq + i);
    }
    f->tags[0] = seq;
    f->tags[1] = ~seq;
    f->tags[2] = seq * 3u;
    f->tags[3] = 0xdeadbeefu;
}

static inline bool tacnet_check_frame(const Frame *f)
{
    if (f->payload_len != (uint16_t)(1u + f->seq % 200u)) {
        return false;
    }
    for (uint16_t i = 0; i < f->payload_len; i++) {
        if (f->payload[i] != (uint8_t)(f->seq + i)) {
            return false;
        }
    }
    return f->tags[0] == f->seq && f->tags[1] == ~f->seq && f->tags[2] == f->seq * 3u && f->tags[3] == 0xdeadbeefu;
}

static inline void tacnet_fill_big(Big *b, uint32_t seq)
{
    b->seq = seq;
    b->data_len = (uint16_t)(3000u - (seq * 37u) % 500u);
    for (uint16_t i = 0; i < b->data_len; i++) {
        b->data[i] = (uint8_t)(seq * 7u + i);
    }
    for (uint32_t i = 0; i < 256u; i++) {
        b->samples[i] = (float)seq + (float)i * 0.5f;
    }
}

static inline bool tacnet_check_big(const Big *b)
{
    if (b->data_len != (uint16_t)(3000u - (b->seq * 37u) % 500u)) {
        return false;
    }
    for (uint16_t i = 0; i < b->data_len; i++) {
        if (b->data[i] != (uint8_t)(b->seq * 7u + i)) {
            return false;
        }
    }
    for (uint32_t i = 0; i < 256u; i++) {
        if (b->samples[i] != (float)b->seq + (float)i * 0.5f) {
            return false;
        }
    }
    return true;
}

static inline void tacnet_fill_scalars(AllScalars *m, uint32_t seq)
{
    memset(m, 0, sizeof *m);
    m->a_u8 = 0xffu;
    m->a_u16 = 0xffffu;
    m->a_u32 = seq;
    m->a_u64 = UINT64_C(0xfedcba9876543210);
    m->a_i8 = INT8_MIN;
    m->a_i16 = INT16_MIN;
    m->a_i32 = INT32_MIN;
    m->a_i64 = INT64_MIN;
    m->a_bool = true;
    m->a_f32 = -1.5f;
    m->a_f64 = -1.0e-300;
    m->blob_len = (uint16_t)(seq % 101u);
    for (uint16_t i = 0; i < m->blob_len; i++) {
        m->blob[i] = (uint8_t)(0xa5u ^ i);
    }
    for (int i = 0; i < 8; i++) {
        m->arr[i] = (int16_t)(-1000 * i);
    }
    m->flags[0] = true;
    m->flags[1] = false;
    m->flags[2] = true;
    m->wide[0] = 1.0e300;
    m->wide[1] = -0.0;
}

static inline bool tacnet_check_scalars(const AllScalars *m)
{
    if (m->a_u8 != 0xffu || m->a_u16 != 0xffffu || m->a_u64 != UINT64_C(0xfedcba9876543210)) {
        return false;
    }
    if (m->a_i8 != INT8_MIN || m->a_i16 != INT16_MIN || m->a_i32 != INT32_MIN || m->a_i64 != INT64_MIN) {
        return false;
    }
    if (!m->a_bool || m->a_f32 != -1.5f || m->a_f64 != -1.0e-300) {
        return false;
    }
    if (m->blob_len != (uint16_t)(m->a_u32 % 101u)) {
        return false;
    }
    for (uint16_t i = 0; i < m->blob_len; i++) {
        if (m->blob[i] != (uint8_t)(0xa5u ^ i)) {
            return false;
        }
    }
    for (int i = 0; i < 8; i++) {
        if (m->arr[i] != (int16_t)(-1000 * i)) {
            return false;
        }
    }
    return m->flags[0] && !m->flags[1] && m->flags[2] && m->wide[0] == 1.0e300 && m->wide[1] == 0.0;
}

#endif /* TACNET_PATTERN_H */
