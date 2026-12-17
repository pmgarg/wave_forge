/* Tests of the example application XcvrLoopbackApp: the first steps of its sequence.
 *
 * Built into the test_XcvrLoopbackApp executable and run by `wf test` (ctest). The whole
 * sequence against the real Transceiver is checked by the system run of `wf test`.
 */
#include <string.h>

#include "XcvrLoopbackApp_harness.h"

static void test_tunes_then_creates_an_immediate_burst(void)
{
    XcvrTuneAck ack;

    WF_TEST_STATUS(XcvrLoopbackApp_harness_bring_up(), WF_OK);
    XcvrLoopbackApp_harness_fire_step(1000u);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_tuning_tune_count() == 1u);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_tuning_lock_gain_count() == 1u);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_tuning_tune_at(0)->carrier_hz == 2400000499ull);

    memset(&ack, 0, sizeof ack);
    ack.preset = 1u;
    ack.carrier_hz = 2400000000ull;
    ack.gain_mdb = 30500;
    ack.sample_rate_hz = 1000000u;
    ack.bandwidth_hz = 800000u;
    ack.effective_ns = 1u;
    XcvrLoopbackApp_harness_inject_tuning_tune_reply(&ack);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_burst_create_count() == 1u);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_burst_create_at(0)->when == 0u);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_burst_create_at(0)->length_samples == 512u);
}

static void test_an_unexpected_error_is_not_ignored(void)
{
    XcvrError err;

    WF_TEST_STATUS(XcvrLoopbackApp_harness_bring_up(), WF_OK);
    memset(&err, 0, sizeof err);
    err.code = 3u;   /* overflow: never expected in this example */
    XcvrLoopbackApp_harness_inject_errors(&err);
    WF_TEST_CHECK(XcvrLoopbackApp_state_of(XcvrLoopbackApp_harness_self())->unexpected == 1u);
}

/* XCVR-LAST: a packet length reply outside the packet phase fails the run and sends nothing. */
static void test_an_unsolicited_packet_length_reply_is_not_ignored(void)
{
    XcvrRxPacketAck ack;

    WF_TEST_STATUS(XcvrLoopbackApp_harness_bring_up(), WF_OK);
    memset(&ack, 0, sizeof ack);
    ack.status = 0;
    ack.length = 100u;
    XcvrLoopbackApp_harness_inject_rx_packets_set_length_reply(&ack);
    const XcvrLoopbackApp_state *s = XcvrLoopbackApp_state_of(XcvrLoopbackApp_harness_self());
    WF_TEST_CHECK(s->unexpected == 1u);
    WF_TEST_CHECK(strcmp(s->why, "unexpected packet length reply") == 0);
    WF_TEST_CHECK(!s->pkt_len_set && !s->packets_ok);
    WF_TEST_CHECK(XcvrLoopbackApp_harness_rx_packets_set_length_count() == 0u);
}

void XcvrLoopbackApp_user_tests(void)
{
    XcvrLoopbackApp_harness_run("tunes_then_creates_an_immediate_burst", test_tunes_then_creates_an_immediate_burst);
    XcvrLoopbackApp_harness_run("an_unexpected_error_is_not_ignored", test_an_unexpected_error_is_not_ignored);
    XcvrLoopbackApp_harness_run("an_unsolicited_packet_length_reply_is_not_ignored",
                                test_an_unsolicited_packet_length_reply_is_not_ignored);
}
