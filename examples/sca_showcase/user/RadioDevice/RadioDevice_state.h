/* State of one RadioDevice instance (showcase user logic). */
#ifndef RADIODEVICE_STATE_H
#define RADIODEVICE_STATE_H

#include <stdint.h>

/* Every hook of the device runs in its one context (`io`). */
typedef struct {
    uint32_t tuned_khz;        /* 0 until a tune request was accepted */
    uint32_t looped;           /* frames sent back */
    uint32_t untuned;          /* frames that arrived before the radio was tuned (discarded) */
    uint32_t not_returned;     /* frames that could not be sent back (return queue full or disconnected) */
    uint32_t refused_tunes;    /* tune requests outside the channel */
} RadioDevice_state;

#endif /* RADIODEVICE_STATE_H */
