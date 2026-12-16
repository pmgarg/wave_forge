/* PduFilter logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Forwards every PDU whose destination is at or above `min_dst` and drops the others.
 * A PDU that cannot be forwarded because the output is full is dropped too and counted
 * in `filtered`; on_stop says how many of those there were.
 */
#ifndef PDUFILTER_LOGIC_H
#define PDUFILTER_LOGIC_H

#include <string.h>

#include "PduFilter.h"

static inline wf_status filter_initialize(PduFilter *self)
{
    memset(PduFilter_state_of(self), 0, sizeof(PduFilter_state));
    PduFilter_set_passed(self, 0u);
    PduFilter_set_filtered(self, 0u);
    return WF_OK;
}

static inline wf_status filter_stop(PduFilter *self)
{
    const PduFilter_state *s = PduFilter_state_of(self);

    wf_log("%s: passed %lu, filtered %lu (%lu because the output was full)", PduFilter_instance_id(self),
           (unsigned long)s->passed, (unsigned long)s->filtered, (unsigned long)s->out_full);
    return WF_OK;
}

static inline wf_status filter_configure(PduFilter *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static inline void filter_input(PduFilter *self, const Pdu *pdu)
{
    PduFilter_state *s = PduFilter_state_of(self);
    Pdu *out = NULL;

    if (pdu->dst < PduFilter_get_min_dst(self)) {
        s->filtered++;
    } else if (PduFilter_out_loan(self, &out) != WF_OK) {
        s->filtered++;
        s->out_full++;
    } else {
        out->seq = pdu->seq;
        out->dst = pdu->dst;
        out->payload_len = pdu->payload_len;
        memcpy(out->payload, pdu->payload, pdu->payload_len);
        if (PduFilter_out_commit(self, out) == WF_OK) {
            s->passed++;
        } else {
            s->filtered++;
            s->out_full++;
        }
    }
    PduFilter_set_passed(self, s->passed);
    PduFilter_set_filtered(self, s->filtered);
}

#endif /* PDUFILTER_LOGIC_H */
