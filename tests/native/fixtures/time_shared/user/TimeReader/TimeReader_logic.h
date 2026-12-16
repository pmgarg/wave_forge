/* Test fixture (WINNF-TIME2): on every tick TimeReader reads TAI and UTC. With expect_shared
 * it checks TAI against offset_s + terminal time (what TimeSource stated, possibly in another
 * process) within the uncertainty TAI is read with, and UTC against TAI - the leap seconds;
 * without it, TAI must stay unknown (each process has its own table). After `rounds` ticks it
 * reports the verdict and stops the assembly. */
#ifndef TIMEREADER_LOGIC_H
#define TIMEREADER_LOGIC_H

#include "TimeReader.h"

#define TIMEREADER_NS_PER_S 1000000000LL

/* One check; true when it passed. */
static inline bool time_reader_check_once(TimeReader *self, uint32_t *uncertainty)
{
    const int64_t k = (int64_t)TimeReader_get_offset_s(self) * TIMEREADER_NS_PER_S;
    wf_time t0, tai, t1, utc;
    (void)wf_time_now(WF_TB_TERMINAL, &t0);
    const wf_status st = wf_time_now(WF_TB_TAI, &tai);
    (void)wf_time_now(WF_TB_TERMINAL, &t1);
    const wf_status su = wf_time_now(WF_TB_UTC, &utc);
    *uncertainty = tai.uncertainty_ns;
    if (!TimeReader_get_expect_shared(self)) {
        return st == WF_UNAVAILABLE && su == WF_UNAVAILABLE && tai.uncertainty_ns == WF_TIME_UNCERTAINTY_UNKNOWN;
    }
    if (st != WF_OK || su != WF_OK || tai.uncertainty_ns > WF_TIME_UNCERTAINTY_MAX_NS) {
        return false;
    }
    const int64_t unc = (int64_t)tai.uncertainty_ns;
    const bool tai_ok = tai.ns >= k + t0.ns - unc && tai.ns <= k + t1.ns + unc;
    /* UTC was read after TAI: it is behind by the leap seconds, less the time between the reads */
    const int64_t leap = (int64_t)wf_time_tai_utc_offset() * TIMEREADER_NS_PER_S;
    const int64_t d = tai.ns - utc.ns - leap;
    const bool utc_ok = d <= unc && d >= -(int64_t)(utc.uncertainty_ns) - 1000000;
    return tai_ok && utc_ok;
}

static inline void time_reader_on_tick(TimeReader *self)
{
    TimeReader_state *s = TimeReader_state_of(self);
    uint32_t unc = 0u;
    if (s->finished) {
        return;
    }
    if (!time_reader_check_once(self, &unc)) {
        s->bad++;
        TimeReader_set_bad(self, s->bad);
    }
    s->checked++;
    TimeReader_set_checked(self, s->checked);
    TimeReader_set_uncertainty_ns(self, unc);
    if (s->checked >= TimeReader_get_rounds(self)) {
        s->finished = true;
        TimeReader_report_result(self, s->bad == 0u,
                                 TimeReader_get_expect_shared(self)
                                     ? "TAI and UTC read within their uncertainty"
                                     : "TAI stays unknown without a shared table");
        TimeReader_request_stop(self);
    }
}

#endif /* TIMEREADER_LOGIC_H */
