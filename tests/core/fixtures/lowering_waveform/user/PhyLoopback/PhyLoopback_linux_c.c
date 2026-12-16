/* PhyLoopback, implementation linux_c (reference waveform user logic).
 *
 * Software model of the PHY: every burst that is transmitted comes straight back on
 * the receive port. The FPGA implementation of the same component (fpga_sv) does the
 * same in RTL. There is no RF and no modem here.
 *
 * Runs in context `phy`. No heap, no blocking calls.
 */
#include <string.h>

#include "PhyLoopback.h"

wf_status PhyLoopback_on_initialize(PhyLoopback *self)
{
    memset(PhyLoopback_state_of(self), 0, sizeof(PhyLoopback_state));
    PhyLoopback_set_loop_count(self, 0u);
    PhyLoopback_set_tunes(self, 0u);
    PhyLoopback_set_tuned_hz(self, 0u);
    return WF_OK;
}

wf_status PhyLoopback_on_start(PhyLoopback *self)
{
    (void)self;
    return WF_OK;
}

wf_status PhyLoopback_on_stop(PhyLoopback *self)
{
    const PhyLoopback_state *s = PhyLoopback_state_of(self);

    if (s->dropped != 0u) {
        wf_log("%s: %lu burst(s) dropped because the receive queue was full", PhyLoopback_instance_id(self),
               (unsigned long)s->dropped);
    }
    return (s->reply_failures == 0u) ? WF_OK : WF_IO;
}

wf_status PhyLoopback_on_release(PhyLoopback *self)
{
    (void)self;
    return WF_OK;
}

/* `gain` stands in for an RF front-end setting. The loopback model does not change
 * the samples, it only refuses a gain of zero. */
wf_status PhyLoopback_on_configure(PhyLoopback *self, uint32_t prop_index)
{
    if (prop_index == PHYLOOPBACK_PROP_GAIN && PhyLoopback_get_gain(self) == 0u) {
        return WF_INVALID;
    }
    return WF_OK;
}

/* Request/reply interface RadioControl, server side. The interface is lowered to push
 * connections: the request (TuneReq) arrives on provides port `ctl_call`, the reply
 * (TuneAck) leaves on uses port `ctl_call_reply` and carries the request's req_id. */
void PhyLoopback_on_ctl_call(PhyLoopback *self, const TuneReq *msg)
{
    PhyLoopback_state *s = PhyLoopback_state_of(self);
    TuneAck *ack = NULL;

    if (PhyLoopback_ctl_call_reply_loan(self, &ack) != WF_OK) {
        s->reply_failures++;
        return;
    }
    ack->req_id = msg->req_id;
    ack->status = 0u;
    ack->freq_hz = msg->freq_hz;
    if (PhyLoopback_ctl_call_reply_commit(self, ack) != WF_OK) {
        s->reply_failures++;
        return;
    }
    s->tunes++;
    PhyLoopback_set_tunes(self, s->tunes);
    PhyLoopback_set_tuned_hz(self, msg->freq_hz);
}

/* One burst to transmit: hand the same burst to the receiver. */
void PhyLoopback_on_tx(PhyLoopback *self, const Burst *msg)
{
    PhyLoopback_state *s = PhyLoopback_state_of(self);
    Burst *back = NULL;

    if (PhyLoopback_rx_loan(self, &back) != WF_OK) {
        s->dropped++;   /* a device cannot hold the air interface back */
        return;
    }
    *back = *msg;
    if (PhyLoopback_rx_commit(self, back) != WF_OK) {
        s->dropped++;
        return;
    }
    s->looped++;
    PhyLoopback_set_loop_count(self, s->looped);
}
