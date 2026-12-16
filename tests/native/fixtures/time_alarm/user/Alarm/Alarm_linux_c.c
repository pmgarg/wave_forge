/* Test fixture (WINNF-TIME): a one-shot timer armed at absolute terminal times. */
#include <string.h>

#include "Alarm.h"

static void arm(Alarm *self, int64_t delta_us)
{
    Alarm_state *s = Alarm_state_of(self);
    wf_time at;

    if (wf_time_now(ALARM_TIMER_ALARM_TIMEBASE, &at) != WF_OK) {
        s->arm_errors++;
        return;
    }
    at.ns += delta_us * 1000;
    s->armed_ns = at.ns;
    if (Alarm_alarm_start_at(self, &at) != WF_OK) {
        s->arm_errors++;
    }
}

wf_status Alarm_on_initialize(Alarm *self)
{
    memset(Alarm_state_of(self), 0, sizeof(Alarm_state));
    return WF_OK;
}

wf_status Alarm_on_start(Alarm *self)
{
    arm(self, 20000);
    return WF_OK;
}

wf_status Alarm_on_stop(Alarm *self)
{
    (void)Alarm_alarm_cancel(self);
    return WF_OK;
}

wf_status Alarm_on_release(Alarm *self)
{
    (void)self;
    return WF_OK;
}

wf_status Alarm_on_configure(Alarm *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

void Alarm_on_timer_alarm(Alarm *self, uint64_t now_us)
{
    Alarm_state *s = Alarm_state_of(self);

    if (s->finished) {
        return;
    }
    s->fired++;
    if ((int64_t)now_us * 1000 + 999 < s->armed_ns || wf_timer_call_missed() != 0u) {
        s->early++;   /* before its absolute deadline (now_us is truncated to whole microseconds) */
    }
    Alarm_set_fired(self, s->fired);
    Alarm_set_early(self, s->early);
    if (s->fired < Alarm_get_rounds(self)) {
        arm(self, 10000);
        return;
    }
    s->finished = true;
    Alarm_set_beats(self, s->beats);
    Alarm_report_result(self, s->early == 0u && s->arm_errors == 0u && s->beats > 0u,
                        "one-shot fired at or after each absolute deadline");
    Alarm_request_stop(self);
}

void Alarm_on_timer_beat(Alarm *self, uint64_t now_us)
{
    (void)now_us;
    Alarm_state_of(self)->beats++;
}
