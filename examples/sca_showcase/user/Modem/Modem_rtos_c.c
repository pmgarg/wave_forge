/* Modem, implementation rtos_c (showcase user logic): a task per context on the RTOS, static stacks.
 * The logic is the same on every target and lives in Modem_logic.h; this file only connects
 * the generated hooks to it. Moving the modem between Linux and the RTOS is a change of
 * deployment in the model, not a change of this code.
 */
#include "Modem.h"
#include "Modem_logic.h"

wf_status Modem_on_initialize(Modem *self)
{
    return modem_initialize(self);
}

wf_status Modem_on_start(Modem *self)
{
    (void)self;
    return WF_OK;
}

wf_status Modem_on_stop(Modem *self)
{
    return modem_stop(self);
}

wf_status Modem_on_release(Modem *self)
{
    (void)self;
    return WF_OK;
}

wf_status Modem_on_configure(Modem *self, uint32_t prop_index)
{
    return modem_configure(self, prop_index);
}

void Modem_on_from_radio(Modem *self, const Frame *msg)
{
    modem_from_radio(self, msg);
}

void Modem_on_mgmt_set_mode(Modem *self, const ModeReq *msg)
{
    modem_set_mode(self, msg);
}

void Modem_on_mgmt_reset_stats(Modem *self, const ResetCmd *msg)
{
    modem_reset_stats(self, msg);
}

void Modem_on_timer_tick(Modem *self, uint64_t now_us)
{
    modem_tick(self, now_us);
}
