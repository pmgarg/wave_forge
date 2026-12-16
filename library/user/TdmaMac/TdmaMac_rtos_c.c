/* TdmaMac, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in TdmaMac_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 */
#include "TdmaMac.h"
#include "TdmaMac_logic.h"

wf_status TdmaMac_on_initialize(TdmaMac *self)
{
    return mac_initialize(self);
}

wf_status TdmaMac_on_start(TdmaMac *self)
{
    (void)self;
    return WF_OK;
}

wf_status TdmaMac_on_stop(TdmaMac *self)
{
    return mac_stop(self);
}

wf_status TdmaMac_on_release(TdmaMac *self)
{
    (void)self;
    return WF_OK;
}

wf_status TdmaMac_on_configure(TdmaMac *self, uint32_t prop_index)
{
    return mac_configure(self, prop_index);
}

void TdmaMac_on_from_app(TdmaMac *self, const Pdu *msg)
{
    mac_from_app(self, msg);
}

void TdmaMac_on_from_phy(TdmaMac *self, const Burst *msg)
{
    mac_from_phy(self, msg);
}

void TdmaMac_on_timer_slot(TdmaMac *self, uint64_t now_us)
{
    mac_slot(self, now_us);
}
