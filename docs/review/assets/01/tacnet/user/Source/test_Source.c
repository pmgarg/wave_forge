/* Your tests for component Source.
 *
 * Created once by WaveForge for model TacNet. This file is yours: `wf generate`
 * never overwrites it.
 */
/* Built into the test_Source executable next to the generated checks and run by
 * `wf test` (ctest). The harness API is in Source_harness.h (generated): it drives
 * one instance in the calling thread, so there is nothing to synchronise.
 *
 *   Source_harness_bring_up()                  initialize, configure defaults, start
 *   Source_harness_fire_tick(now_us)     one tick of timer `tick`
 *   Source_harness_fire_slow(now_us)     one tick of timer `slow`
 *   Source_harness_out_a_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `out_a`
 *   Source_harness_out_b_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `out_b`
 *   Source_harness_big_out_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `big_out`
 *   Source_harness_scalars_out_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `scalars_out`
 *   Source_harness_tiny_out_count() / _at(i) / _clear() / _set_full(bool)   what was sent on `tiny_out`
 *   Source_harness_configure_count(value)  set property `count` through configure
 *   Source_harness_configure_p_u8(value)  set property `p_u8` through configure
 *   Source_harness_configure_p_u16(value)  set property `p_u16` through configure
 *   Source_harness_configure_p_u64(value)  set property `p_u64` through configure
 *   Source_harness_configure_p_i8(value)  set property `p_i8` through configure
 *   Source_harness_configure_p_i16(value)  set property `p_i16` through configure
 *   Source_harness_configure_p_i32(value)  set property `p_i32` through configure
 *   Source_harness_configure_p_i64(value)  set property `p_i64` through configure
 *   Source_harness_configure_p_bool(value)  set property `p_bool` through configure
 *   Source_harness_configure_p_f32(value)  set property `p_f32` through configure
 *   Source_harness_configure_p_f64(value)  set property `p_f64` through configure
 *   Source_get_<property>(Source_harness_self())   read any property
 *
 * Use WF_TEST_CHECK(condition) and WF_TEST_STATUS(call, WF_OK). Print with wf_log(),
 * not printf: the tests run with the heap guard armed when built with --strict. */
#include <string.h>

#include "Source_harness.h"

/* Example: the component comes up, takes one message per port and one tick per timer. */
static void test_example(void)
{

    WF_TEST_STATUS(Source_harness_bring_up(), WF_OK);

    Source_harness_fire_tick(500u);

    Source_harness_fire_slow(5000u);

    /* TODO: replace with what your logic should have done, for example:
     *     WF_TEST_CHECK(Source_harness_out_a_count() == 1u);
     *     WF_TEST_CHECK(Source_harness_out_a_at(0) != NULL); */
    WF_TEST_CHECK(Source_harness_component()->state == WF_STATE_RUNNING);
}

void Source_user_tests(void)
{
    Source_harness_run("example", test_example);
}
