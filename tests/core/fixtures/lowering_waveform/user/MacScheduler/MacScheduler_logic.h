/* MacScheduler logic shared by the linux_c and rtos_c implementations.
 *
 * The scheduler queues PDUs from the application and releases at most `slot_budget`
 * of them per slot tick as bursts to the PHY. A burst that comes back from the PHY is
 * turned into a PDU again and passed up to the application.
 *
 * Burst layout: a 2-byte MAC header (destination, little endian) followed by the PDU
 * payload. The burst's own `seq` field carries the PDU sequence number.
 *
 * The same code runs on Linux and on the RTOS: it only uses the generated component
 * API, fixed-size state and no heap. The two implementation files include this header
 * and forward the hooks to the mac_* functions below.
 */
#ifndef MACSCHEDULER_LOGIC_H
#define MACSCHEDULER_LOGIC_H

#include <string.h>

#include "MacScheduler.h"

#define MAC_HEADER_BYTES 2u
#define MAC_MAX_PDU_PAYLOAD (sizeof(((Burst *)0)->payload) - MAC_HEADER_BYTES)

/* ---- fixed-capacity FIFO ------------------------------------------------------ */

/* Slot for a new element at the tail, or NULL when the FIFO is full. */
static inline Pdu *mac_fifo_push(mac_fifo *f)
{
    if (f->count == MAC_FIFO_CAPACITY) {
        return NULL;
    }
    return &f->items[(f->head + f->count++) % MAC_FIFO_CAPACITY];
}

/* Oldest element, or NULL when the FIFO is empty. */
static inline const Pdu *mac_fifo_front(const mac_fifo *f)
{
    return (f->count != 0u) ? &f->items[f->head] : NULL;
}

static inline void mac_fifo_pop(mac_fifo *f)
{
    if (f->count != 0u) {
        f->head = (f->head + 1u) % MAC_FIFO_CAPACITY;
        f->count--;
    }
}

/* Copy only the used part of a PDU. */
static inline void mac_pdu_copy(Pdu *to, const Pdu *from)
{
    to->seq = from->seq;
    to->dst = from->dst;
    to->payload_len = from->payload_len;
    memcpy(to->payload, from->payload, from->payload_len);
}

/* ---- lifecycle ------------------------------------------------------------------ */

static inline wf_status mac_initialize(MacScheduler *self)
{
    memset(MacScheduler_state_of(self), 0, sizeof(MacScheduler_state));
    MacScheduler_set_slots(self, 0u);
    MacScheduler_set_slot_requests(self, 0u);
    MacScheduler_set_flushes(self, 0u);
    return WF_OK;
}

static inline wf_status mac_stop(MacScheduler *self)
{
    const MacScheduler_state *s = MacScheduler_state_of(self);

    if (s->tx_overflow != 0u || s->rx_overflow != 0u || s->oversize != 0u || s->malformed != 0u) {
        wf_log("%s: dropped %lu (transmit FIFO full), %lu (receive FIFO full), %lu (too long), %lu (malformed)",
               MacScheduler_instance_id(self), (unsigned long)s->tx_overflow, (unsigned long)s->rx_overflow,
               (unsigned long)s->oversize, (unsigned long)s->malformed);
    }
    return (s->reply_failures == 0u) ? WF_OK : WF_IO;
}

/* ---- management: operations interface MacMgmt, server side ------------------------ */

/* Operation set_slot (request SlotReq, reply SlotAck). The interface is lowered to push
 * connections: the request arrives on provides port `mgmt_set_slot`, the reply leaves on
 * uses port `mgmt_set_slot_reply`. The reply carries the request's req_id. */
static inline void mac_mgmt_set_slot(MacScheduler *self, const SlotReq *req)
{
    MacScheduler_state *s = MacScheduler_state_of(self);
    SlotAck *ack = NULL;

    if (MacScheduler_mgmt_set_slot_reply_loan(self, &ack) != WF_OK) {
        s->reply_failures++;
        return;
    }
    ack->req_id = req->req_id;
    ack->slot = s->slot;
    ack->slot_budget = MacScheduler_get_slot_budget(self);
    if (MacScheduler_mgmt_set_slot_reply_commit(self, ack) != WF_OK) {
        s->reply_failures++;
        return;
    }
    s->slot_requests++;
    MacScheduler_set_slot_requests(self, s->slot_requests);
}

/* Operation flush (request FlushCmd, no reply): provides port `mgmt_flush`. The fixture only
 * counts the command; PDUs in flight belong to the loopback check and are kept. */
