/* Tests of the RadioDevice user logic (showcase).
 * Built into test_RadioDevice next to the generated checks and run by `wf test` (ctest).
 * The harness drives one instance in the calling thread. */
#include <string.h>

#include "RadioDevice_harness.h"

static void tune(uint32_t id, uint32_t freq_khz)
{
    TuneReq req;

    memset(&req, 0, sizeof req);
    req.id = id;
    req.freq_khz = freq_khz;
    RadioDevice_harness_inject_ctl_call(&req);
}

static void frame(uint32_t seq)
{
    Frame f;

    memset(&f, 0, sizeof f);
    f.seq = seq;
    f.freq_khz = 433920u;
    f.payload_len = 3u;
    f.payload[0] = (uint8_t)seq;
    RadioDevice_harness_inject_tx(&f);
}

/* Request/reply: the reply carries the id of the request and the verdict. */
static void test_tune_inside_the_channel_is_acknowledged(void)
{
    RadioDevice *self = RadioDevice_harness_self();
    const TuneAck *ack;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    tune(7u, 433920u + 1000u);                      /* the upper edge: centre + bandwidth / 2 */
    WF_TEST_CHECK(RadioDevice_harness_ctl_call_reply_count() == 1u);
    ack = RadioDevice_harness_ctl_call_reply_at(0);
    WF_TEST_CHECK(ack != NULL && ack->id == 7u && ack->ok && ack->freq_khz == 434920u);
    WF_TEST_CHECK(ack != NULL && ack->power_dbm == RadioDevice_get_tx_power_dbm(self));
    WF_TEST_CHECK(RadioDevice_get_tuned_khz(self) == 434920u);
}

static void test_tune_outside_the_channel_is_refused(void)
{
    RadioDevice *self = RadioDevice_harness_self();
    const TuneAck *ack;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    tune(1u, 433920u + 1001u);
    tune(2u, 433920u - 1001u);
    WF_TEST_CHECK(RadioDevice_harness_ctl_call_reply_count() == 2u);
    ack = RadioDevice_harness_ctl_call_reply_at(1);
    WF_TEST_CHECK(ack != NULL && ack->id == 2u && !ack->ok);
    WF_TEST_CHECK(RadioDevice_get_tuned_khz(self) == 0u);
}

static void test_frames_are_looped_only_when_tuned(void)
{
    RadioDevice *self = RadioDevice_harness_self();
    RadioDevice_channel_t channel;
    const Frame *back;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    frame(0u);
    WF_TEST_CHECK(RadioDevice_harness_rx_count() == 0u);            /* not tuned yet */
    tune(1u, 433920u);
    frame(1u);
    frame(2u);
    WF_TEST_CHECK(RadioDevice_harness_rx_count() == 2u);
    WF_TEST_CHECK(RadioDevice_get_frames_looped(self) == 2u);
    back = RadioDevice_harness_rx_at(1);
    RadioDevice_get_channel(self, &channel);
    WF_TEST_CHECK(back != NULL && back->seq == 2u && back->payload_len == 3u && back->payload[0] == 2u);
    /* level = transmit power + channel gain (struct property), here 10 dBm + (-3.5 dB) cut to -3 */
    WF_TEST_CHECK(back != NULL && back->rssi_dbm == (int16_t)(RadioDevice_get_tx_power_dbm(self) + (int16_t)channel.gain_db));
}

/* A struct property is taken or refused as a whole. */
static void test_channel_is_configured_as_a_whole(void)
{
    RadioDevice *self = RadioDevice_harness_self();
    RadioDevice_channel_t channel;
    RadioDevice_channel_t now;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    RadioDevice_get_channel(self, &channel);
    WF_TEST_CHECK(channel.center_khz == 433920u && channel.bandwidth_khz == 2000u);
    WF_TEST_CHECK(strcmp(channel.label, "ISM-433") == 0);            /* the default of the component */

    channel.center_khz = 868000u;
    channel.bandwidth_khz = 500u;
    strcpy(channel.label, "ISM-868");
    WF_TEST_STATUS(RadioDevice_harness_configure_channel(&channel), WF_OK);
    RadioDevice_get_channel(self, &now);
    WF_TEST_CHECK(now.center_khz == 868000u && now.bandwidth_khz == 500u && strcmp(now.label, "ISM-868") == 0);
    tune(1u, 868200u);
    WF_TEST_CHECK(RadioDevice_get_tuned_khz(self) == 868200u);

    channel.bandwidth_khz = 0u;                                      /* on_configure refuses it */
    strcpy(channel.label, "broken");
    WF_TEST_STATUS(RadioDevice_harness_configure_channel(&channel), WF_INVALID);
    RadioDevice_get_channel(self, &now);
    WF_TEST_CHECK(now.bandwidth_khz == 500u && strcmp(now.label, "ISM-868") == 0);   /* nothing of it was taken */
}

/* The range of the model (-20 .. 30 dBm) is enforced by the generated configure. */
static void test_tx_power_range(void)
{
    RadioDevice *self = RadioDevice_harness_self();

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(RadioDevice_harness_configure_tx_power_dbm(30), WF_OK);
    WF_TEST_STATUS(RadioDevice_harness_configure_tx_power_dbm(-20), WF_OK);
    WF_TEST_STATUS(RadioDevice_harness_configure_tx_power_dbm(31), WF_INVALID);
    WF_TEST_STATUS(RadioDevice_harness_configure_tx_power_dbm(-21), WF_INVALID);
    WF_TEST_CHECK(RadioDevice_get_tx_power_dbm(self) == -20);
}

/* `tx_channels` is of the kind allocation: the application manager hands it out. */
static void test_tx_channels_capacity(void)
{
    wf_component *component = RadioDevice_harness_component();
    wf_app app = {.name = "capacity", .components = &component, .count = 1u};
    const char *id = component->identifier;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);
    WF_TEST_CHECK(wf_app_usage_state(&app, id) == WF_USAGE_IDLE);
    WF_TEST_STATUS(wf_app_allocate_capacity(&app, id, "tx_channels", 1u), WF_OK);
    WF_TEST_CHECK(wf_app_usage_state(&app, id) == WF_USAGE_ACTIVE);
    WF_TEST_STATUS(wf_app_allocate_capacity(&app, id, "tx_channels", 2u), WF_ERR_CAPACITY);   /* 2 in total */
    WF_TEST_STATUS(wf_app_allocate_capacity(&app, id, "tx_channels", 1u), WF_OK);
    WF_TEST_CHECK(wf_app_usage_state(&app, id) == WF_USAGE_BUSY);
    WF_TEST_STATUS(wf_app_allocate_capacity(&app, id, "tx_power_dbm", 1u), WF_INVALID);       /* not an allocation property */
    WF_TEST_STATUS(wf_app_deallocate_capacity(&app, id, "tx_channels", 2u), WF_OK);
    WF_TEST_CHECK(wf_app_usage_state(&app, id) == WF_USAGE_IDLE);
}

void RadioDevice_user_tests(void)
{
    RadioDevice_harness_run("tune_inside_the_channel_is_acknowledged", test_tune_inside_the_channel_is_acknowledged);
    RadioDevice_harness_run("tune_outside_the_channel_is_refused", test_tune_outside_the_channel_is_refused);
    RadioDevice_harness_run("frames_are_looped_only_when_tuned", test_frames_are_looped_only_when_tuned);
    RadioDevice_harness_run("channel_is_configured_as_a_whole", test_channel_is_configured_as_a_whole);
    RadioDevice_harness_run("tx_power_range", test_tx_power_range);
    RadioDevice_harness_run("tx_channels_capacity", test_tx_channels_capacity);
}
