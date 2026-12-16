/* State of one TdmaMac instance (library reference logic).
 *
 * Two fixed-capacity FIFOs of PDUs, stored by value inside the generated instance:
 * no heap, on Linux and on the RTOS alike. Everything runs in context `sched`, so
 * no locking is needed.
 */
#ifndef TDMAMAC_STATE_H
#define TDMAMAC_STATE_H

#include <stdint.h>

#include "Pdu.h"

#define MAC_FIFO_CAPACITY 64u

typedef struct {
    Pdu items[MAC_FIFO_CAPACITY];
    uint32_t head;    /* index of the oldest PDU */
    uint32_t count;
} mac_fifo;

typedef struct {
    mac_fifo tx;              /* PDUs from the application waiting for a slot */
    mac_fifo rx;              /* PDUs for the application that did not fit its queue yet */
    uint32_t slot;            /* slot counter, also published as property `slots` */
    uint32_t tx_bursts;       /* bursts sent to the PHY */
    uint32_t rx_bursts;       /* bursts received from the PHY */
    uint32_t tx_overflow;     /* PDUs dropped because the transmit FIFO was full */
    uint32_t rx_overflow;     /* PDUs dropped because the receive FIFO was full */
    uint32_t oversize;        /* PDUs too long for one burst */
    uint32_t malformed;       /* bursts without a valid MAC header */
} TdmaMac_state;

#endif /* TDMAMAC_STATE_H */
