/* State of one TrafficGenerator instance (library reference logic). Fixed size, no heap. */
#ifndef TRAFFICGENERATOR_STATE_H
#define TRAFFICGENERATOR_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t next_seq;       /* sequence number of the next PDU */
    uint32_t send_full;      /* sends refused because the link was full */
    uint32_t linger_ticks;   /* ticks since the last PDU went out */
    bool stop_requested;
} TrafficGenerator_state;

#endif /* TRAFFICGENERATOR_STATE_H */
