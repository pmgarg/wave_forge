/* State of the XcvrLoopbackApp instance (example user logic). Fixed size, no heap. */
#ifndef XCVRLOOPBACKAPP_STATE_H
#define XCVRLOOPBACKAPP_STATE_H

#include <stdbool.h>
#include <stdint.h>

#define APP_MAX_BURSTS 16u

typedef struct {
    bool used;
    bool acked;
    bool expect_data;         /* every block must come back with a correct stamp */
    uint8_t kind;             /* APP_KIND_* */
    int32_t status;           /* from the ack */
    uint32_t id;
    uint32_t length;          /* samples */
    uint32_t blocks_total;
    uint32_t blocks_sent;
    uint32_t blocks_rx;       /* blocks back complete (their last packet, flag 8) */
    uint32_t packets_rx;
    uint32_t packet_len;      /* receive packet length in force for this burst (XCVR-LAST) */
    uint64_t planned_start_ns;
} app_burst;

typedef struct {
    uint32_t phase;
    uint64_t phase_since_ns;
    uint64_t t0_ns;           /* transceiver time read before scheduling */
    int64_t xcvr_offset_ns;   /* transceiver time - this process's terminal time, at T0 */
    uint32_t rate_hz;         /* from the tune reply */
    uint32_t requests_sent;   /* create requests of the schedule phase */
    uint32_t requests_planned;
    uint32_t acks;
    app_burst bursts[APP_MAX_BURSTS];
    uint64_t probe_end_ns;
    bool probe_second_sent;
    bool late_error_seen;
    bool silenced_error_seen;
    bool gain_locked_seen;
    uint32_t ev_tx_started;
    uint32_t ev_tx_stopped;
    uint32_t ev_rx_started;
    uint32_t ev_rx_stopped;
    uint32_t ev_silence_on;
    uint32_t ev_silence_off;
    uint32_t ev_reset;
    uint32_t ev_tuned;
    uint32_t ev_state;        /* channel state change events */
    bool resetting_seen;      /* a channel entered RESETTING after the reset request */
    bool strobe_seen;
    uint64_t strobe_ns;       /* capture time of the strobe, from its event */
    bool strobed_ok;
    uint32_t unexpected;      /* replies, errors or events that should not have happened */
    uint32_t stamp_errors;
    uint32_t rx_blocks;
    uint32_t rx_packets;
    /* XCVR-LAST, the packet phase: rx_packets.set_length(100), a refused set_length(0), then a
     * burst whose blocks come back as packets of 100, 100 and 56 samples. */
    bool pkt_len_set;         /* set_length(100) answered with status 0 and length 100 */
    bool pkt_refused_ack;     /* set_length(0) answered with status -1 and the length 100 in force */
    bool pkt_refused_error;   /* ... and reported as error 8 */
    bool pkt_stop_seen;       /* the stop event of the packet burst */
    bool packets_ok;          /* the packet phase passed */
    uint32_t underflows;
    uint32_t accepted;
    uint32_t refused_late;
    uint32_t events;
    uint64_t max_lag_ns;
    bool finished;
    char why[96];             /* first failure, for the run report */
} XcvrLoopbackApp_state;

#endif /* XCVRLOOPBACKAPP_STATE_H */
