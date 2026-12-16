/* State of one PduRouter instance (library reference logic). Fixed size, no heap. */
#ifndef PDUROUTER_STATE_H
#define PDUROUTER_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t routed_a;
    uint32_t routed_b;
    uint32_t dropped;   /* the chosen output was full */
} PduRouter_state;

#endif /* PDUROUTER_STATE_H */
