/* Test fixture (WINNF-TIME2): state of the Checker component. */
#ifndef CHECKER_STATE_H
#define CHECKER_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t checked, bad, next_seq;
    int64_t last_ns;
    bool finished;
} Checker_state;

#endif /* CHECKER_STATE_H */
