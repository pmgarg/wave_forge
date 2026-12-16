/* State of one EvtMonitor instance.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef EVTMONITOR_STATE_H
#define EVTMONITOR_STATE_H

#include <stdbool.h>
#include <stdint.h>

/* The generated instance embeds this struct by value, so every instance has its own
 * copy in static storage. Use fixed-size members only: counters, flags, arrays with a
 * capacity chosen at compile time. No pointers to heap memory.
 * Reach it from a hook with EvtMonitor_state_of(self). */
typedef struct {
    uint32_t seen;
    uint32_t acks;
    uint32_t bad;
} EvtMonitor_state;

#endif /* EVTMONITOR_STATE_H */
