/* StatsSink logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Counts the PDUs that arrive, their payload bytes and the gaps in their sequence
 * numbers, and publishes the three counters as status properties. When `expected_pdus`
 * is not 0 and that many PDUs have arrived it asks the application manager to stop.
 * The `report` timer logs the rate once per period while PDUs are arriving.
 *
 * Handler and timer run in the same context, so the state needs no locking.
 */
#ifndef STATSSINK_LOGIC_H
#define STATSSINK_LOGIC_H

#include <string.h>

#include "StatsSink.h"

static inline wf_status sink_initialize(StatsSink *self)
{
    memset(StatsSink_state_of(self), 0, sizeof(StatsSink_state));
    StatsSink_set_pdus_received(self, 0u);
    StatsSink_set_payload_bytes(self, 0u);
    StatsSink_set_seq_gaps(self, 0u);
    return WF_OK;
}

static inline wf_status sink_stop(StatsSink *self)
{
    const StatsSink_state *s = StatsSink_state_of(self);
    const uint32_t expected = StatsSink_get_expected_pdus(self);

    wf_log("%s: received %lu PDU(s), %lu payload byte(s), %lu sequence gap(s)%s", StatsSink_instance_id(self),
           (unsigned long)s->received, (unsigned long)s->payload_bytes, (unsigned long)s->seq_gaps,
           (expected != 0u && s->received < expected) ? "; fewer than expected_pdus" : "");
    return WF_OK;
}

static inline wf_status sink_configure(StatsSink *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static inline void sink_input(StatsSink *self, const Pdu *pdu)
{
    StatsSink_state *s = StatsSink_state_of(self);
    const uint32_t expected = StatsSink_get_expected_pdus(self);

    if (s->seen_any && pdu->seq != s->last_seq + 1u) {
        s->seq_gaps++;
        StatsSink_set_seq_gaps(self, s->seq_gaps);
    }
    s->seen_any = true;
    s->last_seq = pdu->seq;
    s->received++;
    s->payload_bytes += pdu->payload_len;
    StatsSink_set_pdus_received(self, s->received);
    StatsSink_set_payload_bytes(self, s->payload_bytes);
    if (expected != 0u && s->received >= expected && !s->stop_requested) {
        s->stop_requested = true;
        StatsSink_request_stop(self);
    }
}

static inline void sink_report(StatsSink *self, uint64_t now_us)
{
    StatsSink_state *s = StatsSink_state_of(self);

    (void)now_us;
    if (s->received != s->reported) {
        wf_log("%s: %lu PDU(s) so far, %lu in the last period", StatsSink_instance_id(self),
               (unsigned long)s->received, (unsigned long)(s->received - s->reported));
        s->reported = s->received;
    }
}

#endif /* STATSSINK_LOGIC_H */
