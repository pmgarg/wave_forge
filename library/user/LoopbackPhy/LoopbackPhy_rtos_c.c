/* LoopbackPhy, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in LoopbackPhy_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "LoopbackPhy.h"
#include "LoopbackPhy_logic.h"

wf_status LoopbackPhy_on_initialize(LoopbackPhy *self)
{
    return phy_initialize(self);
}

wf_status LoopbackPhy_on_start(LoopbackPhy *self)
{
    (void)self;
    return WF_OK;
}

wf_status LoopbackPhy_on_stop(LoopbackPhy *self)
{
    return phy_stop(self);
}

wf_status LoopbackPhy_on_release(LoopbackPhy *self)
{
    (void)self;
    return WF_OK;
}

wf_status LoopbackPhy_on_configure(LoopbackPhy *self, uint32_t prop_index)
{
    return phy_configure(self, prop_index);
}

void LoopbackPhy_on_tx(LoopbackPhy *self, const Burst *msg)
{
    phy_tx(self, msg);
}
