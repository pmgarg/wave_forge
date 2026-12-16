/* State of one Modem instance (showcase user logic). */
#ifndef MODEM_STATE_H
#define MODEM_STATE_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

#define MODEM_NAME_CAP 32u          /* waveform_name: 31 characters and the terminator */
#define MODEM_HOPS_CAP 8u           /* hop_set: at most 8 frequencies */

/* All hooks of the Modem run in its one context (`main`); on_stop runs on the control
 * thread and reads the atomics only. */
typedef struct {
    /* Configuration latched when the mode changes to transmit, so that frames on their
     * way are judged by the settings they were built with. */
    char name[MODEM_NAME_CAP];
    uint32_t hops[MODEM_HOPS_CAP];
    uint32_t hop_count;
    uint16_t preamble_len;
    uint32_t sync_word;
    bool crc;
    uint32_t total;

    uint32_t next_seq;              /* next sequence number to send */
    uint32_t expected_seq;          /* next sequence number that should come back */
    uint32_t stall_ticks;           /* ticks without a returning frame while some are on their way */
    uint64_t deadline_us;
    uint32_t refused;               /* sends refused because the connection was disconnected */
    uint32_t resends;               /* go-back after a stall */

    atomic_bool transmitting;
    atomic_bool finished;
    atomic_bool timed_out;
    atomic_uint ok;
    atomic_uint corrupted;
    atomic_uint resets;
} Modem_state;

#endif /* MODEM_STATE_H */
