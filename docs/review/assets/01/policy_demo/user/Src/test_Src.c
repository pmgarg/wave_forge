/* Your tests for component Src.
 *
 * Created once by WaveForge for model PolicyDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Src executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Src_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Src_harness_bring_up()                  initialize, configure defaults, start
 *   Src_harness_fire_tick(now_us)     one tick of timer `tick`
 *   Src_harness_o_return_full_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `o_return_full`
 *   Src_harness_o_drop_new_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `o_drop_new`
 *   Src_harness_o_drop_oldest_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `o_drop_oldest`
 *   Src_harness_o_keep_latest_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `o_keep_latest`
 *   Src_harness_configure_burst(value)  set property `burst` through configure
 *   Src_get_<property>(Src_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Src_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{

    WF_TEST_STATUS(Src_harness_bring_up(), WF_OK);

    Src_harness_fire_tick(1000u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Src_harness_o_return_full_count() == 1u);
     *     WF_TEST_CHECK(Src_harness_o_return_full_at(0) != NULL); */
    WF_TEST_CHECK(Src_harness_component()->state == WF_STATE_RUNNING);
}

void Src_user_tests(void)
{
    Src_harness_run("example", test_example);
}
