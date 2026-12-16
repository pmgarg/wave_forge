/* PduRouter, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in PduRouter_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "PduRouter.h"
#include "PduRouter_logic.h"

wf_status PduRouter_on_initialize(PduRouter *self)
{
    return router_initialize(self);
}

wf_status PduRouter_on_start(PduRouter *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduRouter_on_stop(PduRouter *self)
{
    return router_stop(self);
}

wf_status PduRouter_on_release(PduRouter *self)
{
    (void)self;
    return WF_OK;
}

wf_status PduRouter_on_configure(PduRouter *self, uint32_t prop_index)
{
    return router_configure(self, prop_index);
}

void PduRouter_on_input(PduRouter *self, const Pdu *msg)
{
    router_input(self, msg);
}
