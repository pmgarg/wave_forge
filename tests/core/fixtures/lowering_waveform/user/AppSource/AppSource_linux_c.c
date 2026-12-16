/* AppSource, implementation linux_c (reference waveform user logic).
 *
 * Sends `total_pdus` PDUs, each filled from its sequence number: up to APP_BURST per
 * timer tick, with at most APP_WINDOW on their way so that no queue can overflow.
 * Checks every PDU that comes back: content, order, loss, duplication. When all have
 * returned it publishes `pdus_ok` and asks the application manager to stop. If the
 * run is not complete within a bound derived from `total_pdus` it stops as well, and
 * on_stop reports the failure, which makes the process result "failed".
 *
 * No heap, no blocking calls: state lives in AppSource_state inside the instance.
 */
#include <string.h>

#include "AppSource.h"
#include "AppSource_pdu.h"

/* Time allowed for the whole run: a fixed margin plus a budget per PDU. The tick is
 * 1 ms, so the nominal duration is total_pdus / APP_BURST milliseconds. */
#define APP_TIMEOUT_BASE_US 3000000u
#define APP_TIMEOUT_PER_PDU_US 5000u

/* The control requests of this fixture. A reply is matched to its request by req_id. */
#define APP_TUNE_REQ_ID 0x1001u
#define APP_TUNE_FREQ_HZ UINT64_C(2412000000)
#define APP_SLOT_REQ_ID 0x2002u
#define APP_FLUSH_REASON 3u

static void finish(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);

    if (!atomic_exchange(&s->finished, true)) {
        AppSource_request_stop(self);
    }
}

/* The run is complete when every PDU is back and both replies arrived. */
static void finish_if_complete(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);

    if (atomic_load(&s->pdus_done) && atomic_load(&s->tune_acks) != 0u && atomic_load(&s->slot_acks) != 0u) {
        finish(self);
    }
}

/* Context `gen`: send the three control requests once; a full queue is retried on the next tick.
 * The ports are the lowered uses ports of `radio` (RadioControl) and `mgmt` (MacMgmt). */
static void send_control(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);
    wf_status st;

    if (!s->tune_sent) {
        TuneReq *req = NULL;

        st = AppSource_radio_call_loan(self, &req);
        if (st == WF_OK) {
            req->req_id = APP_TUNE_REQ_ID;
            req->freq_hz = APP_TUNE_FREQ_HZ;
            st = AppSource_radio_call_commit(self, req);
            s->tune_sent = (st == WF_OK);
        }
        if (st != WF_OK && st != WF_FULL) {
            s->send_errors++;
        }
    }
    if (!s->slot_sent) {
        SlotReq *req = NULL;

        st = AppSource_mgmt_set_slot_loan(self, &req);
        if (st == WF_OK) {
            req->req_id = APP_SLOT_REQ_ID;
            st = AppSource_mgmt_set_slot_commit(self, req);
            s->slot_sent = (st == WF_OK);
        }
        if (st != WF_OK && st != WF_FULL) {
            s->send_errors++;
        }
    }
    if (!s->flush_sent) {
        FlushCmd *cmd = NULL;

        st = AppSource_mgmt_flush_loan(self, &cmd);
        if (st == WF_OK) {
            cmd->reason = APP_FLUSH_REASON;
            st = AppSource_mgmt_flush_commit(self, cmd);
            s->flush_sent = (st == WF_OK);
        }
        if (st != WF_OK && st != WF_FULL) {
            s->send_errors++;
        }
    }
}

wf_status AppSource_on_initialize(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);

    memset(s, 0, sizeof *s);
    atomic_init(&s->ticked, false);
    atomic_init(&s->finished, false);
    atomic_init(&s->timed_out, false);
    atomic_init(&s->returned, 0u);
    atomic_init(&s->ok, 0u);
    atomic_init(&s->lost, 0u);
    atomic_init(&s->duplicated, 0u);
    atomic_init(&s->corrupted, 0u);
    atomic_init(&s->pdus_done, false);
    atomic_init(&s->tune_acks, 0u);
    atomic_init(&s->slot_acks, 0u);
    atomic_init(&s->bad_replies, 0u);
    AppSource_set_pdus_ok(self, 0u);
    AppSource_set_tune_acks(self, 0u);
    AppSource_set_slot_acks(self, 0u);
    return WF_OK;
}

wf_status AppSource_on_start(AppSource *self)
{
    (void)self;
    return WF_OK;
}

/* The verdict of the run. An error here becomes the result of the process. */
wf_status AppSource_on_stop(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);
    const uint32_t total = AppSource_get_total_pdus(self);
    const unsigned ok = atomic_load(&s->ok);
    const unsigned lost = atomic_load(&s->lost);
    const unsigned duplicated = atomic_load(&s->duplicated);
    const unsigned corrupted = atomic_load(&s->corrupted);

    if (!atomic_load(&s->ticked)) {
        return WF_OK;   /* stopped before the first tick: nothing was sent, nothing to judge */
    }
    wf_log("%s: %u of %lu PDUs returned intact; %u lost, %u duplicated, %u corrupted; sent %lu, %lu full-queue retries",
           AppSource_instance_id(self), ok, (unsigned long)total, lost, duplicated, corrupted,
           (unsigned long)s->next_seq, (unsigned long)s->full_retries);
    if (atomic_load(&s->timed_out)) {
        return WF_TIMEOUT;
    }
    wf_log("%s: %u TuneAck, %u SlotAck, %u bad replies", AppSource_instance_id(self),
           (unsigned)atomic_load(&s->tune_acks), (unsigned)atomic_load(&s->slot_acks),
           (unsigned)atomic_load(&s->bad_replies));
    if (lost != 0u || duplicated != 0u || corrupted != 0u || s->send_errors != 0u) {
        return WF_IO;
    }
    if (atomic_load(&s->bad_replies) != 0u || atomic_load(&s->tune_acks) > 1u || atomic_load(&s->slot_acks) > 1u) {
        return WF_IO;
    }
    if (atomic_load(&s->tune_acks) != 1u || atomic_load(&s->slot_acks) != 1u) {
        return WF_TIMEOUT;   /* a reply never came */
    }
    if (ok != total) {
        return WF_TIMEOUT;   /* stopped from outside before every PDU came back */
    }
    return WF_OK;
}

