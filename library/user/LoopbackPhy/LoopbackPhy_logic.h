/* LoopbackPhy logic shared by the linux_c and rtos_c implementations (library reference logic).
 *
 * Software model of a PHY in digital loopback: every burst that is transmitted comes
 * straight back on the receive port. While `enabled` is false, or when the receive queue
 * is full, the burst is discarded and counted. There is no RF and no modem here.
 */
#ifndef LOOPBACKPHY_LOGIC_H
#define LOOPBACKPHY_LOGIC_H

#include <string.h>

#include "LoopbackPhy.h"

static inline wf_status phy_initialize(LoopbackPhy *self)
{
    memset(LoopbackPhy_state_of(self), 0, sizeof(LoopbackPhy_state));
    LoopbackPhy_set_loop_count(self, 0u);
    LoopbackPhy_set_discarded(self, 0u);
    return WF_OK;
}

static inline wf_status phy_stop(LoopbackPhy *self)
{
    const LoopbackPhy_state *s = LoopbackPhy_state_of(self);

    wf_log("%s: looped %lu burst(s), discarded %lu", LoopbackPhy_instance_id(self),
           (unsigned long)s->looped, (unsigned long)s->discarded);
    return WF_OK;
}

static inline wf_status phy_configure(LoopbackPhy *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static inline void phy_tx(LoopbackPhy *self, const Burst *burst)
{
    LoopbackPhy_state *s = LoopbackPhy_state_of(self);
    Burst *back = NULL;

    if (!LoopbackPhy_get_enabled(self) || LoopbackPhy_rx_loan(self, &back) != WF_OK) {
        s->discarded++;
        LoopbackPhy_set_discarded(self, s->discarded);
        return;
    }
    back->slot = burst->slot;
    back->seq = burst->seq;
    back->payload_len = burst->payload_len;
    memcpy(back->payload, burst->payload, burst->payload_len);
    if (LoopbackPhy_rx_commit(self, back) != WF_OK) {
        s->discarded++;
        LoopbackPhy_set_discarded(self, s->discarded);
        return;
    }
    s->looped++;
    LoopbackPhy_set_loop_count(self, s->looped);
}

#endif /* LOOPBACKPHY_LOGIC_H */
