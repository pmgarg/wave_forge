/* Test pattern of the reference application: how a PDU is filled from its sequence
 * number and how a returned PDU is checked. Shared by the component and its tests.
 */
#ifndef APPSOURCE_PDU_H
#define APPSOURCE_PDU_H

#include <stdbool.h>
#include <stdint.h>

#include "Pdu.h"

/* The reference MAC puts a 2-byte header in front of the payload inside a 256-byte
 * burst, so the application payload is limited to 254 bytes. */
#define APP_MAX_PAYLOAD 254u

/* Flow control of the sender: at most APP_BURST PDUs per timer tick and at most
 * APP_WINDOW PDUs on their way through MAC and PHY. The window is smaller than every
 * queue on the path (the model gives them 32 or 64 places), so no stage can overflow
 * however slowly a stage runs, for example a simulated FPGA. */
#define APP_BURST 4u
#define APP_WINDOW 16u

static inline uint16_t app_pdu_dst(uint32_t seq)
{
    return (uint16_t)(seq * 7u + 1u);
}

static inline uint8_t app_pdu_byte(uint32_t seq, uint32_t index)
{
    return (uint8_t)(seq * 31u + index * 7u + 3u);
}

static inline void app_pdu_fill(Pdu *pdu, uint32_t seq, uint16_t payload_len)
{
    pdu->seq = seq;
    pdu->dst = app_pdu_dst(seq);
    pdu->payload_len = payload_len;
    for (uint32_t i = 0; i < payload_len; i++) {
        pdu->payload[i] = app_pdu_byte(seq, i);
    }
}

/* True when the PDU is exactly what app_pdu_fill(seq, payload_len) produced. */
static inline bool app_pdu_intact(const Pdu *pdu, uint16_t payload_len)
{
    if (pdu->payload_len != payload_len || pdu->dst != app_pdu_dst(pdu->seq)) {
        return false;
    }
    for (uint32_t i = 0; i < payload_len; i++) {
        if (pdu->payload[i] != app_pdu_byte(pdu->seq, i)) {
            return false;
        }
    }
    return true;
}

#endif /* APPSOURCE_PDU_H */
