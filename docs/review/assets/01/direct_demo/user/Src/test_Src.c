/* Your tests for component Src.
 *
 * Created once by WaveForge for model DirectDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Src executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Src_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Src_harness_bring_up()                  initialize, configure defaults, start
 *   Src_harness_inject_resp(&msg)     deliver a Msg to port `resp`
 *   Src_harness_fire_tick(now_us)     one tick of timer `tick`
 *   Src_harness_out_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `out`
 *   Src_harness_configure_count(value)  set property `count` through configure
 *   Src_get_<property>(Src_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Src_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Msg msg_Msg;

    WF_TEST_STATUS(Src_harness_bring_up(), WF_OK);

    memset(&msg_Msg, 0, sizeof msg_Msg);
    Src_harness_inject_resp(&msg_Msg);

    Src_harness_fire_tick(1000u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Src_harness_out_count() == 1u);
     *     WF_TEST_CHECK(Src_harness_out_at(0) != NULL); */
    WF_TEST_CHECK(Src_harness_component()->state == WF_STATE_RUNNING);
}

void Src_user_tests(void)
{
    Src_harness_run("example", test_example);
}
