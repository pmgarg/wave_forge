/* State of one AppSource instance (reference waveform).
 *
 * AppSource has two execution contexts: `gen` runs the tick timer and sends, `rxc`
 * runs the receive handler. Each context owns its part of the state; the few values
 * both contexts look at are atomics. Everything is fixed size and lives inside the
 * generated instance: no heap.
 */
#ifndef APPSOURCE_STATE_H
#define APPSOURCE_STATE_H

#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    /* owned by context `gen` (timer tick) */
    uint32_t next_seq;          /* next sequence number to send */
    uint64_t deadline_us;       /* the run fails when it is not complete by then */
    uint32_t full_retries;      /* ticks on which the transmit queue was full */
    uint32_t send_errors;       /* sends refused for another reason */
    bool tune_sent;             /* the TuneReq went out */
    bool slot_sent;             /* the SlotReq went out */
    bool flush_sent;            /* the FlushCmd went out */

    /* owned by context `rxc` (receive handler) */
    uint32_t expected_seq;      /* next sequence number that should come back */

    /* shared: written by one context, read by the other and by on_stop */
    atomic_bool ticked;         /* the timer ran at least once */
    atomic_bool finished;       /* the verdict is in; stop was requested */
    atomic_bool timed_out;
    atomic_uint returned;       /* sequence numbers accounted for; the sender's window reads it */
    atomic_uint ok;             /* PDUs that came back intact and in order */
    atomic_uint lost;           /* sequence numbers that were skipped */
    atomic_uint duplicated;     /* sequence numbers seen again */
    atomic_uint corrupted;      /* PDUs whose content was wrong */
    atomic_bool pdus_done;      /* every PDU is accounted for */
    atomic_uint tune_acks;      /* TuneAck replies that matched the request */
    atomic_uint slot_acks;      /* SlotAck replies that matched the request */
    atomic_uint bad_replies;    /* replies with the wrong req_id or content */
} AppSource_state;

#endif /* APPSOURCE_STATE_H */
