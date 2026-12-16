/* Test fixture: Radio sends `blocks` sample blocks on stream interface RxIq (lowered to push
 * with the generated message RxIqBlock), then one block whose count claims more samples than
 * a block holds (refused by the sink's generated range check), then the burst end. */
#include <string.h>

#include "Radio.h"
#include "Radio_samples.h"

wf_status Radio_on_initialize(Radio *self)
{
    memset(Radio_state_of(self), 0, sizeof(Radio_state));
    return WF_OK;
}

wf_status Radio_on_start(Radio *self)
{
    (void)self;
    return WF_OK;
}

wf_status Radio_on_stop(Radio *self)
{
    const Radio_state *s = Radio_state_of(self);

    return (s->ticks == 0u || s->finished) ? WF_OK : WF_TIMEOUT;
}

wf_status Radio_on_release(Radio *self)
{
    (void)self;
    return WF_OK;
}

wf_status Radio_on_configure(Radio *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

void Radio_on_timer_tick(Radio *self, uint64_t now_us)
{
    Radio_state *s = Radio_state_of(self);
    const uint32_t blocks = Radio_get_blocks(self);
    RxIqBlock *out = NULL;

    s->ticks++;
    if (s->finished || s->next_seq > blocks + 1u) {
        return;
    }
    if (Radio_iq_loan(self, &out) != WF_OK) {
        return;
    }
    memset(out, 0, sizeof *out);
    out->block_seq = s->next_seq;
    out->burst_id = 1u;
    out->time_ns = now_us * 1000u;
    out->flags = 4u | (s->next_seq == 0u ? 1u : 0u) | (s->next_seq == blocks + 1u ? 2u : 0u);
    out->count = radio_count(s->next_seq);
    if (s->next_seq == blocks) {
        out->count = 65u;   /* more than block_samples (64): outside the declared range */
    }
    for (uint32_t i = 0; i < 64u; i++) {
        out->iq[2u * i] = radio_sample_i(s->next_seq, i);
        out->iq[2u * i + 1u] = (int16_t)-radio_sample_i(s->next_seq, i);
    }
    out->first_sample = (uint64_t)s->next_seq * 64u;
    if (Radio_iq_commit(self, out) == WF_OK) {
        s->next_seq++;
    }
}

void Radio_on_ctl(Radio *self, const Ctl *msg)
{
    Radio_state *s = Radio_state_of(self);

    if (msg->on && !s->finished) {
        s->finished = true;
        Radio_set_done(self, true);
        Radio_request_stop(self);
    }
}
