/* Test fixture (WINNF-TIME2): Stamper on Linux; the logic is in Stamper_logic.h. */
#include <string.h>

#include "Stamper.h"
#include "Stamper_logic.h"

wf_status Stamper_on_initialize(Stamper *self)
{
    memset(Stamper_state_of(self), 0, sizeof(Stamper_state));
    return WF_OK;
}

wf_status Stamper_on_start(Stamper *self)
{
    /* the instance value of `epoch` from the assembly: -5 ns UTC, uncertainty 0 */
    Stamper_epoch_t epoch;
    Stamper_get_epoch(self, &epoch);
    Stamper_report_result(self, epoch.ns == -5 && epoch.tb == WF_TB_UTC && epoch.uncertainty_ns == 0u,
                          "epoch has the instance value of the assembly");
    return WF_OK;
}

wf_status Stamper_on_stop(Stamper *self)
{
    (void)self;
    return WF_OK;
}

wf_status Stamper_on_release(Stamper *self)
{
    (void)self;
    return WF_OK;
}

/* A time property accepts only a valid timebase. */
wf_status Stamper_on_configure(Stamper *self, uint32_t prop_index)
{
    if (prop_index == STAMPER_PROP_EPOCH) {
        Stamper_epoch_t next;
        wf_time probe;
        Stamper_get_epoch(self, &next);
        if (wf_time_convert(&next, next.tb, &probe) == WF_INVALID) {
            return WF_INVALID;
        }
    }
    return WF_OK;
}

void Stamper_on_timer_beat(Stamper *self, uint64_t now_us)
{
    (void)now_us;
    stamper_beat(self);
}
