/* Your tests for component Dst.
 *
 * Created once by WaveForge for model DirectDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Dst executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Dst_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Dst_harness_bring_up()                  initialize, configure defaults, start
 *   Dst_harness_inject_inp(&msg)     deliver a Msg to port `inp`
 *   Dst_harness_fire_own(now_us)     one tick of timer `own`
 *   Dst_harness_back_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `back`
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

    Dst_harness_fire_own(200u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Dst_harness_back_count() == 1u);
     *     WF_TEST_CHECK(Dst_harness_back_at(0) != NULL); */
    WF_TEST_CHECK(Dst_harness_component()->state == WF_STATE_RUNNING);
}

void Dst_user_tests(void)
{
    Dst_harness_run("example", test_example);
}
