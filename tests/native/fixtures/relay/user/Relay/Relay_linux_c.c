/* Test fixture: Relay forwards each sample, adds its delta and counts the hop. */
#include <string.h>

#include "Relay.h"

wf_status Relay_on_initialize(Relay *self)
{
    memset(Relay_state_of(self), 0, sizeof(Relay_state));
    return WF_OK;
}

wf_status Relay_on_start(Relay *self)
{
    (void)self;
    return WF_OK;
}

wf_status Relay_on_stop(Relay *self)
{
    return (Relay_state_of(self)->dropped == 0u) ? WF_OK : WF_IO;
}

wf_status Relay_on_release(Relay *self)
{
    (void)self;
    return WF_OK;
}

wf_status Relay_on_configure(Relay *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

void Relay_on_in(Relay *self, const Sample *msg)
{
    Relay_state *s = Relay_state_of(self);
    Sample *out = NULL;

    if (Relay_out_loan(self, &out) != WF_OK) {
        s->dropped++;
        return;
    }
    *out = *msg;
    out->hops = (uint8_t)(msg->hops + 1u);
    out->value = msg->value + Relay_get_delta(self);
    if (Relay_out_commit(self, out) != WF_OK) {
        s->dropped++;
        return;
    }
    s->forwarded++;
    Relay_set_forwarded(self, s->forwarded);
}
