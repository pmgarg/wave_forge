/* Controller, implementation linux_c (showcase user logic).
 *
 * Brings the radio up in three steps, one per timer tick at most:
 *   1. request/reply interface RadioControl: tune the radio to `tune_khz`, wait for the reply;
 *   2. operations interface ModemMgmt, operation `reset_stats`: no reply;
 *   3. operation `set_mode` with mode 1: wait for the reply. The modem then transmits.
 *
 * What it shows: the client side of a request/reply and of an operations interface. In the
 * generated code these are ordinary ports: `radio_call` sends the request and
 * `on_radio_call_reply` receives the reply; a reply is matched with its request by the id
 * that both messages carry. A request without a reply in time is sent again.
 *
 * No heap, no blocking calls.
 */
#include <string.h>

#include "Controller.h"

#define CTL_REPLY_TICKS 250u    /* 0.5 s at the 2 ms step: then the request is sent again */

wf_status Controller_on_initialize(Controller *self)
{
    Controller_state *s = Controller_state_of(self);

    memset(s, 0, sizeof *s);
    atomic_init(&s->refused, false);
    Controller_set_tunes_acked(self, 0u);
    Controller_set_modes_acked(self, 0u);
    return WF_OK;
}

wf_status Controller_on_start(Controller *self)
{
    (void)self;
    return WF_OK;
}

wf_status Controller_on_stop(Controller *self)
{
    /* Nothing can go wrong in stopping. A refused frequency, the one thing that makes the run
     * a failure here, is reported as the verdict where it happens (on_radio_call_reply). */
    (void)self;
    return WF_OK;
}

wf_status Controller_on_release(Controller *self)
{
    (void)self;
    return WF_OK;
}

wf_status Controller_on_configure(Controller *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

/* TestableInterface::runTest of the test the model declares: `tune_in_band` (id 2) checks the
 * input `tune_khz`, configured by runTest's testValues before the call. WF_OK: passed,
 * WF_STATE: failed (TEST_FAILED). */
wf_status Controller_test(Controller *self, uint32_t test_id)
{
    switch (test_id) {
    case CONTROLLER_TEST_TUNE_IN_BAND: {
        const uint32_t khz = Controller_get_tune_khz(self);
        return (khz >= 433050u && khz <= 434790u) ? WF_OK : WF_STATE;
    }
    default:
        return WF_INVALID;
    }
}

void Controller_on_timer_step(Controller *self, uint64_t now_us)
{
    Controller_state *s = Controller_state_of(self);

    (void)now_us;
    switch (s->phase) {
    case CTL_TUNE: {
        TuneReq *req = NULL;

        if (Controller_radio_call_loan(self, &req) == WF_OK) {
            req->id = ++s->request_id;
            req->freq_khz = Controller_get_tune_khz(self);
            if (Controller_radio_call_commit(self, req) == WF_OK) {
                s->waited = 0u;
                s->phase = CTL_WAIT_TUNE;
            }
        }   /* else full or disconnected: the next tick tries again */
        break;
    }
    case CTL_RESET: {
        ResetCmd cmd = {.reason = 1u};

        if (Controller_modem_reset_stats_send(self, &cmd) == WF_OK) {
            s->phase = CTL_MODE;
        }
        break;
    }
    case CTL_MODE: {
        ModeReq *req = NULL;

        if (Controller_modem_set_mode_loan(self, &req) == WF_OK) {
            req->id = ++s->request_id;
            req->mode = 1u;
            if (Controller_modem_set_mode_commit(self, req) == WF_OK) {
                s->waited = 0u;
                s->phase = CTL_WAIT_MODE;
            }
        }
        break;
    }
    case CTL_WAIT_TUNE:
    case CTL_WAIT_MODE:
        if (++s->waited > CTL_REPLY_TICKS) {
            s->repeats++;
            s->phase = (s->phase == CTL_WAIT_TUNE) ? CTL_TUNE : CTL_MODE;   /* ask again with a new id */
        }
        break;
    case CTL_DONE:
    default:
        break;
    }
}

/* The reply of RadioControl. */
void Controller_on_radio_call_reply(Controller *self, const TuneAck *msg)
{
    Controller_state *s = Controller_state_of(self);

    if (s->phase != CTL_WAIT_TUNE || msg->id != s->request_id) {
        return;   /* the reply to a request that was already given up */
    }
    if (!msg->ok) {
        atomic_store(&s->refused, true);
        wf_log("%s: the radio refused %lu kHz", Controller_instance_id(self), (unsigned long)msg->freq_khz);
        Controller_report_result(self, false, "Controller: the radio refused a frequency");
        s->phase = CTL_DONE;
        Controller_request_stop(self);
        return;
    }
    Controller_set_tunes_acked(self, ++s->tunes_acked);
    s->phase = CTL_RESET;
}

/* The reply of operation `set_mode` of ModemMgmt. */
void Controller_on_modem_set_mode_reply(Controller *self, const ModeAck *msg)
{
    Controller_state *s = Controller_state_of(self);

    if (s->phase != CTL_WAIT_MODE || msg->id != s->request_id) {
        return;
    }
    if (msg->mode == 1u) {
        Controller_set_modes_acked(self, ++s->modes_acked);
        s->phase = CTL_DONE;
    } else {
        s->phase = CTL_MODE;   /* not switched yet: ask again */
    }
}
