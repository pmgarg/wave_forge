/* State of one EchoApp instance (mailbox test fixture, tests/fpga/mbox).
 *
 * Fixed-size members only: the instance is embedded by value in static storage.
 */
#ifndef ECHOAPP_STATE_H
#define ECHOAPP_STATE_H

#include <stdbool.h>
#include <stdint.h>

#define ECHOAPP_IN_FLIGHT_MAX 6u      /* echo requests outstanding at once (c_ctl depth is 8) */
#define ECHOAPP_POKES 3u              /* poke commands sent after the echo rounds */
#define ECHOAPP_TICKS_PER_POKE 4u
#define ECHOAPP_DEADLINE_US 30000000u /* the whole exchange must finish within 30 s */

typedef struct {
    uint32_t sent;            /* echo requests sent */
    uint32_t replies;         /* echo replies received */
    uint32_t pokes_sent;
    uint32_t ticks;           /* Tick packets received */
    uint32_t errors;
    uint64_t last_reply_ns;   /* PL time of the previous reply */
    uint64_t last_tick_ns;    /* PL time of the previous tick */
    uint64_t max_skew_ns;     /* largest |host terminal time - PL time| at receipt */
    uint64_t start_us;
    bool started;
    bool finished;
    char why[96];
} EchoApp_state;

#endif /* ECHOAPP_STATE_H */