static inline void mac_mgmt_flush(MacScheduler *self, const FlushCmd *cmd)
{
    MacScheduler_state *s = MacScheduler_state_of(self);

    (void)cmd;
    s->flushes++;
    MacScheduler_set_flushes(self, s->flushes);
}

/* A scheduler that may release nothing would stall the waveform: refuse a budget of 0. */
static inline wf_status mac_configure(MacScheduler *self, uint32_t prop_index)
{
    if (prop_index == MACSCHEDULER_PROP_SLOT_BUDGET && MacScheduler_get_slot_budget(self) == 0u) {
        return WF_INVALID;
    }
    return WF_OK;
}

/* ---- downlink: application -> PHY ------------------------------------------------ */

/* A PDU from the application: queue it for a later slot. */
static inline void mac_from_app(MacScheduler *self, const Pdu *pdu)
{
    MacScheduler_state *s = MacScheduler_state_of(self);
    Pdu *slot;

    if (pdu->payload_len > MAC_MAX_PDU_PAYLOAD) {
        s->oversize++;
        return;
    }
    slot = mac_fifo_push(&s->tx);
    if (slot == NULL) {
        s->tx_overflow++;
        return;
    }
    mac_pdu_copy(slot, pdu);
}

/* Pass queued PDUs up to the application while its queue takes them. */
static inline void mac_drain_rx(MacScheduler *self)
{
    MacScheduler_state *s = MacScheduler_state_of(self);
    const Pdu *pdu;

    while ((pdu = mac_fifo_front(&s->rx)) != NULL) {
        Pdu *out = NULL;

        if (MacScheduler_to_app_loan(self, &out) != WF_OK) {
            return;   /* still full: try again on the next slot */
        }
        mac_pdu_copy(out, pdu);
        (void)MacScheduler_to_app_commit(self, out);
        mac_fifo_pop(&s->rx);
    }
}

/* Slot tick: release at most slot_budget PDUs, oldest first, as bursts. */
static inline void mac_slot(MacScheduler *self, uint64_t now_us)
{
    MacScheduler_state *s = MacScheduler_state_of(self);
    const uint32_t budget = MacScheduler_get_slot_budget(self);
    const Pdu *pdu;

    (void)now_us;
    s->slot++;
    MacScheduler_set_slots(self, s->slot);
    mac_drain_rx(self);

    for (uint32_t released = 0; released < budget && (pdu = mac_fifo_front(&s->tx)) != NULL; released++) {
        Burst *burst = NULL;

        if (MacScheduler_to_phy_loan(self, &burst) != WF_OK) {
            return;   /* PHY queue full: the PDUs stay queued, in order */
        }
        burst->slot = s->slot;
        burst->seq = pdu->seq;
        burst->payload[0] = (uint8_t)(pdu->dst & 0xFFu);
        burst->payload[1] = (uint8_t)(pdu->dst >> 8);
        memcpy(&burst->payload[MAC_HEADER_BYTES], pdu->payload, pdu->payload_len);
        burst->payload_len = (uint16_t)(pdu->payload_len + MAC_HEADER_BYTES);
        (void)MacScheduler_to_phy_commit(self, burst);
        mac_fifo_pop(&s->tx);
    }
}

/* ---- uplink: PHY -> application -------------------------------------------------- */

static inline void mac_burst_to_pdu(Pdu *pdu, const Burst *burst)
{
    pdu->seq = burst->seq;
    pdu->dst = (uint16_t)(burst->payload[0] | ((uint16_t)burst->payload[1] << 8));
    pdu->payload_len = (uint16_t)(burst->payload_len - MAC_HEADER_BYTES);
    memcpy(pdu->payload, &burst->payload[MAC_HEADER_BYTES], pdu->payload_len);
}

/* A burst from the PHY: strip the MAC header and pass the PDU up. When the
 * application's queue is full the PDU waits in the receive FIFO, so order is kept. */
static inline void mac_from_phy(MacScheduler *self, const Burst *burst)
{
    MacScheduler_state *s = MacScheduler_state_of(self);
    Pdu *out = NULL;

    if (burst->payload_len < MAC_HEADER_BYTES || burst->payload_len > sizeof burst->payload) {
        s->malformed++;
        return;
    }
    mac_drain_rx(self);
    if (s->rx.count == 0u && MacScheduler_to_app_loan(self, &out) == WF_OK) {
        mac_burst_to_pdu(out, burst);
        (void)MacScheduler_to_app_commit(self, out);
        return;
    }
    out = mac_fifo_push(&s->rx);
    if (out == NULL) {
        s->rx_overflow++;
        return;
    }
    mac_burst_to_pdu(out, burst);
}

#endif /* MACSCHEDULER_LOGIC_H */
