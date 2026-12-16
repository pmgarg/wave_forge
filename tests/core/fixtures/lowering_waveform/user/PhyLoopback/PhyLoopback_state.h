/* State of one PhyLoopback instance (reference waveform). Fixed size, no heap. */
#ifndef PHYLOOPBACK_STATE_H
#define PHYLOOPBACK_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t looped;    /* bursts returned to the receiver */
    uint32_t dropped;   /* bursts lost because the receive queue was full */
    uint32_t tunes;     /* RadioControl requests answered */
    uint32_t reply_failures;   /* TuneAck replies the reply connection did not take */
} PhyLoopback_state;

#endif /* PHYLOOPBACK_STATE_H */
