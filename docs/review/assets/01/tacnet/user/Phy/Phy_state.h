/* State of one Phy instance.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef PHY_STATE_H
#define PHY_STATE_H

#include <stdbool.h>
#include <stdint.h>

/* The generated instance embeds this struct by value, so every instance has its own
 * copy in static storage. Use fixed-size members only: counters, flags, arrays with a
 * capacity chosen at compile time. No pointers to heap memory.
 * Reach it from a hook with Phy_state_of(self). */
typedef struct {
    uint32_t loops;
    uint32_t lost;
} Phy_state;

#endif /* PHY_STATE_H */
