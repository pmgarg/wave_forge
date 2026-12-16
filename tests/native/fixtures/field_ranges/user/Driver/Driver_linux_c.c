/* Test fixture: Driver sends `count` commands and checks the checker's tally of each. */
#include <string.h>

#include "Driver.h"
#include "Driver_cases.h"

wf_status Driver_on_initialize(Driver *self)
{
    memset(Driver_state_of(self), 0, sizeof(Driver_state));
    return WF_OK;
}

wf_status Driver_on_start(Driver *self)
{
    (void)self;
    return WF_OK;
}

wf_status Driver_on_stop(Driver *self)
{
    const Driver_state *s = Driver_state_of(self);

    if (s->ticks == 0u) {
        return WF_OK;   /* the generated tests stop without a run */
    }
    wf_log("%s: %lu tallies, %lu mismatches", Driver_instance_id(self), (unsigned long)s->tallies,
           (unsigned long)s->mismatches);
    if (s->mismatches != 0u) {
        return WF_IO;
    }
    return (s->tallies == Driver_get_count(self)) ? WF_OK : WF_TIMEOUT;
}

wf_status Driver_on_release(Driver *self)
{
    (void)self;
    return WF_OK;
}

wf_status Driver_on_configure(Driver *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static void finish(Driver *self)
{
    Driver_state *s = Driver_state_of(self);

    if (!s->finished) {
        s->finished = true;
        Driver_set_done(self, true);
        Driver_request_stop(self);
    }
}

void Driver_on_timer_tick(Driver *self, uint64_t now_us)
{
    Driver_state *s = Driver_state_of(self);
    const uint32_t count = Driver_get_count(self);
    Cmd *out = NULL;

    (void)now_us;
    s->ticks++;
    if (s->finished) {
        return;
    }
    if (count == 0u) {
        finish(self);
        return;
    }
    if (s->next_seq < count && Driver_out_loan(self, &out) == WF_OK) {
        (void)driver_case_fill(out, s->next_seq);
        if (Driver_out_commit(self, out) == WF_OK) {
            s->next_seq++;
        }
    }
    if (s->ticks > count * 8u + 6000u) {
        finish(self);   /* give up: on_stop reports the failure */
    }
}

void Driver_on_back(Driver *self, const Tally *msg)
{
    Driver_state *s = Driver_state_of(self);
    static Cmd expected;   /* static: no large stack frame */
    const uint8_t field = driver_case_fill(&expected, msg->seq);

    if (s->finished) {
        return;
    }
    s->tallies++;
    if (msg->seq != s->tallies - 1u || msg->field != field || msg->accepted + msg->rejected != s->tallies) {
        s->mismatches++;
    }
    Driver_set_tallies(self, s->tallies);
    Driver_set_mismatches(self, s->mismatches);
    if (s->tallies >= Driver_get_count(self)) {
        finish(self);
    }
}
