/* TdmaMac logic shared by the linux_c and rtos_c implementations (library reference logic).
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
#ifndef TDMAMAC_LOGIC_H
#define TDMAMAC_LOGIC_H

#include <string.h>

#include "TdmaMac.h"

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

static inline wf_status mac_initialize(TdmaMac *self)
{
    memset(TdmaMac_state_of(self), 0, sizeof(TdmaMac_state));
    TdmaMac_set_slots(self, 0u);
    TdmaMac_set_tx_bursts(self, 0u);
    TdmaMac_set_rx_bursts(self, 0u);
    TdmaMac_set_queue_drops(self, 0u);
    return WF_OK;
}

static inline wf_status mac_stop(TdmaMac *self)
{
    const TdmaMac_state *s = TdmaMac_state_of(self);

    if (s->tx_overflow != 0u || s->rx_overflow != 0u || s->oversize != 0u || s->malformed != 0u) {
        wf_log("%s: dropped %lu (transmit FIFO full), %lu (receive FIFO full), %lu (too long), %lu (malformed)",
               TdmaMac_instance_id(self), (unsigned long)s->tx_overflow, (unsigned long)s->rx_overflow,
               (unsigned long)s->oversize, (unsigned long)s->malformed);
    }
    return WF_OK;
}

/* A scheduler that may release nothing would stall the waveform: refuse a budget of 0. */
static inline wf_status mac_configure(TdmaMac *self, uint32_t prop_index)
{
    if (prop_index == TDMAMAC_PROP_SLOT_BUDGET && TdmaMac_get_slot_budget(self) == 0u) {
        return WF_INVALID;
    }
    if (prop_index == TDMAMAC_PROP_QUEUE_LIMIT
        && (TdmaMac_get_queue_limit(self) == 0u || TdmaMac_get_queue_limit(self) > MAC_FIFO_CAPACITY)) {
        return WF_INVALID;   /* the FIFO is a fixed array of MAC_FIFO_CAPACITY PDUs */
    }
    return WF_OK;
}

/* ---- downlink: application -> PHY ------------------------------------------------ */

/* A PDU from the application: queue it for a later slot. */
static inline void mac_from_app(TdmaMac *self, const Pdu *pdu)
{
    TdmaMac_state *s = TdmaMac_state_of(self);
    Pdu *slot;

    if (pdu->payload_len > MAC_MAX_PDU_PAYLOAD) {
        s->oversize++;
        return;
    }
    slot = (s->tx.count < TdmaMac_get_queue_limit(self)) ? mac_fifo_push(&s->tx) : NULL;
    if (slot == NULL) {
        s->tx_overflow++;
        TdmaMac_set_queue_drops(self, s->tx_overflow + s->rx_overflow);
        return;
    }
    mac_pdu_copy(slot, pdu);
}

/* Pass queued PDUs up to the application while its queue takes them. */
static inline void mac_drain_rx(TdmaMac *self)
{
    TdmaMac_state *s = TdmaMac_state_of(self);
    const Pdu *pdu;

    while ((pdu = mac_fifo_front(&s->rx)) != NULL) {
        Pdu *out = NULL;

        if (TdmaMac_to_app_loan(self, &out) != WF_OK) {
            return;   /* still full: try again on the next slot */
        }
        mac_pdu_copy(out, pdu);
        (void)TdmaMac_to_app_commit(self, out);
        mac_fifo_pop(&s->rx);
    }
}

/* Slot tick: release at most slot_budget PDUs, oldest first, as bursts. */
static inline void mac_slot(TdmaMac *self, uint64_t now_us)
{
    TdmaMac_state *s = TdmaMac_state_of(self);
    const uint32_t budget = TdmaMac_get_slot_budget(self);
    const Pdu *pdu;

    (void)now_us;
    s->slot++;
    TdmaMac_set_slots(self, s->slot);
    mac_drain_rx(self);

    for (uint32_t released = 0; released < budget && (pdu = mac_fifo_front(&s->tx)) != NULL; released++) {
        Burst *burst = NULL;

        if (TdmaMac_to_phy_loan(self, &burst) != WF_OK) {
            return;   /* PHY queue full: the PDUs stay queued, in order */
        }
        burst->slot = s->slot;
        burst->seq = pdu->seq;
        burst->payload[0] = (uint8_t)(pdu->dst & 0xFFu);
        burst->payload[1] = (uint8_t)(pdu->dst >> 8);
        memcpy(&burst->payload[MAC_HEADER_BYTES], pdu->payload, pdu->payload_len);
        burst->payload_len = (uint16_t)(pdu->payload_len + MAC_HEADER_BYTES);
        (void)TdmaMac_to_phy_commit(self, burst);
        mac_fifo_pop(&s->tx);
        TdmaMac_set_tx_bursts(self, ++s->tx_bursts);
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
static inline void mac_from_phy(TdmaMac *self, const Burst *burst)
{
    TdmaMac_state *s = TdmaMac_state_of(self);
    Pdu *out = NULL;

    if (burst->payload_len < MAC_HEADER_BYTES || burst->payload_len > sizeof burst->payload) {
        s->malformed++;
        return;
    }
    TdmaMac_set_rx_bursts(self, ++s->rx_bursts);
    mac_drain_rx(self);
    if (s->rx.count == 0u && TdmaMac_to_app_loan(self, &out) == WF_OK) {
        mac_burst_to_pdu(out, burst);
        (void)TdmaMac_to_app_commit(self, out);
        return;
    }
    out = mac_fifo_push(&s->rx);
    if (out == NULL) {
        s->rx_overflow++;
        TdmaMac_set_queue_drops(self, s->tx_overflow + s->rx_overflow);
        return;
    }
    mac_burst_to_pdu(out, burst);
}

#endif /* TDMAMAC_LOGIC_H */
