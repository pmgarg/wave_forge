/* State of one LoopbackPhy instance (library reference logic). Fixed size, no heap. */
#ifndef LOOPBACKPHY_STATE_H
#define LOOPBACKPHY_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t looped;      /* bursts returned to the receiver */
    uint32_t discarded;   /* bursts discarded: disabled, or the receive queue was full */
} LoopbackPhy_state;

#endif /* LOOPBACKPHY_STATE_H */
