/* PduAccelerator, implementation linux_c (library reference logic).
 *
 * Software model of the block. The reference function is deliberately the simplest one
 * that shows data crossing the block: every PDU is forwarded unchanged and counted in
 * `processed`. The FPGA implementation (PduAccelerator_core.sv) does the same in RTL, so
 * moving the block between Linux and the programmable logic does not change the result.
 * `bypass` and `gain` are placeholders for the settings of a real algorithm: they are
 * accepted and readable, and this reference function does not use them.
 *
 * Copied into your project by WaveForge Studio because no file of this name existed; it
 * is yours from now on.
 */
#include <string.h>

#include "PduAccelerator.h"

wf_status PduAccelerator_on_initialize(PduAccelerator *self)
{
    memset(PduAccelerator_state_of(self), 0, sizeof(PduAccelerator_state));
    PduAccelerator_set_processed(self, 0u);
    return WF_OK;
}

wf_status PduAccelerator_on_start(PduAccelerator *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduAccelerator_on_stop(PduAccelerator *self)
{
    const PduAccelerator_state *s = PduAccelerator_state_of(self);

    wf_log("%s: forwarded %lu PDU(s), dropped %lu (output full)", PduAccelerator_instance_id(self),
           (unsigned long)s->processed, (unsigned long)s->dropped);
    return WF_OK;
}

wf_status PduAccelerator_on_release(PduAccelerator *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduAccelerator_on_configure(PduAccelerator *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

void PduAccelerator_on_input(PduAccelerator *self, const Pdu *msg)
{
    PduAccelerator_state *s = PduAccelerator_state_of(self);
    Pdu *out = NULL;

    if (PduAccelerator_out_loan(self, &out) != WF_OK) {
        s->dropped++;
        return;
    }
    out->seq = msg->seq;
    out->dst = msg->dst;
    out->payload_len = msg->payload_len;
    memcpy(out->payload, msg->payload, msg->payload_len);
    if (PduAccelerator_out_commit(self, out) != WF_OK) {
        s->dropped++;
        return;
    }
    s->processed++;
    PduAccelerator_set_processed(self, s->processed);
}
