/* State of one Source instance (TacNet review waveform). */
#ifndef SOURCE_STATE_H
#define SOURCE_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    /* context `gen` only */
    uint32_t next_seq;
    uint32_t full_seen;
    /* context `aux` only */
    uint32_t big_seq;
    uint32_t scal_seq;
    uint8_t tiny;
    uint32_t slow_ticks;
} Source_state;

#endif /* SOURCE_STATE_H */
