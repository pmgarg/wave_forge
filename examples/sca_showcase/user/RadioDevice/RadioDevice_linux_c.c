/* RadioDevice, implementation linux_c (showcase user logic).
 *
 * A software model of a radio front end. It answers the request/reply interface
 * RadioControl: a tune request is accepted when the frequency lies inside the channel
 * (struct property `channel`: centre and bandwidth). Once tuned it loops every frame
 * back and stamps a level made of `tx_power_dbm` and the channel gain.
 *
 * What it shows: a component of kind device with an allocation property (`tx_channels`,
 * the total that wf_app_allocate_capacity hands out; this code does nothing for it), a
 * struct property with a string field, a scalar property with a range and units, and
 * the server side of a request/reply interface.
 *
 * No heap, no blocking calls.
 */
#include <string.h>

#include "RadioDevice.h"

wf_status RadioDevice_on_initialize(RadioDevice *self)
{
    memset(RadioDevice_state_of(self), 0, sizeof(RadioDevice_state));
    RadioDevice_set_tuned_khz(self, 0u);
    RadioDevice_set_frames_looped(self, 0u);
    return WF_OK;
}

wf_status RadioDevice_on_start(RadioDevice *self)
{
    (void)self;
    return WF_OK;
}

wf_status RadioDevice_on_stop(RadioDevice *self)
{
    const RadioDevice_state *s = RadioDevice_state_of(self);

    if (s->looped != 0u || s->untuned != 0u || s->not_returned != 0u) {
        wf_log("%s: %lu frames looped at %lu kHz; %lu before tuning, %lu not returned",
               RadioDevice_instance_id(self), (unsigned long)s->looped, (unsigned long)s->tuned_khz,
               (unsigned long)s->untuned, (unsigned long)s->not_returned);
    }
    return WF_OK;
}

wf_status RadioDevice_on_release(RadioDevice *self)
{
    (void)self;
    return WF_OK;
}

/* The generated code has already checked the range of tx_power_dbm and the size and the
 * text terminator of `channel`. What only this component knows is checked here. */
wf_status RadioDevice_on_configure(RadioDevice *self, uint32_t prop_index)
{
    if (prop_index == RADIODEVICE_PROP_CHANNEL) {
        RadioDevice_channel_t channel;

        RadioDevice_get_channel(self, &channel);
        if (channel.bandwidth_khz == 0u || channel.center_khz < channel.bandwidth_khz / 2u) {
            return WF_INVALID;   /* the previous channel stays in force */
        }
    }
    return WF_OK;
}

/* A frame from the modem: send it back with the level it would be received at. */
void RadioDevice_on_tx(RadioDevice *self, const Frame *msg)
{
    RadioDevice_state *s = RadioDevice_state_of(self);
    RadioDevice_channel_t channel;
    Frame *back = NULL;

    if (s->tuned_khz == 0u) {
        s->untuned++;
        return;
    }
    if (RadioDevice_rx_loan(self, &back) != WF_OK) {
        s->not_returned++;       /* full or disconnected: the modem sends the frame again */
        return;
    }
    RadioDevice_get_channel(self, &channel);
    memcpy(back, msg, sizeof *back);
    back->rssi_dbm = (int16_t)(RadioDevice_get_tx_power_dbm(self) + (int16_t)channel.gain_db);
    if (RadioDevice_rx_commit(self, back) != WF_OK) {
        s->not_returned++;
        return;
    }
    s->looped++;
    RadioDevice_set_frames_looped(self, s->looped);
}

/* The request of RadioControl. The reply goes out on the reply port with the same id. */
void RadioDevice_on_ctl_call(RadioDevice *self, const TuneReq *msg)
{
    RadioDevice_state *s = RadioDevice_state_of(self);
    RadioDevice_channel_t channel;
    TuneAck *ack = NULL;
    uint32_t low;
    bool ok;

    RadioDevice_get_channel(self, &channel);
    low = channel.center_khz - channel.bandwidth_khz / 2u;
    ok = msg->freq_khz >= low && msg->freq_khz - low <= channel.bandwidth_khz;
    if (ok) {
        s->tuned_khz = msg->freq_khz;
        RadioDevice_set_tuned_khz(self, s->tuned_khz);
    } else {
        s->refused_tunes++;
    }
    if (RadioDevice_ctl_call_reply_loan(self, &ack) == WF_OK) {
        ack->id = msg->id;
        ack->freq_khz = msg->freq_khz;
        ack->power_dbm = RadioDevice_get_tx_power_dbm(self);
        ack->ok = ok;
        (void)RadioDevice_ctl_call_reply_commit(self, ack);
    }   /* else: the client asks again */
}
