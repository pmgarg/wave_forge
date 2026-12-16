/* StatsSink, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in StatsSink_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "StatsSink.h"
#include "StatsSink_logic.h"

wf_status StatsSink_on_initialize(StatsSink *self)
{
    return sink_initialize(self);
}

wf_status StatsSink_on_start(StatsSink *self)
{
    (void)self;
    return WF_OK;
}

wf_status StatsSink_on_stop(StatsSink *self)
{
    return sink_stop(self);
}

wf_status StatsSink_on_release(StatsSink *self)
{
    (void)self;
    return WF_OK;
}

wf_status StatsSink_on_configure(StatsSink *self, uint32_t prop_index)
{
    return sink_configure(self, prop_index);
}

void StatsSink_on_input(StatsSink *self, const Pdu *msg)
{
    sink_input(self, msg);
}

void StatsSink_on_timer_report(StatsSink *self, uint64_t now_us)
{
    sink_report(self, now_us);
}
