/* State of one Mac instance (TacNet review waveform). */
#ifndef MAC_STATE_H
#define MAC_STATE_H

#include <stdbool.h>
#include <stdint.h>

#include "Frame.h"

#define MAC_FIFO_CAP 16u

typedef struct {
    /* context `fwd` only */
    Frame fifo[MAC_FIFO_CAP];
    uint32_t head;
    uint32_t count;
    uint32_t forwarded;
    uint32_t overflow;
    /* context `mgmt` only */
    uint32_t beacons;
} Mac_state;

#endif /* MAC_STATE_H */
