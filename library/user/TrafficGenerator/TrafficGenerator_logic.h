/* TrafficGenerator logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Every timer tick (1 ms in the library definition) sends up to TG_BURST PDUs until
 * `total_pdus` have gone out (0 = no limit). PDU n carries seq = n, the destination
 * `dst + n * dst_step` (16 bit, wraps) and `payload_len` bytes of the pattern
 * payload[i] = (uint8_t)(n + i). A full link is not an error: the same PDU is offered
 * again on the next tick and `send_full` counts the refusal.
 *
 * When everything has been sent the generator waits TG_LINGER_TICKS more ticks, so the
 * last PDUs can reach the end of the chain, and then asks the application manager to stop.
 * That is what ends a run that has no other stop condition.
 *
 * Only the generated component API, fixed-size state, no heap, no blocking calls.
 */
#ifndef TRAFFICGENERATOR_LOGIC_H
#define TRAFFICGENERATOR_LOGIC_H

#include <string.h>

#include "TrafficGenerator.h"

#define TG_BURST 2u            /* PDUs per tick */
#define TG_LINGER_TICKS 300u   /* ticks between the last PDU and the stop request */

static inline wf_status tg_initialize(TrafficGenerator *self)
{
    memset(TrafficGenerator_state_of(self), 0, sizeof(TrafficGenerator_state));
    TrafficGenerator_set_pdus_sent(self, 0u);
    TrafficGenerator_set_send_full(self, 0u);
    return WF_OK;
}

static inline wf_status tg_stop(TrafficGenerator *self)
{
    const TrafficGenerator_state *s = TrafficGenerator_state_of(self);

    wf_log("%s: sent %lu PDU(s); %lu send(s) refused because the link was full", TrafficGenerator_instance_id(self),
           (unsigned long)s->next_seq, (unsigned long)s->send_full);
    return WF_OK;
}

static inline wf_status tg_configure(TrafficGenerator *self, uint32_t prop_index)
{
    if (prop_index == TRAFFICGENERATOR_PROP_PAYLOAD_LEN && TrafficGenerator_get_payload_len(self) > sizeof(((Pdu *)0)->payload)) {
        return WF_INVALID;
    }
    return WF_OK;
}

static inline void tg_tick(TrafficGenerator *self, uint64_t now_us)
{
    TrafficGenerator_state *s = TrafficGenerator_state_of(self);
    const uint32_t total = TrafficGenerator_get_total_pdus(self);
    const uint16_t len = TrafficGenerator_get_payload_len(self);

    (void)now_us;
    if (!TrafficGenerator_get_enabled(self) || s->stop_requested) {
        return;
    }
    for (uint32_t burst = 0; burst < TG_BURST && (total == 0u || s->next_seq < total); burst++) {
        Pdu *pdu = NULL;

        if (TrafficGenerator_out_loan(self, &pdu) != WF_OK) {
            s->send_full++;   /* bounded queue is full: the same PDU goes out on a later tick */
            TrafficGenerator_set_send_full(self, s->send_full);
            break;
        }
        pdu->seq = s->next_seq;
        pdu->dst = (uint16_t)(TrafficGenerator_get_dst(self) + s->next_seq * TrafficGenerator_get_dst_step(self));
        pdu->payload_len = len;
        for (uint16_t i = 0; i < len; i++) {
            pdu->payload[i] = (uint8_t)(s->next_seq + i);
        }
        if (TrafficGenerator_out_commit(self, pdu) != WF_OK) {
            s->send_full++;
            TrafficGenerator_set_send_full(self, s->send_full);
            break;
        }
        s->next_seq++;
        s->linger_ticks = 0u;
    }
    TrafficGenerator_set_pdus_sent(self, s->next_seq);
    if (total != 0u && s->next_seq >= total && ++s->linger_ticks >= TG_LINGER_TICKS) {
        s->stop_requested = true;
        TrafficGenerator_request_stop(self);
    }
}

#endif /* TRAFFICGENERATOR_LOGIC_H */
