/* State of one PhyLoopback instance (reference waveform). Fixed size, no heap. */
#ifndef PHYLOOPBACK_STATE_H
#define PHYLOOPBACK_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t looped;    /* bursts returned to the receiver */
    uint32_t dropped;   /* bursts lost because the receive queue was full */
} PhyLoopback_state;

#endif /* PHYLOOPBACK_STATE_H */
