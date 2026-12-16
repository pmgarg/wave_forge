/* Test fixture (WINNF-TIME2): Checker checks the `time` field of every Stamp: terminal
 * timebase, a stated uncertainty, not after it arrived (the processes of the host share one
 * terminal clock), and non-decreasing. It publishes the last time as the time property
 * `last` and judges the run after `rounds` messages. */
#ifndef CHECKER_LOGIC_H
#define CHECKER_LOGIC_H

#include "Checker.h"

static inline void checker_on_stamp(Checker *self, const Stamp *msg)
{
    Checker_state *s = Checker_state_of(self);
    wf_time now;
    if (s->finished) {
        return;
    }
    (void)wf_time_now(WF_TB_TERMINAL, &now);
    const bool good = msg->at.tb == WF_TB_TERMINAL && msg->at.uncertainty_ns <= WF_TIME_UNCERTAINTY_MAX_NS &&
                      (msg->at.flags & WF_TIME_F_MONOTONIC) != 0u && msg->at.ns <= now.ns &&
                      msg->at.ns >= s->last_ns && msg->mark == 0xA5u && msg->seq >= s->next_seq;
    if (!good) {
        s->bad++;
        Checker_set_bad(self, s->bad);
    }
    s->last_ns = msg->at.ns;
    s->next_seq = msg->seq + 1u;
    Checker_last_t last = msg->at;
    Checker_set_last(self, &last);
    s->checked++;
    Checker_set_checked(self, s->checked);
    if (s->checked >= Checker_get_rounds(self)) {
        s->finished = true;
        Checker_report_result(self, s->bad == 0u, "every Stamp carried a valid terminal time");
        Checker_request_stop(self);
    }
}

#endif /* CHECKER_LOGIC_H */
