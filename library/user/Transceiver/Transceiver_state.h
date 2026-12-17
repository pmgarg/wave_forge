/* State of one Transceiver instance (library reference logic). Fixed size, no heap.
 *
 * Included by the generated Transceiver.h after the message headers, so the message
 * types (XcvrSampleBlock, ...) are known here.
 */
#ifndef TRANSCEIVER_STATE_H
#define TRANSCEIVER_STATE_H

#include <stdbool.h>
#include <stdint.h>

#define XCVR_MAX_BURSTS 16u     /* bursts known at once (planned, running or recently ended) */
#define XCVR_HOLD_BLOCKS 32u    /* transmit blocks held until their air time */
#define XCVR_MAX_PRESETS 8u     /* tuning presets 0..7 */
#define XCVR_MAX_PENDING_TUNES 4u
#define XCVR_MAX_CHANNELS 4u    /* per direction; tx_channels / rx_channels are 1..4 */

typedef struct {
    bool used;
    bool started;
    bool done;
    bool aborted;
    bool strobed;               /* waiting for a strobe: start_ns not known yet */
    uint8_t direction;          /* 0 transmit, 1 receive */
    uint8_t channel_mask;
    uint16_t preset;            /* 65535: none */
    uint32_t id;
    uint32_t length;            /* samples; 0 open until stop */
    uint32_t rate_hz;           /* sample rate the burst runs at (fixed at creation) */
    uint64_t start_ns;          /* transceiver time of sample 0 */
    uint64_t end_ns;            /* transceiver time after the last sample; UINT64_MAX while open */
    uint64_t delay_ns;          /* strobed: start = strobe time + delay_ns */
    uint64_t strobe_deadline_ns;/* strobed: no strobe by then is a strobe timeout */
} xcvr_burst;

typedef struct {
    bool used;
    uint32_t burst_id;
    uint64_t air_ns;            /* transceiver time of the block's first sample on air */
    uint64_t release_ns;        /* air_ns + loopback delay: when it is returned on rx0 */
    uint64_t base_ns;           /* burst start + loopback delay: receive time of burst sample 0 */
    uint32_t rate_hz;           /* the burst's sample rate (the stamps of the later packets) */
    XcvrSampleBlock block;
} xcvr_hold;

typedef struct {
    bool valid;
    uint32_t sample_rate_hz;
    uint32_t bandwidth_hz;
    uint64_t carrier_hz;
    int32_t gain_mdb;
} xcvr_preset;

typedef struct {
    bool used;
    uint16_t preset;
    uint64_t apply_at_ns;
} xcvr_pending_tune;

typedef struct {
    /* For unit tests only: when non-zero the model reads this as the transceiver time
     * instead of the platform clock, so tests are deterministic. */
    uint64_t clock_override_ns;

    xcvr_burst bursts[XCVR_MAX_BURSTS];
    xcvr_hold hold[XCVR_HOLD_BLOCKS];
    xcvr_preset presets[XCVR_MAX_PRESETS];
    xcvr_pending_tune pending[XCVR_MAX_PENDING_TUNES];

    /* Front end as currently tuned. */
    uint64_t carrier_hz;
    uint32_t sample_rate_hz;
    uint32_t bandwidth_hz;
    int32_t gain_mdb;
    uint8_t gain_lock_mask;    /* receive channels whose gain is locked */
    bool silenced;
    uint32_t rx_packet_length;  /* samples per receive packet (rx_packets.set_length), 1..256 */

    /* Simulated AGC: receive gain per channel (starts at the tuned gain). */
    int32_t rx_gain_mdb[XCVR_MAX_CHANNELS];
    int32_t last_level_mdbfs[XCVR_MAX_CHANNELS];

    /* Channel state machine: RESETTING until this time, per direction and channel. */
    uint64_t resetting_until[2][XCVR_MAX_CHANNELS];
    bool reset_pending;         /* the "reset done" event is still to be sent */
    uint8_t reset_mask;         /* channels of that pending reset */
    uint64_t reset_done_ns;
    uint8_t last_state[2][XCVR_MAX_CHANNELS];   /* for state change events */

    /* Strobes (ApplicationStrobe): from mgmt.strobe or the periodic source. */
    uint64_t next_strobe_ns;    /* periodic source: next strobe; 0 off */
    bool has_last_strobe;
    uint64_t last_strobe_ns;

    /* Reference for relative creation, per direction. */
    bool has_last[2];
    uint64_t last_end_ns[2];    /* UINT64_MAX while the last burst is open */

    bool has_last_start;
    uint64_t last_start_ns;

    uint64_t armed_ns;          /* deadline the one-shot `due` timer is armed for; 0 none */
    uint64_t settled_ns;        /* the front end is TUNING until this time */
    uint64_t serviced_ns;       /* time of the last xcvr_service */

    uint32_t bursts_started;
    uint32_t bursts_done;
    uint32_t late_requests;
    uint32_t tx_blocks;
    uint32_t rx_blocks;
    uint32_t tx_underflows;
    uint32_t rx_overflows;
    uint32_t tx_discarded;
    uint32_t errors_sent;
    uint32_t events_sent;
    uint32_t strobes;
    uint32_t strobe_timeouts;
    uint32_t policy_actions;
    uint32_t agc_changes;
} Transceiver_state;

#endif /* TRANSCEIVER_STATE_H */
