/* Your tests for component Dst.
 *
 * Created once by WaveForge for model PolicyDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Dst executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Dst_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Dst_harness_bring_up()                  initialize, configure defaults, start
 *   Dst_harness_inject_inp(&msg)     deliver a Msg to port `inp`
 *   Dst_harness_configure_busy_us(value)  set property `busy_us` through configure
 *   Dst_get_<property>(Dst_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Dst_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Msg msg_Msg;

    WF_TEST_STATUS(Dst_harness_bring_up(), WF_OK);

    memset(&msg_Msg, 0, sizeof msg_Msg);
    Dst_harness_inject_inp(&msg_Msg);

    /* TODO: replace with what your logic should have done. */
    WF_TEST_CHECK(Dst_harness_component()->state == WF_STATE_RUNNING);
}

void Dst_user_tests(void)
{
    Dst_harness_run("example", test_example);
}
