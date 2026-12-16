/* Test fixture: state of the Driver component. */
#ifndef DRIVER_STATE_H
#define DRIVER_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t next_seq;
    uint32_t tallies;
    uint32_t mismatches;
    uint32_t ticks;
    bool finished;
} Driver_state;

#endif /* DRIVER_STATE_H */
