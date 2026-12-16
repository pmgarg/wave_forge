/* Test fixture: Checker in C. The generated shim calls Checker_on_in for a command inside its
 * declared ranges and Checker_on_in_out_of_range, with the field name, for one outside. */
#include <string.h>

#include "Checker.h"
#include "Checker_codes.h"

wf_status Checker_on_initialize(Checker *self)
{
    memset(Checker_state_of(self), 0, sizeof(Checker_state));
    return WF_OK;
}

wf_status Checker_on_start(Checker *self)
{
    (void)self;
    return WF_OK;
}

wf_status Checker_on_stop(Checker *self)
{
    (void)self;
    return WF_OK;
}

wf_status Checker_on_release(Checker *self)
{
    (void)self;
    return WF_OK;
}

wf_status Checker_on_configure(Checker *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

static void answer(Checker *self, uint32_t seq, uint8_t field)
{
    const Checker_state *s = Checker_state_of(self);
    Tally *out = NULL;

    Checker_set_accepted(self, s->accepted);
    Checker_set_rejected(self, s->rejected);
    Checker_set_bad_level(self, s->bad[1]);
    Checker_set_bad_trim(self, s->bad[2]);
    Checker_set_bad_gain(self, s->bad[3]);
    Checker_set_bad_stamp(self, s->bad[4]);
    Checker_set_bad_taps(self, s->bad[5]);
    if (Checker_out_loan(self, &out) == WF_OK) {
        memset(out, 0, sizeof *out);
        out->seq = seq;
        out->accepted = s->accepted;
        out->rejected = s->rejected;
        out->field = field;
        (void)Checker_out_commit(self, out);
    }
}

void Checker_on_in(Checker *self, const Cmd *msg)
{
    Checker_state_of(self)->accepted++;
    answer(self, msg->seq, 0u);
}

void Checker_on_in_out_of_range(Checker *self, const Cmd *msg, const char *field)
{
    Checker_state *s = Checker_state_of(self);
    const uint8_t code = checker_field_code(field);

    s->rejected++;
    if (code < 6u) {
        s->bad[code]++;
    }
    answer(self, msg->seq, code);
}
