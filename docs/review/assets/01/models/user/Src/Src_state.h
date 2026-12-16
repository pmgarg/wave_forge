/* State of one Src instance.
 *
 * Created once by WaveForge for model Mini. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef SRC_STATE_H
#define SRC_STATE_H

#include <stdbool.h>
#include <stdint.h>

/* The generated instance embeds this struct by value, so every instance has its own
 * copy in static storage. Use fixed-size members only: counters, flags, arrays with a
 * capacity chosen at compile time. No pointers to heap memory.
 * Reach it from a hook with Src_state_of(self). */
typedef struct {
    uint32_t reserved;   /* replace with your fields */
} Src_state;

#endif /* SRC_STATE_H */
