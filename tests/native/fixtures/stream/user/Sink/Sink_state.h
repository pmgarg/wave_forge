/* Test fixture: state of the Sink component. */
#ifndef SINK_STATE_H
#define SINK_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t received;
    uint32_t refused;
    uint32_t bad;
} Sink_state;

#endif /* SINK_STATE_H */
