/* Test fixture: state of the Source component. */
#ifndef SOURCE_STATE_H
#define SOURCE_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t next_seq;
    uint32_t expected_seq;
    uint32_t ok;
    uint32_t bad;
    uint32_t ticks;
    bool finished;
} Source_state;

#endif /* SOURCE_STATE_H */
