/* State of one Controller instance (showcase user logic). */
#ifndef CONTROLLER_STATE_H
#define CONTROLLER_STATE_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

typedef enum {
    CTL_TUNE = 0,       /* send the tune request */
    CTL_WAIT_TUNE,      /* wait for its reply */
    CTL_RESET,          /* send reset_stats (no reply) */
    CTL_MODE,           /* send set_mode */
    CTL_WAIT_MODE,      /* wait for its reply */
    CTL_DONE
} controller_phase;

/* Every hook of the controller runs in its one context (`ctl`). */
typedef struct {
    controller_phase phase;
    uint32_t request_id;       /* id of the request that is waiting for its reply */
    uint32_t waited;           /* ticks spent waiting for that reply */
    uint32_t repeats;          /* requests sent again because no reply came */
    uint32_t tunes_acked;
    uint32_t modes_acked;
    atomic_bool refused;       /* the radio refused the frequency */
} Controller_state;

#endif /* CONTROLLER_STATE_H */
