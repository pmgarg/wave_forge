/* Byte-level interface of the Transceiver C reference logic (see xcvr_ref.c). */
#ifndef XCVR_REF_H
#define XCVR_REF_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* request kinds: the mailbox command op numbers of the fpga_sv implementation */
enum { XREF_OP_CREATE = 0, XREF_OP_STOP, XREF_OP_TUNE, XREF_OP_LOCK, XREF_OP_RESET, XREF_OP_SILENCE,
       XREF_OP_STROBE, XREF_OP_TIME, XREF_OP_PKT_LEN, XREF_OPS };

/* output streams */
enum { XREF_RX0 = 0, XREF_CREATE_REPLY, XREF_STOP_REPLY, XREF_TUNE_REPLY, XREF_TIME_REPLY, XREF_EVENTS,
       XREF_ERRORS, XREF_GAIN, XREF_PKT_LEN_REPLY, XREF_STREAMS };

typedef struct {
    uint8_t tx_channels, rx_channels;
    uint32_t min_lead_time_ns, loopback_delay_ns, reset_duration_ns, strobe_timeout_ns, strobe_period_ns;
    uint32_t error_policy;
    uint8_t agc_enabled;
    int32_t agc_target_mdbfs;
    uint32_t agc_attack_mdb, agc_decay_mdb;
} xref_props;

typedef struct {
    uint32_t tx_state, rx_state, channel_states, bursts_started, bursts_done, late_requests, tx_blocks,
        rx_blocks, tx_underflows, rx_overflows, tx_discarded, strobes, strobe_timeouts, policy_actions,
        agc_changes, rx_packet_length;
} xref_counters_t;

int xref_runtime_init(void);                         /* once, first */
int xref_init(const xref_props *p, uint64_t t0);   /* fresh instance, up, configured; 0 on success */
void xref_shut_down(void);
void xref_tick(uint64_t ns);                         /* clock to ns, then the gate timer (service) */
int xref_command(unsigned op, const uint8_t *bytes, size_t len);   /* -1: the bytes do not decode */
int xref_tx(const uint8_t *bytes, size_t len);
uint32_t xref_count(unsigned stream);
int xref_take(unsigned stream, uint32_t index, uint8_t *buf, size_t cap, size_t *len);
void xref_clear(void);
void xref_counters(xref_counters_t *c);
uint64_t xref_refused_outputs(void);
/* rx0 messages the blocks held now would give at the packet length in force (the testbench keeps
 * this within the harness's capture of rx0) */
uint32_t xref_pending_packets(void);
uint32_t xref_capture_max(unsigned stream);

#ifdef __cplusplus
}
#endif
#endif
