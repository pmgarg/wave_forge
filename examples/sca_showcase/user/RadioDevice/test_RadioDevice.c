/* Your tests for component RadioDevice.
 *
 * Created once by WaveForge for model ScaShowcase. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_RadioDevice executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in RadioDevice_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   RadioDevice_harness_bring_up()                  initialize, configure defaults, start
 *   RadioDevice_harness_inject_tx(&msg)     deliver a Frame to port `tx`
 *   RadioDevice_harness_inject_ctl_call(&msg)     deliver a TuneReq to port `ctl_call`
 *   RadioDevice_harness_rx_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `rx`
 *   RadioDevice_harness_ctl_call_reply_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `ctl_call_reply`
 *   RadioDevice_harness_configure_channel(value)  set property `channel` through configure
 *   RadioDevice_harness_configure_tx_power_dbm(value)  set property `tx_power_dbm` through configure
 *   RadioDevice_get_<property>(RadioDevice_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "RadioDevice_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Frame msg_Frame;
    TuneReq msg_TuneReq;

    WF_TEST_STATUS(RadioDevice_harness_bring_up(), WF_OK);

    memset(&msg_Frame, 0, sizeof msg_Frame);
    RadioDevice_harness_inject_tx(&msg_Frame);

    memset(&msg_TuneReq, 0, sizeof msg_TuneReq);
    RadioDevice_harness_inject_ctl_call(&msg_TuneReq);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(RadioDevice_harness_rx_count() == 1u);
     *     WF_TEST_CHECK(RadioDevice_harness_rx_at(0) != NULL); */
    WF_TEST_CHECK(RadioDevice_harness_component()->state == WF_STATE_RUNNING);
}

void RadioDevice_user_tests(void)
{
    RadioDevice_harness_run("example", test_example);
}
