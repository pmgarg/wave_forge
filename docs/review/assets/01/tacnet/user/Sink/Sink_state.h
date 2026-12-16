/* State of one Sink instance.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef SINK_STATE_H
#define SINK_STATE_H

#include <stdbool.h>
#include <stdint.h>

/* The generated instance embeds this struct by value, so every instance has its own
 * copy in static storage. Use fixed-size members only: counters, flags, arrays with a
 * capacity chosen at compile time. No pointers to heap memory.
 * Reach it from a hook with Sink_state_of(self). */
typedef struct {
    /* context `rxc` only */
    uint32_t next_seq[2];     /* next expected sequence number from mac_a (even) and mac_b (odd) */
    uint32_t frames_ok;
    bool ctl_sent;
    /* context `aux` only */
    uint32_t big_next;
    uint32_t big_ok;
    uint32_t scalars_ok;
    uint32_t scalars_last;
    uint32_t tiny_seen;
    uint8_t tiny_last;
    /* both contexts: only ever incremented through the atomic property `errors` */
} Sink_state;

#endif /* SINK_STATE_H */
