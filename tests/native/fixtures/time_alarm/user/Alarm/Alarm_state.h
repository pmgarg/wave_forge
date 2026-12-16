/* Test fixture (WINNF-TIME): state of the Alarm component. */
#ifndef ALARM_STATE_H
#define ALARM_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    int64_t armed_ns;     /* terminal time the one-shot was armed for */
    uint32_t fired, early, beats, arm_errors;
    bool finished;
} Alarm_state;

#endif /* ALARM_STATE_H */
