/* Component Sensor: logic shared by every implementation (Linux and RTOS).
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
#ifndef SENSOR_LOGIC_H
#define SENSOR_LOGIC_H

#include <stdio.h>
#include <string.h>

#include "Sensor.h"

#define SENSOR_WINDOW_MAX 256u

/* The reading with sequence number seq: deterministic, in [-1000, 1000]. */
static inline int32_t sensor_value(uint32_t seq)
{
    return (int32_t)((seq * 7919u) % 2001u) - 1000;
}

/* Reference statistics of the window that ends at seq (the C++ Stats component must agree):
 * the window holds readings max(0, seq - window + 1) .. seq; median is the element at
 * index count / 2 of the sorted window; mean is the sum divided by count, truncated. */
static inline void sensor_reference(uint32_t seq, uint32_t window, Summary *ref)
{
    int32_t sorted[SENSOR_WINDOW_MAX];
    uint32_t first, count = 0u;
    int64_t sum = 0;
    int len;

    if (window == 0u || window > SENSOR_WINDOW_MAX) {
        window = SENSOR_WINDOW_MAX;
    }
    first = (seq + 1u > window) ? seq + 1u - window : 0u;
    for (uint32_t k = first; k <= seq; k++) {
        const int32_t v = sensor_value(k);
        uint32_t i = count++;
        while (i > 0u && sorted[i - 1u] > v) {   /* insertion sort */
            sorted[i] = sorted[i - 1u];
            i--;
        }
        sorted[i] = v;
        sum += v;
    }
    memset(ref, 0, sizeof *ref);
    ref->seq = seq;
    ref->count = count;
    ref->median = sorted[count / 2u];
    ref->mean = (int32_t)(sum / (int64_t)count);
    len = snprintf((char *)ref->label, sizeof ref->label, "n=%u median=%d mean=%d", (unsigned)count,
                   (int)ref->median, (int)ref->mean);
    ref->label_len = (uint16_t)((len < 0) ? 0 : ((size_t)len >= sizeof ref->label ? sizeof ref->label - 1u : (size_t)len));
}

static inline bool sensor_summary_matches(const Summary *got, const Summary *ref)
{
    return got->seq == ref->seq && got->count == ref->count && got->median == ref->median
           && got->mean == ref->mean && got->label_len == ref->label_len
           && memcmp(got->label, ref->label, ref->label_len) == 0;
}

static inline void sensor_finish(Sensor *self)
{
    Sensor_state *s = Sensor_state_of(self);

    if (!s->finished) {
        s->finished = true;
        Sensor_request_stop(self);
    }
}

static inline wf_status sensor_initialize(Sensor *self)
{
    memset(Sensor_state_of(self), 0, sizeof(Sensor_state));
    return WF_OK;
}

static inline wf_status sensor_configure(Sensor *self, uint32_t prop_index)
{
    if (prop_index == SENSOR_PROP_WINDOW) {
        const uint16_t w = Sensor_get_window(self);
        return (w >= 1u && w <= SENSOR_WINDOW_MAX) ? WF_OK : WF_INVALID;
    }
    return WF_OK;
}

/* A finished run judges itself: all summaries arrived and matched the reference. (A stop before
 * the end, as in the component tests, gives no verdict.) */
static inline wf_status sensor_stop(Sensor *self)
{
    const Sensor_state *s = Sensor_state_of(self);

    if (s->finished && (s->ok != Sensor_get_count(self) || s->bad != 0u)) {
        Sensor_report_result(self, false, "summaries missing or different from the reference");
    }
    return WF_OK;
}

static inline void sensor_tick(Sensor *self)
{
    Sensor_state *s = Sensor_state_of(self);
    const uint32_t count = Sensor_get_count(self);
    Reading *out = NULL;

    s->ticks++;
    if (s->finished) {
        return;
    }
    if (count == 0u) {
        sensor_finish(self);
        return;
    }
    if (s->next_seq < count && Sensor_out_loan(self, &out) == WF_OK) {
        out->seq = s->next_seq;
        out->value = sensor_value(s->next_seq);
        if (Sensor_out_commit(self, out) == WF_OK) {
            s->next_seq++;
        }
    }
    if (s->ticks > count * 8u + 6000u) {
        sensor_finish(self);   /* give up: on_stop reports the failure */
    }
}

static inline void sensor_back(Sensor *self, const Summary *msg)
{
    Sensor_state *s = Sensor_state_of(self);
    Summary ref;

    if (s->finished) {
        return;
    }
    sensor_reference(s->expected_seq, Sensor_get_window(self), &ref);
    if (sensor_summary_matches(msg, &ref)) {
        s->ok++;
        Sensor_set_summaries_ok(self, s->ok);
    } else {
        s->bad++;
    }
    s->expected_seq++;
    if (s->expected_seq >= Sensor_get_count(self)) {
        sensor_finish(self);
    }
}

#endif /* SENSOR_LOGIC_H */
