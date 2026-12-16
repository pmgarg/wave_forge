/* Test fixture: state of the Relay component (one copy per instance). */
#ifndef RELAY_STATE_H
#define RELAY_STATE_H

#include <stdint.h>

typedef struct {
    uint32_t forwarded;
    uint32_t dropped;
} Relay_state;

#endif /* RELAY_STATE_H */
