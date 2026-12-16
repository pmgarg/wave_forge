/* Your tests for component EvtMonitor.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_EvtMonitor executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in EvtMonitor_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   EvtMonitor_harness_bring_up()                  initialize, configure defaults, start
 *   EvtMonitor_harness_inject_events(&msg)     deliver a Evt to port `events`
 *   EvtMonitor_harness_configure_id(value)  set property `id` through configure
 *   EvtMonitor_get_<property>(EvtMonitor_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "EvtMonitor_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Evt msg_Evt;

    WF_TEST_STATUS(EvtMonitor_harness_bring_up(), WF_OK);

    memset(&msg_Evt, 0, sizeof msg_Evt);
    EvtMonitor_harness_inject_events(&msg_Evt);

    /* TODO: replace with what your logic should have done. */
    WF_TEST_CHECK(EvtMonitor_harness_component()->state == WF_STATE_RUNNING);
}

void EvtMonitor_user_tests(void)
{
    EvtMonitor_harness_run("example", test_example);
}
