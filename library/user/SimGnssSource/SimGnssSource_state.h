/* SimGnssSource (library reference logic, WINNF-TIME): state. */
#ifndef SIMGNSSSOURCE_STATE_H
#define SIMGNSSSOURCE_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t sent;
    uint32_t rng;
    bool stop_requested;
} SimGnssSource_state;

#endif /* SIMGNSSSOURCE_STATE_H */
