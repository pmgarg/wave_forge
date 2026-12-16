/* Your tests for component Phy.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Phy executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Phy_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Phy_harness_bring_up()                  initialize, configure defaults, start
 *   Phy_harness_inject_tx(&msg)     deliver a Big to port `tx`
 *   Phy_harness_rx_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `rx`
 *   Phy_harness_configure_gain(value)  set property `gain` through configure
 *   Phy_get_<property>(Phy_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Phy_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{
    Big msg_Big;

    WF_TEST_STATUS(Phy_harness_bring_up(), WF_OK);

    memset(&msg_Big, 0, sizeof msg_Big);
    Phy_harness_inject_tx(&msg_Big);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Phy_harness_rx_count() == 1u);
     *     WF_TEST_CHECK(Phy_harness_rx_at(0) != NULL); */
    WF_TEST_CHECK(Phy_harness_component()->state == WF_STATE_RUNNING);
}

void Phy_user_tests(void)
{
    Phy_harness_run("example", test_example);
}
