/* PduFilter, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in PduFilter_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "PduFilter.h"
#include "PduFilter_logic.h"

wf_status PduFilter_on_initialize(PduFilter *self)
{
    return filter_initialize(self);
}

wf_status PduFilter_on_start(PduFilter *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduFilter_on_stop(PduFilter *self)
{
    return filter_stop(self);
}

wf_status PduFilter_on_release(PduFilter *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduFilter_on_configure(PduFilter *self, uint32_t prop_index)
{
    return filter_configure(self, prop_index);
}

void PduFilter_on_input(PduFilter *self, const Pdu *msg)
{
    filter_input(self, msg);
}
