/* Test fixture (WINNF-TIME2): Stamper sends the terminal time, a `time` message field. */
#ifndef STAMPER_LOGIC_H
#define STAMPER_LOGIC_H

#include "Stamper.h"

static inline void stamper_beat(Stamper *self)
{
    Stamper_state *s = Stamper_state_of(self);
    Stamp *msg = NULL;
    if (Stamper_out_loan(self, &msg) != WF_OK) {
        return;
    }
    msg->seq = s->seq;
    msg->mark = 0xA5u;
    (void)wf_time_now(WF_TB_TERMINAL, &msg->at);
    if (Stamper_out_commit(self, msg) == WF_OK) {
        s->seq++;
        Stamper_set_sent(self, s->seq);
    }
}

#endif /* STAMPER_LOGIC_H */