wf_status AppSource_on_release(AppSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status AppSource_on_configure(AppSource *self, uint32_t prop_index)
{
    switch (prop_index) {
    case APPSOURCE_PROP_PAYLOAD_LEN:
        return (AppSource_get_payload_len(self) <= APP_MAX_PAYLOAD) ? WF_OK : WF_INVALID;
    case APPSOURCE_PROP_TOTAL_PDUS:
    default:
        return WF_OK;
    }
}

/* Context `gen`, every millisecond: send the next PDU and watch the deadline. */
void AppSource_on_timer_tick(AppSource *self, uint64_t now_us)
{
    AppSource_state *s = AppSource_state_of(self);
    const uint32_t total = AppSource_get_total_pdus(self);

    if (atomic_load(&s->finished)) {
        return;
    }
    if (!atomic_exchange(&s->ticked, true)) {
        s->deadline_us = now_us + APP_TIMEOUT_BASE_US + (uint64_t)total * APP_TIMEOUT_PER_PDU_US;
    }
    send_control(self);
    if (total == 0u) {
        atomic_store(&s->pdus_done, true);   /* nothing to send */
        finish_if_complete(self);
    }
    for (uint32_t burst = 0; burst < APP_BURST && s->next_seq < total; burst++) {
        const uint32_t returned = (uint32_t)atomic_load(&s->returned);
        const uint32_t in_flight = (returned < s->next_seq) ? s->next_seq - returned : 0u;
        Pdu *pdu = NULL;
        wf_status st;

        if (in_flight >= APP_WINDOW) {
            break;               /* window closed: wait for PDUs to come back */
        }
        st = AppSource_tx_loan(self, &pdu);
        if (st == WF_FULL) {
            s->full_retries++;   /* bounded queue is full: the same PDU goes out on a later tick */
            break;
        }
        if (st != WF_OK) {
            s->send_errors++;
            break;
        }
        app_pdu_fill(pdu, s->next_seq, AppSource_get_payload_len(self));
        if (AppSource_tx_commit(self, pdu) != WF_OK) {
            s->send_errors++;
            break;
        }
        s->next_seq++;
    }
    if (now_us > s->deadline_us) {
        atomic_store(&s->timed_out, true);
        finish(self);
    }
}

/* Context `rxc`: one PDU came back from the MAC. */
void AppSource_on_rx(AppSource *self, const Pdu *msg)
{
    AppSource_state *s = AppSource_state_of(self);
    const uint32_t total = AppSource_get_total_pdus(self);

    if (atomic_load(&s->finished)) {
        return;
    }
    if (msg->seq >= total || !app_pdu_intact(msg, AppSource_get_payload_len(self))) {
        /* The sequence number of a damaged PDU cannot be trusted. Delivery is in order,
         * so it stands in for the one that was expected. */
        atomic_fetch_add(&s->corrupted, 1u);
        s->expected_seq++;
    } else if (msg->seq < s->expected_seq) {
        atomic_fetch_add(&s->duplicated, 1u);
    } else {
        if (msg->seq > s->expected_seq) {
            atomic_fetch_add(&s->lost, msg->seq - s->expected_seq);
        }
        s->expected_seq = msg->seq + 1u;
        AppSource_set_pdus_ok(self, (uint32_t)atomic_fetch_add(&s->ok, 1u) + 1u);
    }
    atomic_store(&s->returned, s->expected_seq);
    if (s->expected_seq >= total) {
        atomic_store(&s->pdus_done, true);   /* the last sequence number is accounted for */
        finish_if_complete(self);
    }
}

/* Context `rxc`: the reply of RadioControl (lowered provides port `radio_call_reply`). */
void AppSource_on_radio_call_reply(AppSource *self, const TuneAck *msg)
{
    AppSource_state *s = AppSource_state_of(self);

    if (msg->req_id != APP_TUNE_REQ_ID || msg->status != 0u || msg->freq_hz != APP_TUNE_FREQ_HZ) {
        atomic_fetch_add(&s->bad_replies, 1u);
        return;
    }
    AppSource_set_tune_acks(self, (uint32_t)atomic_fetch_add(&s->tune_acks, 1u) + 1u);
    finish_if_complete(self);
}

/* Context `rxc`: the reply of MacMgmt.set_slot (lowered provides port `mgmt_set_slot_reply`). */
void AppSource_on_mgmt_set_slot_reply(AppSource *self, const SlotAck *msg)
{
    AppSource_state *s = AppSource_state_of(self);

    if (msg->req_id != APP_SLOT_REQ_ID || msg->slot_budget == 0u) {
        atomic_fetch_add(&s->bad_replies, 1u);
        return;
    }
    AppSource_set_slot_acks(self, (uint32_t)atomic_fetch_add(&s->slot_acks, 1u) + 1u);
    finish_if_complete(self);
}
