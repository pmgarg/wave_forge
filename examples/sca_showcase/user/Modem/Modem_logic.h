/* Modem logic shared by the Linux and the RTOS implementation (showcase user logic).
 *
 * The modem is idle until the controller calls the operation `set_mode` of interface
 * ModemMgmt with mode 1. It then sends `total_frames` frames, each on the next frequency
 * of `hop_set` and carrying `waveform_name` in the layout given by `framing`, and checks
 * every frame that the radio loops back. When all have returned it publishes the result
 * and asks the application manager to stop.
 *
 * What it shows: string, struct and sequence properties read with the generated getters
 * (whole values, never half an update), on_configure refusing a value, a read-only
 * string property, the server side of an operations interface (one operation with a
 * reply, one without), and a send that is refused while a connection is disconnected.
 *
 * No heap, no blocking calls.
 */
#ifndef MODEM_LOGIC_H
#define MODEM_LOGIC_H

#include <string.h>

#include "Modem.h"

#define MODEM_BURST 2u                    /* frames per timer tick at most */
#define MODEM_WINDOW 8u                   /* frames on their way at most: no queue can overflow */
#define MODEM_MAX_PREAMBLE 16u            /* 16 + 4 + 31 + 1 bytes fit the 64-byte payload */
#define MODEM_STALL_TICKS 400u            /* go back to the last returned frame after that many silent ticks */
#define MODEM_TIMEOUT_BASE_US 3000000u
#define MODEM_TIMEOUT_PER_FRAME_US 5000u

/* Fill one frame from its sequence number and the latched configuration. */
static inline void modem_build(const Modem_state *s, uint32_t seq, Frame *f)
{
    uint32_t n = 0;
    uint8_t sum = (uint8_t)seq;

    memset(f, 0, sizeof *f);
    f->seq = seq;
    f->freq_khz = (s->hop_count != 0u) ? s->hops[seq % s->hop_count] : 0u;
    for (uint32_t i = 0; i < s->preamble_len; i++) {
        f->payload[n++] = 0x55u;
    }
    for (uint32_t i = 0; i < 4u; i++) {
        f->payload[n++] = (uint8_t)(s->sync_word >> (8u * i));
    }
    for (uint32_t i = 0; s->name[i] != '\0'; i++) {
        f->payload[n++] = (uint8_t)s->name[i];
    }
    if (s->crc) {
        for (uint32_t i = 0; i < n; i++) {
            sum = (uint8_t)(sum + f->payload[i]);
        }
        f->payload[n++] = sum;
    }
    f->payload_len = (uint16_t)n;
}

static inline void modem_finish(Modem *self, const char *text)
{
    Modem_state *s = Modem_state_of(self);

    if (!atomic_exchange(&s->finished, true)) {
        Modem_set_status_text(self, text);
        Modem_request_stop(self);
    }
}

static inline wf_status modem_initialize(Modem *self)
{
    Modem_state *s = Modem_state_of(self);

    memset(s, 0, sizeof *s);
    atomic_init(&s->transmitting, false);
    atomic_init(&s->finished, false);
    atomic_init(&s->timed_out, false);
    atomic_init(&s->ok, 0u);
    atomic_init(&s->corrupted, 0u);
    atomic_init(&s->resets, 0u);
    Modem_set_mode(self, 0u);
    Modem_set_frames_ok(self, 0u);
    Modem_set_resets(self, 0u);
    Modem_set_status_text(self, "idle");
    return WF_OK;
}

/* What went wrong in the run, as the verdict (Modem_report_result): either makes the
 * process result "failed". The status of on_stop only says whether stopping went wrong,
 * and nothing does: it is always WF_OK, so the modem also stops and starts again in the
 * middle of a run (wf run --cycle-component modem). Fixed reasons: no formatting library. */
static inline wf_status modem_stop(Modem *self)
{
    Modem_state *s = Modem_state_of(self);
    const unsigned ok = atomic_load(&s->ok);
    const unsigned corrupted = atomic_load(&s->corrupted);

    if (!atomic_load(&s->transmitting)) {
        return WF_OK;   /* stopped before the controller switched the modem on: nothing to judge */
    }
    wf_log("%s: %u of %lu frames returned intact, %u corrupted; %lu sends refused while disconnected, %lu go-backs",
           Modem_instance_id(self), ok, (unsigned long)s->total, corrupted,
           (unsigned long)s->refused, (unsigned long)s->resends);
    if (atomic_load(&s->timed_out)) {
        Modem_report_result(self, false, "Modem: timed out before every frame came back");
    } else if (corrupted != 0u) {
        Modem_report_result(self, false, "Modem: frames came back corrupted");
    }
    return WF_OK;
}

/* The end of the run: one stopped before every frame came back is incomplete, and fails. */
static inline wf_status modem_release(Modem *self)
{
    Modem_state *s = Modem_state_of(self);

    if (atomic_load(&s->transmitting) && atomic_load(&s->ok) != s->total) {
        Modem_report_result(self, false, "Modem: stopped before every frame came back (incomplete run)");
    }
    return WF_OK;
}

