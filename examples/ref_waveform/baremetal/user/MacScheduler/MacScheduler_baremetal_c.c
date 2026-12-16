/* MacScheduler, implementation baremetal_c (reference waveform user logic).
 *
 * This implementation runs on the bare-metal executive: no operating system, its context
 * is a run-to-completion task of one superloop. The handlers below never wait.
 * The scheduling logic is the same on every target and lives in MacScheduler_logic.h;
 * this file only connects the generated hooks to it. Moving the MAC between Linux and
 * bare metal is a change of deployment in the model, not a change of this code.
 */
#include "MacScheduler.h"
#include "MacScheduler_logic.h"

wf_status MacScheduler_on_initialize(MacScheduler *self)
{
    return mac_initialize(self);
}

wf_status MacScheduler_on_start(MacScheduler *self)
{
    (void)self;
    return WF_OK;
}

wf_status MacScheduler_on_stop(MacScheduler *self)
{
    return mac_stop(self);
}

wf_status MacScheduler_on_release(MacScheduler *self)
{
    (void)self;
    return WF_OK;
}

wf_status MacScheduler_on_configure(MacScheduler *self, uint32_t prop_index)
{
    return mac_configure(self, prop_index);
}

void MacScheduler_on_from_app(MacScheduler *self, const Pdu *msg)
{
    mac_from_app(self, msg);
}

void MacScheduler_on_from_phy(MacScheduler *self, const Burst *msg)
{
    mac_from_phy(self, msg);
}

void MacScheduler_on_timer_slot(MacScheduler *self, uint64_t now_us)
{
    mac_slot(self, now_us);
}
