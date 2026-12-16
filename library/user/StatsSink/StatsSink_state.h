/* State of one StatsSink instance (library reference logic). Fixed size, no heap. */
#ifndef STATSSINK_STATE_H
#define STATSSINK_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t received;        /* PDUs received */
    uint32_t payload_bytes;   /* sum of their payload lengths */
    uint32_t seq_gaps;        /* times the sequence number did not follow the previous one */
    uint32_t last_seq;
    uint32_t reported;        /* value of `received` at the last periodic report */
    bool seen_any;
    bool stop_requested;
} StatsSink_state;

#endif /* STATSSINK_STATE_H */
