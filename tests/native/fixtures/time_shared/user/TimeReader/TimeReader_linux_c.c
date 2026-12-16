/* Test fixture (WINNF-TIME2): TimeReader, implementation linux_c; the logic is in TimeReader_logic.h. */
#include <string.h>

#include "TimeReader.h"
#include "TimeReader_logic.h"

wf_status TimeReader_on_initialize(TimeReader *self)
{
    memset(TimeReader_state_of(self), 0, sizeof(TimeReader_state));
    return WF_OK;
}

wf_status TimeReader_on_start(TimeReader *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeReader_on_stop(TimeReader *self)
{
    TimeReader_state *s = TimeReader_state_of(self);
    if (!s->finished) {
        TimeReader_report_result(self, false, "stopped before every round was checked");
    }
    return WF_OK;
}

wf_status TimeReader_on_release(TimeReader *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeReader_on_configure(TimeReader *self, uint32_t prop_index)
{
    if (prop_index == TIMEREADER_PROP_ROUNDS && TimeReader_get_rounds(self) == 0u) {
        return WF_INVALID;
    }
    return WF_OK;
}

void TimeReader_on_in(TimeReader *self, const Tick *msg)
{
    (void)msg;
    time_reader_on_tick(self);
}
