/* Test fixture (WINNF-TIME2): state of the TimeSource component. */
#ifndef TIMESOURCE_STATE_H
#define TIMESOURCE_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t seq, sent;
    bool provided;
} TimeSource_state;

#endif /* TIMESOURCE_STATE_H */
