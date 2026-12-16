/* Test fixture: user tests of Source. */
#include "Source_harness.h"
#include "Source_sample.h"

static void test_sends_and_checks(void)
{
    Sample back;

    if (!WF_TEST_STATUS(Source_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(Source_harness_configure_count(3u), WF_OK);
    for (uint64_t t = 1; t <= 5u; t++) {
        Source_harness_fire_tick(t * 500u);
    }
    if (!WF_TEST_CHECK(Source_harness_out_count() == 3u)) {
        return;
    }
    WF_TEST_CHECK(Source_harness_spare_count() == 0u);
    for (uint32_t i = 0; i < 3u; i++) {
        back = *Source_harness_out_at(i);
        back.hops = 2u;
        back.value += 11;
        Source_harness_inject_back(&back);
    }
    WF_TEST_CHECK(Source_get_ok(Source_harness_self()) == 3u);
    WF_TEST_CHECK(Source_get_done(Source_harness_self()));
    WF_TEST_CHECK(Source_harness_stop_requested());
    WF_TEST_STATUS(Source_harness_shut_down(), WF_OK);
}

void Source_user_tests(void)
{
    Source_harness_run("sends_and_checks", test_sends_and_checks);
}
