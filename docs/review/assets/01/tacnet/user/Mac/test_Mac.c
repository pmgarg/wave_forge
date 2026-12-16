/* Your tests for component Mac.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Mac executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Mac_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Mac_harness_bring_up()                  initialize, configure defaults, start
 *   Mac_harness_inject_in(&msg)     deliver a Frame to port `in`
 *   Mac_harness_inject_ctl(&msg)     deliver a Ctl to port `ctl`
 *   Mac_harness_fire_beacon(now_us)     one tick of timer `beacon`
 *   Mac_harness_fire_drain(now_us)     one tick of timer `drain`
 *   Mac_harness_out_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `out`
 *   Mac_harness_evt_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `evt`
 *   Mac_harness_configure_id(value)  set property `id` through configure
 *   Mac_harness_configure_enabled(value)  set property `enabled` through configure
 *   Mac_get_<property>(Mac_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Mac_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Frame msg_Frame;
    Ctl msg_Ctl;

    WF_TEST_STATUS(Mac_harness_bring_up(), WF_OK);

    memset(&msg_Frame, 0, sizeof msg_Frame);
    Mac_harness_inject_in(&msg_Frame);

    memset(&msg_Ctl, 0, sizeof msg_Ctl);
    Mac_harness_inject_ctl(&msg_Ctl);

    Mac_harness_fire_beacon(2000u);

    Mac_harness_fire_drain(1000u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Mac_harness_out_count() == 1u);
     *     WF_TEST_CHECK(Mac_harness_out_at(0) != NULL); */
    WF_TEST_CHECK(Mac_harness_component()->state == WF_STATE_RUNNING);
}

void Mac_user_tests(void)
{
    Mac_harness_run("example", test_example);
}
