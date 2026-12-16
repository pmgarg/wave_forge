/* TrafficGenerator, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in TrafficGenerator_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "TrafficGenerator.h"
#include "TrafficGenerator_logic.h"

wf_status TrafficGenerator_on_initialize(TrafficGenerator *self)
{
    return tg_initialize(self);
}

wf_status TrafficGenerator_on_start(TrafficGenerator *self)
{
    (void)self;
    return WF_OK;
}

wf_status TrafficGenerator_on_stop(TrafficGenerator *self)
{
    return tg_stop(self);
}

wf_status TrafficGenerator_on_release(TrafficGenerator *self)
{
    (void)self;
    return WF_OK;
}

wf_status TrafficGenerator_on_configure(TrafficGenerator *self, uint32_t prop_index)
{
    return tg_configure(self, prop_index);
}

void TrafficGenerator_on_timer_tick(TrafficGenerator *self, uint64_t now_us)
{
    tg_tick(self, now_us);
}
