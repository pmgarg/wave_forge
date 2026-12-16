/* Test fixture: Source sends `count` samples and checks them after two relay hops. */
#include <string.h>

#include "Source.h"
#include "Source_sample.h"

wf_status Source_on_initialize(Source *self)
{
    memset(Source_state_of(self), 0, sizeof(Source_state));
    return WF_OK;
}

wf_status Source_on_start(Source *self)
{
    (void)self;
    return WF_OK;
}

wf_status Source_on_stop(Source *self)
{
    const Source_state *s = Source_state_of(self);

    if (s->ticks == 0u) {
        return WF_OK;
    }
    wf_log("%s: %lu ok, %lu bad of %lu", Source_instance_id(self), (unsigned long)s->ok, (unsigned long)s->bad,
           (unsigned long)Source_get_count(self));
    if (s->bad != 0u) {
        return WF_IO;
    }
    return (s->ok == Source_get_count(self)) ? WF_OK : WF_TIMEOUT;
}

wf_status Source_on_release(Source *self)
{
    (void)self;
    return WF_OK;
}

wf_status Source_on_configure(Source *self, uint32_t prop_index)
{
    if (prop_index == SOURCE_PROP_LEVEL && Source_get_level(self) > 100u) {
        return WF_INVALID;
    }
    return WF_OK;
}

static void finish(Source *self)
{
    Source_state *s = Source_state_of(self);

    if (!s->finished) {
        s->finished = true;
        Source_set_done(self, true);
        Source_request_stop(self);
    }
}

void Source_on_timer_tick(Source *self, uint64_t now_us)
{
    Source_state *s = Source_state_of(self);
    const uint32_t count = Source_get_count(self);
    Sample *out = NULL;

    (void)now_us;
    s->ticks++;
    if (s->finished) {
        return;
    }
    if (!Source_get_enabled(self) || count == 0u) {
        finish(self);
        return;
    }
    if (s->next_seq < count && Source_out_loan(self, &out) == WF_OK) {
        sample_fill(out, s->next_seq);
        if (Source_out_commit(self, out) == WF_OK) {
            s->next_seq++;
        }
    }
    if (s->ticks > count * 8u + 6000u) {
        finish(self);   /* give up: on_stop reports the failure */
    }
}

void Source_on_back(Source *self, const Sample *msg)
{
    Source_state *s = Source_state_of(self);
    const uint32_t count = Source_get_count(self);

    if (s->finished) {
        return;
    }
    if (sample_matches(msg, s->expected_seq, 2u, Source_get_expect_delta(self))) {
        s->ok++;
        Source_set_ok(self, s->ok);
        Source_set_ratio(self, (double)s->ok / (double)count);
    } else {
        s->bad++;
    }
    s->expected_seq++;
    if (s->expected_seq >= count) {
        finish(self);
    }
}
