/* State of one PduFilter instance (library reference logic). Fixed size, no heap. */
#ifndef PDUFILTER_STATE_H
#define PDUFILTER_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t passed;     /* PDUs forwarded */
    uint32_t filtered;   /* PDUs dropped: destination below min_dst, or output full */
    uint32_t out_full;   /* of those, dropped because the output was full */
} PduFilter_state;

#endif /* PDUFILTER_STATE_H */
