/* Your tests for component Controller.
 *
 * Created once by WaveForge for model ScaShowcase. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Controller executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Controller_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Controller_harness_bring_up()                  initialize, configure defaults, start
 *   Controller_harness_inject_radio_call_reply(&msg)     deliver a TuneAck to port `radio_call_reply`
 *   Controller_harness_inject_modem_set_mode_reply(&msg)     deliver a ModeAck to port `modem_set_mode_reply`
 *   Controller_harness_fire_step(now_us)     one tick of timer `step`
 *   Controller_harness_radio_call_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `radio_call`
 *   Controller_harness_modem_set_mode_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `modem_set_mode`
 *   Controller_harness_modem_reset_stats_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `modem_reset_stats`
 *   Controller_harness_configure_tune_khz(value)  set property `tune_khz` through configure
 *   Controller_get_<property>(Controller_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Controller_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    TuneAck msg_TuneAck;
    ModeAck msg_ModeAck;

    WF_TEST_STATUS(Controller_harness_bring_up(), WF_OK);

    memset(&msg_TuneAck, 0, sizeof msg_TuneAck);
    Controller_harness_inject_radio_call_reply(&msg_TuneAck);

    memset(&msg_ModeAck, 0, sizeof msg_ModeAck);
    Controller_harness_inject_modem_set_mode_reply(&msg_ModeAck);

    Controller_harness_fire_step(2000u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Controller_harness_radio_call_count() == 1u);
     *     WF_TEST_CHECK(Controller_harness_radio_call_at(0) != NULL); */
    WF_TEST_CHECK(Controller_harness_component()->state == WF_STATE_RUNNING);
}

void Controller_user_tests(void)
{
    Controller_harness_run("example", test_example);
}
