/* Your tests for component Sink.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Sink executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Sink_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Sink_harness_bring_up()                  initialize, configure defaults, start
 *   Sink_harness_inject_rx(&msg)     deliver a Frame to port `rx`
 *   Sink_harness_inject_big_in(&msg)     deliver a Big to port `big_in`
 *   Sink_harness_inject_scalars_in(&msg)     deliver a AllScalars to port `scalars_in`
 *   Sink_harness_inject_tiny_in(&msg)     deliver a Tiny to port `tiny_in`
 *   Sink_harness_ctl_a_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `ctl_a`
 *   Sink_harness_ctl_b_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `ctl_b`
 *   Sink_harness_configure_expect(value)  set property `expect` through configure
 *   Sink_harness_configure_expect_big(value)  set property `expect_big` through configure
 *   Sink_get_<property>(Sink_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Sink_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Frame msg_Frame;
    Big msg_Big;
    AllScalars msg_AllScalars;
    Tiny msg_Tiny;

    WF_TEST_STATUS(Sink_harness_bring_up(), WF_OK);

    memset(&msg_Frame, 0, sizeof msg_Frame);
    Sink_harness_inject_rx(&msg_Frame);

    memset(&msg_Big, 0, sizeof msg_Big);
    Sink_harness_inject_big_in(&msg_Big);

    memset(&msg_AllScalars, 0, sizeof msg_AllScalars);
    Sink_harness_inject_scalars_in(&msg_AllScalars);

    memset(&msg_Tiny, 0, sizeof msg_Tiny);
    Sink_harness_inject_tiny_in(&msg_Tiny);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Sink_harness_ctl_a_count() == 1u);
     *     WF_TEST_CHECK(Sink_harness_ctl_a_at(0) != NULL); */
    WF_TEST_CHECK(Sink_harness_component()->state == WF_STATE_RUNNING);
}

void Sink_user_tests(void)
{
    Sink_harness_run("example", test_example);
}
