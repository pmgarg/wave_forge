/* Test fixture (WINNF-TIME2): TimeSource on Linux; the logic is in TimeSource_logic.h. */
#include <string.h>

#include "TimeSource.h"
#include "TimeSource_logic.h"

wf_status TimeSource_on_initialize(TimeSource *self)
{
    memset(TimeSource_state_of(self), 0, sizeof(TimeSource_state));
    return WF_OK;
}

wf_status TimeSource_on_start(TimeSource *self)
{
    return time_source_provide(self);
}

wf_status TimeSource_on_stop(TimeSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeSource_on_release(TimeSource *self)
{
    (void)self;
    return WF_OK;
}

wf_status TimeSource_on_configure(TimeSource *self, uint32_t prop_index)
{
    (void)self;
    (void)prop_index;
    return WF_OK;
}

void TimeSource_on_timer_beat(TimeSource *self, uint64_t now_us)
{
    (void)now_us;
    time_source_beat(self);
}
