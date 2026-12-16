/* Test fixture (WINNF-TIME2): Checker, implementation linux_c; the logic is in Checker_logic.h. */
#include <string.h>

#include "Checker.h"
#include "Checker_logic.h"

wf_status Checker_on_initialize(Checker *self)
{
    memset(Checker_state_of(self), 0, sizeof(Checker_state));
    return WF_OK;
}

wf_status Checker_on_start(Checker *self)
{
    Checker_last_t last;
    Checker_get_last(self, &last);   /* no default in the model: unknown until the first Stamp */
    if (last.uncertainty_ns != WF_TIME_UNCERTAINTY_UNKNOWN || last.tb != WF_TB_TERMINAL) {
        Checker_report_result(self, false, "a time property without default must start unknown");
    }
    return WF_OK;
}

wf_status Checker_on_stop(Checker *self)
{
    if (!Checker_state_of(self)->finished) {
        Checker_report_result(self, false, "stopped before every round was checked");
    }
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

void Checker_on_in(Checker *self, const Stamp *msg)
{
    checker_on_stamp(self, msg);
}
