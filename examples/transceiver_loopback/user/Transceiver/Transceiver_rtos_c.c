/* Transceiver, implementation rtos_c (library reference logic).
 *
 * This implementation runs on the RTOS (a task per context, static stacks).
 * The logic is the same on every software target and lives in Transceiver_logic.h; this file
 * only connects the generated hooks to it. Copied into your project by WaveForge Studio
 * because no file of this name existed; it is yours from now on.
 *
 * Host loopback model: no RF hardware is driven. A driver for a real front end (for example
 * an AD9361 through Linux IIO) would replace the hold-and-loop-back part of the logic.
 */
#include "Transceiver.h"
#include "Transceiver_logic.h"

wf_status Transceiver_on_initialize(Transceiver *self)
{
    return xcvr_initialize(self);
}

wf_status Transceiver_on_start(Transceiver *self)
{
    return xcvr_start(self);
}

wf_status Transceiver_on_stop(Transceiver *self)
{
    return xcvr_stop(self);
}

wf_status Transceiver_on_release(Transceiver *self)
{
    (void)self;
    return WF_OK;
}

wf_status Transceiver_on_configure(Transceiver *self, uint32_t prop_index)
{
    return xcvr_configure(self, prop_index);
}

/* Backstop tick; the one-shot `due` timer below does the timely work. */
void Transceiver_on_timer_gate(Transceiver *self, uint64_t now_us)
{
    (void)now_us;   /* the logic reads transceiver time itself (ns, terminal timebase) */
    xcvr_service(self, xcvr_now(self));
    xcvr_rearm(self);
}

/* One-shot, armed by xcvr_rearm for the next burst start or end, block release or tuning. */
void Transceiver_on_timer_due(Transceiver *self, uint64_t now_us)
{
    (void)now_us;
    xcvr_on_due(self);
    xcvr_rearm(self);
}

void Transceiver_on_tx0(Transceiver *self, const XcvrSampleBlock *msg)
{
    xcvr_on_tx(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_burst_create(Transceiver *self, const XcvrBurstReq *msg)
{
    xcvr_on_create(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_burst_stop(Transceiver *self, const XcvrBurstStop *msg)
{
    xcvr_on_stop_burst(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_tuning_tune(Transceiver *self, const XcvrTuneReq *msg)
{
    xcvr_on_tune(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_tuning_lock_gain(Transceiver *self, const XcvrGainLock *msg)
{
    xcvr_on_lock_gain(self, msg);
}

void Transceiver_on_mgmt_reset(Transceiver *self, const XcvrReset *msg)
{
    xcvr_on_reset(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_mgmt_silence(Transceiver *self, const XcvrSilence *msg)
{
    xcvr_on_silence(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_mgmt_strobe(Transceiver *self, const XcvrStrobe *msg)
{
    xcvr_on_strobe(self, msg);
    xcvr_rearm(self);
}

void Transceiver_on_time_call(Transceiver *self, const XcvrTimeQuery *msg)
{
    xcvr_on_time(self, msg);
}

void Transceiver_on_rx_packets_set_length(Transceiver *self, const XcvrRxPacketLength *msg)
{
    xcvr_on_set_packet_length(self, msg);
}

/* Messages outside the field ranges declared in the model: the generated code calls these
 * instead of the handlers above (see "messages outside their declared field ranges" in
 * Transceiver_logic.h). */
void Transceiver_on_tx0_out_of_range(Transceiver *self, const XcvrSampleBlock *msg, const char *field)
{
    xcvr_on_tx_out_of_range(self, msg, field);
}

void Transceiver_on_burst_create_out_of_range(Transceiver *self, const XcvrBurstReq *msg, const char *field)
{
    xcvr_on_create_out_of_range(self, msg, field);
}

void Transceiver_on_tuning_tune_out_of_range(Transceiver *self, const XcvrTuneReq *msg, const char *field)
{
    xcvr_on_tune_out_of_range(self, msg, field);
}

void Transceiver_on_tuning_lock_gain_out_of_range(Transceiver *self, const XcvrGainLock *msg, const char *field)
{
    xcvr_on_lock_gain_out_of_range(self, msg, field);
}

void Transceiver_on_mgmt_strobe_out_of_range(Transceiver *self, const XcvrStrobe *msg, const char *field)
{
    xcvr_on_strobe_out_of_range(self, msg, field);
}

void Transceiver_on_time_call_out_of_range(Transceiver *self, const XcvrTimeQuery *msg, const char *field)
{
    xcvr_on_time_out_of_range(self, msg, field);
}

void Transceiver_on_rx_packets_set_length_out_of_range(Transceiver *self, const XcvrRxPacketLength *msg,
                                                        const char *field)
{
    xcvr_on_set_packet_length_out_of_range(self, msg, field);
}
