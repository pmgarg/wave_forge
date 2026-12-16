/* Test fixture: Sink checks every sample block of the stream and reports the burst end. */
#include <string.h>

#include "Sink.h"
#include "../Radio/Radio_samples.h"

wf_status Sink_on_initialize(Sink *self)
{
    memset(Sink_state_of(self), 0, sizeof(Sink_state));
    return WF_OK;
}

wf_status Sink_on_start(Sink *self)
{
    (void)self;
    return WF_OK;
}

wf_status Sink_on_stop(Sink *self)
{
    (void)self;
    return WF_OK;
}

wf_status Sink_on_release(Sink *self)
{
    (void)self;
    return WF_OK;
}

wf_status Sink_on_configure(Sink *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static void publish(Sink *self)
{
    const Sink_state *s = Sink_state_of(self);

    Sink_set_received(self, s->received);
    Sink_set_refused(self, s->refused);
    Sink_set_bad(self, s->bad);
}

void Sink_on_iq(Sink *self, const RxIqBlock *msg)
{
    Sink_state *s = Sink_state_of(self);
    Ctl *out = NULL;
    bool ok = msg->count == radio_count(msg->block_seq) && msg->first_sample == (uint64_t)msg->block_seq * 64u;

    for (uint32_t i = 0; ok && i < msg->count; i++) {
        ok = msg->iq[2u * i] == radio_sample_i(msg->block_seq, i) &&
             msg->iq[2u * i + 1u] == (int16_t)-radio_sample_i(msg->block_seq, i);
    }
    s->received++;
    if (!ok) {
        s->bad++;
    }
    publish(self);
    if ((msg->flags & 2u) != 0u && Sink_ctl_loan(self, &out) == WF_OK) {
        memset(out, 0, sizeof *out);
        out->on = true;
        (void)Sink_ctl_commit(self, out);
    }
}

void Sink_on_iq_out_of_range(Sink *self, const RxIqBlock *msg, const char *field)
{
    Sink_state *s = Sink_state_of(self);

    if (strcmp(field, "count") != 0 || msg->count <= 64u) {
        s->bad++;
    }
    s->refused++;
    publish(self);
}
