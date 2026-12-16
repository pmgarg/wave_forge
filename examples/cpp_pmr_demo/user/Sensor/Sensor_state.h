/* State of one Sensor instance.
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef SENSOR_STATE_H
#define SENSOR_STATE_H

#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t next_seq;       /* next reading to send */
    uint32_t expected_seq;   /* sequence number of the next summary */
    uint32_t ok;             /* summaries equal to the reference */
    uint32_t bad;            /* summaries that differ, or out of order */
    uint32_t ticks;
    bool finished;
} Sensor_state;

#endif /* SENSOR_STATE_H */
