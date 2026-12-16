/* Test fixture: state of the Radio component. */
#ifndef RADIO_STATE_H
#define RADIO_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t next_seq;
    uint32_t ticks;
    bool finished;
} Radio_state;

#endif /* RADIO_STATE_H */
