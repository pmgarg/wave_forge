/* TimeService (library reference logic, WINNF-TIME): state. */
#ifndef TIMESERVICE_STATE_H
#define TIMESERVICE_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t accepted;
    uint32_t refused;
} TimeService_state;

#endif /* TIMESERVICE_STATE_H */
