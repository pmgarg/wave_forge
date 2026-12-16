/* State of one PduAccelerator instance (library reference logic). Fixed size, no heap. */
#ifndef PDUACCELERATOR_STATE_H
#define PDUACCELERATOR_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t processed;   /* PDUs forwarded */
    uint32_t dropped;     /* PDUs lost because the output was full */
} PduAccelerator_state;

#endif /* PDUACCELERATOR_STATE_H */
