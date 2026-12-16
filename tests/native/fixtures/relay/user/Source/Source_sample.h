/* Test fixture: the pattern Source puts into a Sample, and the check of a returned one. */
#ifndef SOURCE_SAMPLE_H
#define SOURCE_SAMPLE_H

#include <string.h>

#include "Sample.h"

static inline void sample_fill(Sample *s, uint32_t seq)
{
    memset(s, 0, sizeof *s);
    s->seq = seq;
    s->hops = 0u;
    s->value = (int32_t)(seq * 3u) - 100;
    s->flag = (seq & 1u) != 0u;
    s->a = (int8_t)(-(int)(seq % 100u));
    s->b = (uint16_t)(seq * 257u);
    s->c = (int16_t)(1000 - (int)(seq % 2000u));
    s->d = 0x0102030405060708ull * (seq + 1u);
    s->e = -(int64_t)seq * 1000003;
    s->f = (float)seq * 0.5f;
    s->g = (double)seq / 7.0;
    for (uint32_t i = 0; i < 4u; i++) {
        s->tags[i] = (uint16_t)(seq + i * 1000u);
    }
    for (uint32_t i = 0; i < 3u; i++) {
        s->bits[i] = ((seq >> i) & 1u) != 0u;
    }
    for (uint32_t i = 0; i < 5u; i++) {
        s->raw[i] = (uint8_t)(seq * 11u + i);
    }
    s->sig[0] = (int8_t)(seq % 128u);
    s->sig[1] = (int8_t)(-(int)(seq % 128u));
    s->wide[0] = (double)seq * 1e100;
    s->wide[1] = -(double)seq * 1e-100;
    s->blob_len = (uint16_t)(seq % 17u);
    for (uint32_t i = 0; i < s->blob_len; i++) {
        s->blob[i] = (uint8_t)(seq + i * 3u);
    }
    s->tail_len = (uint16_t)(seq % 9u);
    for (uint32_t i = 0; i < s->tail_len; i++) {
        s->tail[i] = (uint8_t)(0xF0u + i);
    }
}

/* True when `got` is sample `seq` after `hops` relays that added `delta` in total. */
static inline bool sample_matches(const Sample *got, uint32_t seq, uint8_t hops, int32_t delta)
{
    Sample want;

    sample_fill(&want, seq);
    return got->seq == want.seq && got->hops == hops && got->value == want.value + delta
           && got->flag == want.flag && got->a == want.a && got->b == want.b && got->c == want.c
           && got->d == want.d && got->e == want.e
           && memcmp(&got->f, &want.f, sizeof want.f) == 0 && memcmp(&got->g, &want.g, sizeof want.g) == 0
           && memcmp(got->tags, want.tags, sizeof want.tags) == 0
           && memcmp(got->bits, want.bits, sizeof want.bits) == 0
           && memcmp(got->raw, want.raw, sizeof want.raw) == 0
           && memcmp(got->sig, want.sig, sizeof want.sig) == 0
           && memcmp(got->wide, want.wide, sizeof want.wide) == 0
           && got->blob_len == want.blob_len && memcmp(got->blob, want.blob, want.blob_len) == 0
           && got->tail_len == want.tail_len && memcmp(got->tail, want.tail, want.tail_len) == 0;
}

#endif /* SOURCE_SAMPLE_H */
