/* Your tests for component Modem.
 *
 * Created once by WaveForge for model ScaShowcase. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Modem executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Modem_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Modem_harness_bring_up()                  initialize, configure defaults, start
 *   Modem_harness_inject_from_radio(&msg)     deliver a Frame to port `from_radio`
 *   Modem_harness_inject_mgmt_set_mode(&msg)     deliver a ModeReq to port `mgmt_set_mode`
 *   Modem_harness_inject_mgmt_reset_stats(&msg)     deliver a ResetCmd to port `mgmt_reset_stats`
 *   Modem_harness_fire_tick(now_us)     one tick of timer `tick`
 *   Modem_harness_to_radio_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `to_radio`
 *   Modem_harness_mgmt_set_mode_reply_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `mgmt_set_mode_reply`
 *   Modem_harness_configure_waveform_name(value)  set property `waveform_name` through configure
 *   Modem_harness_configure_framing(value)  set property `framing` through configure
 *   Modem_harness_configure_hop_set(value)  set property `hop_set` through configure
 *   Modem_harness_configure_total_frames(value)  set property `total_frames` through configure
 *   Modem_get_<property>(Modem_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Modem_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Frame msg_Frame;
    ModeReq msg_ModeReq;
    ResetCmd msg_ResetCmd;

    WF_TEST_STATUS(Modem_harness_bring_up(), WF_OK);

    memset(&msg_Frame, 0, sizeof msg_Frame);
    Modem_harness_inject_from_radio(&msg_Frame);

    memset(&msg_ModeReq, 0, sizeof msg_ModeReq);
    Modem_harness_inject_mgmt_set_mode(&msg_ModeReq);

    memset(&msg_ResetCmd, 0, sizeof msg_ResetCmd);
    Modem_harness_inject_mgmt_reset_stats(&msg_ResetCmd);

    Modem_harness_fire_tick(500u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Modem_harness_to_radio_count() == 1u);
     *     WF_TEST_CHECK(Modem_harness_to_radio_at(0) != NULL); */
    WF_TEST_CHECK(Modem_harness_component()->state == WF_STATE_RUNNING);
}

void Modem_user_tests(void)
{
    Modem_harness_run("example", test_example);
}
