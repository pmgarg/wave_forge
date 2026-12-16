/* State of one Stats instance.
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef STATS_STATE_H
#define STATS_STATE_H

#include <stdbool.h>
#include <stdint.h>

/* The C++ class (Stats_logic.hpp) keeps its containers as members; this C state only
 * holds what the C side may want to see. */
typedef struct {
    uint32_t dropped;   /* summaries that could not be sent (queue full) */
} Stats_state;

#endif /* STATS_STATE_H */
