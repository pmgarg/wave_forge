/* Test fixture (WINNF-TIME2): TimeSource provides TAI = offset_s + terminal time (2 us
 * uncertainty, a simulated source) when it starts, then sends a tick every beat, so a reader
 * in another process knows that the reference was provided before the tick left. */
#ifndef TIMESOURCE_LOGIC_H
#define TIMESOURCE_LOGIC_H

#include <string.h>

#include "TimeSource.h"

#define TIMESOURCE_TAI_UNCERTAINTY_NS 2000u

static inline wf_status time_source_provide(TimeSource *self)
{
    TimeSource_state *s = TimeSource_state_of(self);
    wf_time now;
    wf_status st = wf_time_now(WF_TB_TERMINAL, &now);
    if (st == WF_OK) {
        wf_time_ref ref;
        memset(&ref, 0, sizeof ref);
        ref.value.ns = (int64_t)TimeSource_get_offset_s(self) * 1000000000LL + now.ns;
        ref.value.uncertainty_ns = TIMESOURCE_TAI_UNCERTAINTY_NS;
        ref.value.tb = WF_TB_TAI;
        ref.stamp_terminal_ns = now.ns;
        st = wf_time_provide(WF_TB_TAI, &ref, WF_TIME_SOURCE_SIMULATED);
    }
    s->provided = (st == WF_OK);
    TimeSource_set_provided(self, s->provided ? 1u : 0u);
    TimeSource_report_result(self, s->provided, s->provided ? "TAI reference provided" : "wf_time_provide failed");
    return st;
}

static inline void time_source_beat(TimeSource *self)
{
    TimeSource_state *s = TimeSource_state_of(self);
    Tick *msg = NULL;
    if (!s->provided || TimeSource_out_loan(self, &msg) != WF_OK) {
        return;
    }
    msg->seq = s->seq;
    if (TimeSource_out_commit(self, msg) == WF_OK) {
        s->seq++;
        s->sent++;
        TimeSource_set_sent(self, s->sent);
    }
}

#endif /* TIMESOURCE_LOGIC_H */