/* A new value is already visible through the getter. WF_INVALID restores the old one. */
static inline wf_status modem_configure(Modem *self, uint32_t prop_index)
{
    switch (prop_index) {
    case MODEM_PROP_FRAMING: {
        Modem_framing_t framing;

        Modem_get_framing(self, &framing);
        return (framing.preamble_len <= MODEM_MAX_PREAMBLE) ? WF_OK : WF_INVALID;
    }
    case MODEM_PROP_HOP_SET: {
        Modem_hop_set_t hops;

        Modem_get_hop_set(self, &hops);
        return (hops.count != 0u) ? WF_OK : WF_INVALID;   /* at least one frequency */
    }
    default:
        return WF_OK;
    }
}

/* Operation `set_mode` of ModemMgmt (request with a reply). */
static inline void modem_set_mode(Modem *self, const ModeReq *req)
{
    Modem_state *s = Modem_state_of(self);
    ModeAck *ack = NULL;

    if (req->mode == 1u && !atomic_load(&s->transmitting)) {
        Modem_framing_t framing;
        Modem_hop_set_t hops;

        Modem_get_waveform_name(self, s->name);
        Modem_get_framing(self, &framing);
        Modem_get_hop_set(self, &hops);
        s->preamble_len = framing.preamble_len;
        s->sync_word = framing.sync_word;
        s->crc = framing.crc;
        s->hop_count = hops.count;
        memcpy(s->hops, hops.items, sizeof s->hops);
        s->total = Modem_get_total_frames(self);
        s->next_seq = 0u;
        s->expected_seq = 0u;
        Modem_set_status_text(self, "transmitting");
        Modem_set_mode(self, 1u);
        atomic_store(&s->transmitting, true);
    }
    /* The reply carries the id of the request: that is how the client matches them. */
    if (Modem_mgmt_set_mode_reply_loan(self, &ack) == WF_OK) {
        ack->id = req->id;
        ack->mode = Modem_get_mode(self);
        (void)Modem_mgmt_set_mode_reply_commit(self, ack);
    }   /* else: the client asks again */
}

/* Operation `reset_stats` of ModemMgmt (no reply). */
static inline void modem_reset_stats(Modem *self, const ResetCmd *cmd)
{
    Modem_state *s = Modem_state_of(self);

    (void)cmd;
    s->refused = 0u;
    s->resends = 0u;
    Modem_set_resets(self, (uint32_t)atomic_fetch_add(&s->resets, 1u) + 1u);
}

static inline void modem_tick(Modem *self, uint64_t now_us)
{
    Modem_state *s = Modem_state_of(self);

    if (!atomic_load(&s->transmitting) || atomic_load(&s->finished)) {
        return;
    }
    if (s->deadline_us == 0u) {
        s->deadline_us = now_us + MODEM_TIMEOUT_BASE_US + (uint64_t)s->total * MODEM_TIMEOUT_PER_FRAME_US;
    }
    if (s->total == 0u) {
        modem_finish(self, "done");
        return;
    }
    if (s->next_seq > s->expected_seq && ++s->stall_ticks > MODEM_STALL_TICKS) {
        s->next_seq = s->expected_seq;   /* frames were lost on the way (a disconnected return path): send again */
        s->stall_ticks = 0u;
        s->resends++;
    }
    for (uint32_t burst = 0; burst < MODEM_BURST && s->next_seq < s->total; burst++) {
        Frame *frame = NULL;
        wf_status st;

        if (s->next_seq - s->expected_seq >= MODEM_WINDOW) {
            break;                       /* window closed: wait for frames to come back */
        }
        st = Modem_to_radio_loan(self, &frame);
        if (st == WF_ERR_NOT_CONNECTED) {
            s->refused++;                /* the connection is disconnected: the same frame goes out later */
            break;
        }
        if (st != WF_OK) {
            break;                       /* WF_FULL: try again on the next tick */
        }
        modem_build(s, s->next_seq, frame);
        if (Modem_to_radio_commit(self, frame) != WF_OK) {
            break;
        }
        s->next_seq++;
    }
    if (now_us > s->deadline_us) {
        atomic_store(&s->timed_out, true);
        modem_finish(self, "timed out");
    }
}

/* One frame came back from the radio. */
static inline void modem_from_radio(Modem *self, const Frame *msg)
{
    Modem_state *s = Modem_state_of(self);
    Frame want;

    if (!atomic_load(&s->transmitting) || atomic_load(&s->finished)) {
        return;
    }
    if (msg->seq != s->expected_seq) {
        return;   /* a second copy after a go-back, or a gap: the stall timer sends the missing frames again */
    }
    modem_build(s, msg->seq, &want);
    if (msg->freq_khz != want.freq_khz || msg->payload_len != want.payload_len
        || memcmp(msg->payload, want.payload, want.payload_len) != 0) {
        atomic_fetch_add(&s->corrupted, 1u);
    } else {
        Modem_set_frames_ok(self, (uint32_t)atomic_fetch_add(&s->ok, 1u) + 1u);
    }
    s->expected_seq = msg->seq + 1u;
    s->stall_ticks = 0u;
    if (s->expected_seq >= s->total) {
        modem_finish(self, (atomic_load(&s->corrupted) == 0u) ? "done" : "done with errors");
    }
}

#endif /* MODEM_LOGIC_H */
