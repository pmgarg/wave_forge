/* PduRouter logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * A PDU whose destination is below `split_dst` goes to out_a, every other PDU to out_b.
 * When out_b is not connected (WF_UNBOUND) its PDUs go to out_a as well. A PDU whose
 * output is full is dropped and counted.
 */
#ifndef PDUROUTER_LOGIC_H
#define PDUROUTER_LOGIC_H

#include <string.h>

#include "PduRouter.h"

static inline wf_status router_initialize(PduRouter *self)
{
    memset(PduRouter_state_of(self), 0, sizeof(PduRouter_state));
    PduRouter_set_routed_a(self, 0u);
    PduRouter_set_routed_b(self, 0u);
    PduRouter_set_dropped(self, 0u);
    return WF_OK;
}

static inline wf_status router_stop(PduRouter *self)
{
    const PduRouter_state *s = PduRouter_state_of(self);

    wf_log("%s: %lu to out_a, %lu to out_b, %lu dropped (output full)", PduRouter_instance_id(self),
           (unsigned long)s->routed_a, (unsigned long)s->routed_b, (unsigned long)s->dropped);
    return WF_OK;
}

static inline wf_status router_configure(PduRouter *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static inline void router_copy(Pdu *to, const Pdu *from)
{
    to->seq = from->seq;
    to->dst = from->dst;
    to->payload_len = from->payload_len;
    memcpy(to->payload, from->payload, from->payload_len);
}

static inline void router_input(PduRouter *self, const Pdu *pdu)
{
    PduRouter_state *s = PduRouter_state_of(self);
    Pdu *out = NULL;
    wf_status st = WF_OK;
    bool to_b = pdu->dst >= PduRouter_get_split_dst(self);

    if (to_b) {
        st = PduRouter_out_b_loan(self, &out);
        if (st == WF_OK) {
            router_copy(out, pdu);
            st = PduRouter_out_b_commit(self, out);
        }
        if (st == WF_OK) {
            s->routed_b++;
        } else if (st != WF_FULL) {
            to_b = false;   /* out_b is not connected: fall back to out_a */
        }
    }
    if (!to_b) {
        st = PduRouter_out_a_loan(self, &out);
        if (st == WF_OK) {
            router_copy(out, pdu);
            st = PduRouter_out_a_commit(self, out);
        }
        if (st == WF_OK) {
            s->routed_a++;
        }
    }
    if (st != WF_OK) {
        s->dropped++;
    }
    PduRouter_set_routed_a(self, s->routed_a);
    PduRouter_set_routed_b(self, s->routed_b);
    PduRouter_set_dropped(self, s->dropped);
}

#endif /* PDUROUTER_LOGIC_H */
