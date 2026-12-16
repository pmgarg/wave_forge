/* AppSource, implementation linux_c (reference waveform user logic).
 *
 * Sends `total_pdus` PDUs, each filled from its sequence number: up to APP_BURST per
 * timer tick, with at most APP_WINDOW on their way so that no queue can overflow.
 * Checks every PDU that comes back: content, order, loss, duplication. When all have
 * returned it publishes `pdus_ok` and asks the application manager to stop. If the
 * run is not complete within a bound derived from `total_pdus` it stops as well.
 *
 * The verdict goes through AppSource_report_result, never through the status of
 * on_stop: on_stop reports what went wrong (timeout, loss, duplication, corruption,
 * refused sends) and on_release reports a run stopped before every PDU came back
 * (stopped by a duration, Ctrl+C or a client). Either makes the process result
 * "failed". on_stop itself always succeeds, so the instance stops and can be released
 * like any other; it can also be stopped and started again in the middle of a run.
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

/* A reason for AppSource_report_result: "<instance>: <what> <ok> of <total> PDUs returned<tail>".
 * Built by hand into a fixed buffer: no formatting library, no heap. */
static void append(char *out, size_t cap, size_t *len, const char *text)
{
    while (*text != '\0' && *len + 1u < cap) {
        out[(*len)++] = *text++;
    }
    out[*len] = '\0';
}

static void append_u32(char *out, size_t cap, size_t *len, uint32_t value)
{
    char digits[11];
    size_t n = 0u;

    do {
        digits[n++] = (char)('0' + (value % 10u));
        value /= 10u;
    } while (value != 0u && n < sizeof digits);
    while (n > 0u && *len + 1u < cap) {
        out[(*len)++] = digits[--n];
    }
    out[*len] = '\0';
}

static void report_failure(AppSource *self, const char *what, const char *tail)
{
    AppSource_state *s = AppSource_state_of(self);
    char reason[WF_RESULT_REASON_MAX];
    size_t len = 0u;

    reason[0] = '\0';
    append(reason, sizeof reason, &len, AppSource_instance_id(self));
    append(reason, sizeof reason, &len, ": ");
    append(reason, sizeof reason, &len, what);
    append(reason, sizeof reason, &len, " ");
    append_u32(reason, sizeof reason, &len, (uint32_t)atomic_load(&s->ok));
    append(reason, sizeof reason, &len, " of ");
    append_u32(reason, sizeof reason, &len, AppSource_get_total_pdus(self));
    append(reason, sizeof reason, &len, " PDUs returned");
    append(reason, sizeof reason, &len, tail);
    AppSource_report_result(self, false, reason);
}

static void finish(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);

    if (!atomic_exchange(&s->finished, true)) {
        AppSource_request_stop(self);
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
    AppSource_set_pdus_ok(self, 0u);
    return WF_OK;
}

wf_status AppSource_on_start(AppSource *self)
{
    (void)self;
    return WF_OK;
}

/* What went wrong in the run, as the verdict (AppSource_report_result). The status of
 * on_stop only says whether stopping went wrong, and nothing does: it is always WF_OK. */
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
        report_failure(self, "timed out with", " (the run did not complete in time)");
    } else if (lost != 0u || duplicated != 0u || corrupted != 0u) {
        report_failure(self, "PDUs lost, duplicated or corrupted:", " intact");
    } else if (s->send_errors != 0u) {
        report_failure(self, "sends refused:", "");
    }
    return WF_OK;
}

/* The end of the run: one stopped before every PDU came back is incomplete, and fails. */
wf_status AppSource_on_release(AppSource *self)
{
    AppSource_state *s = AppSource_state_of(self);

    if (atomic_load(&s->ticked) && atomic_load(&s->ok) != AppSource_get_total_pdus(self)) {
        report_failure(self, "stopped after", " (incomplete run)");
    }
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
    if (total == 0u) {
        finish(self);            /* nothing to send */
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
        finish(self);   /* the last sequence number is accounted for */
    }
}
