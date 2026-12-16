/* Test fixture: the samples of block `seq` (shared by Radio and Sink). */
#ifndef RADIO_SAMPLES_H
#define RADIO_SAMPLES_H

#include <stdint.h>

static inline int16_t radio_sample_i(uint32_t seq, uint32_t i)
{
    return (int16_t)(int32_t)((seq * 100u + i) & 0x7FFFu);
}

static inline uint16_t radio_count(uint32_t seq)
{
    return (uint16_t)(1u + (seq * 7u) % 64u);
}

#endif /* RADIO_SAMPLES_H */
