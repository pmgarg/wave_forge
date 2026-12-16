/* Test fixture: state of the Checker component. */
#ifndef CHECKER_STATE_H
#define CHECKER_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t accepted;
    uint32_t rejected;
    uint32_t bad[6];   /* by field code, see checker_field_code */
} Checker_state;

#endif /* CHECKER_STATE_H */
