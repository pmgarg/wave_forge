/* Logic of Mac shared by the linux_c and rtos_c implementations (reviewer-written). */
#ifndef MAC_LOGIC_H
#define MAC_LOGIC_H

#include <string.h>

#include "Mac.h"

static void mac_drain(Mac *self)
{
    Mac_state *st = Mac_state_of(self);

    while (st->count > 0u) {
        Frame *out = NULL;

        if (Mac_out_loan(self, &out) != WF_OK) {
            return;
        }
        *out = st->fifo[st->head];
        out->src = Mac_get_id(self);
        if (Mac_out_commit(self, out) != WF_OK) {
            return;
        }
        st->head = (st->head + 1u) % MAC_FIFO_CAP;
        st->count--;
        st->forwarded++;
        Mac_set_forwarded(self, st->forwarded);
    }
}

static void mac_on_in(Mac *self, const Frame *msg)
{
    Mac_state *st = Mac_state_of(self);

    if (!Mac_get_enabled(self)) {
        return;
    }
    if (st->count == MAC_FIFO_CAP) {
        st->overflow++;
        return;
    }
    st->fifo[(st->head + st->count) % MAC_FIFO_CAP] = *msg;
    st->count++;
    mac_drain(self);
}

static void mac_on_ctl(Mac *self, const Ctl *msg)
{
    Evt evt;

    Mac_set_last_cmd(self, msg->arg);
    evt.code = (uint16_t)(100u + Mac_get_id(self));
    evt.flag = (msg->cmd == 1u);
    evt.t = (double)msg->arg;
    (void)Mac_evt_send(self, &evt);
}

static void mac_on_beacon(Mac *self, uint64_t now_us)
{
    Mac_state *st = Mac_state_of(self);
    Evt *evt = NULL;

    st->beacons++;
    if (Mac_evt_loan(self, &evt) == WF_OK) {
        evt->code = Mac_get_id(self);
        evt->flag = false;
        evt->t = (double)now_us * 1.0e-6;
        (void)Mac_evt_commit(self, evt);
    }
}

#endif /* MAC_LOGIC_H */
