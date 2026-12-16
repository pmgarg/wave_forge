/* Test fixture (WINNF-TIME2): user tests of TimeSource. */
#include <string.h>

#include "TimeSource_harness.h"

static void test_provides_tai_then_ticks(void)
{
    wf_time_ref ref;
    uint16_t source = 0u;
    wf_time now;

    (void)wf_time_forget(WF_TB_TAI);
    if (!WF_TEST_STATUS(TimeSource_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_CHECK(TimeSource_get_provided(TimeSource_harness_self()) == 1u);
    WF_TEST_STATUS(wf_time_last_reference(WF_TB_TAI, &ref, &source), WF_OK);
    WF_TEST_CHECK(source == WF_TIME_SOURCE_SIMULATED);
    WF_TEST_CHECK(ref.value.uncertainty_ns == 2000u);
    WF_TEST_CHECK(ref.value.ns - ref.stamp_terminal_ns == 790000000LL * 1000000000LL);
    WF_TEST_STATUS(wf_time_now(WF_TB_TAI, &now), WF_OK);
    WF_TEST_CHECK(now.ns >= ref.value.ns);
    TimeSource_harness_fire_beat(10000u);
    TimeSource_harness_fire_beat(20000u);
    WF_TEST_CHECK(TimeSource_harness_out_count() == 2u);
    WF_TEST_CHECK(TimeSource_harness_out_at(1) != NULL && TimeSource_harness_out_at(1)->seq == 1u);
    WF_TEST_CHECK(TimeSource_get_sent(TimeSource_harness_self()) == 2u);
    (void)wf_time_forget(WF_TB_TAI);
}

/* A full connection: nothing counted as sent, the sequence number is not used up. */
static void test_full_connection(void)
{
    if (!WF_TEST_STATUS(TimeSource_harness_bring_up(), WF_OK)) {
        return;
    }
    TimeSource_harness_out_set_full(true);
    TimeSource_harness_fire_beat(10000u);
    WF_TEST_CHECK(TimeSource_get_sent(TimeSource_harness_self()) == 0u);
    TimeSource_harness_out_set_full(false);
    TimeSource_harness_fire_beat(20000u);
    WF_TEST_CHECK(TimeSource_harness_out_count() >= 1u);
    WF_TEST_CHECK(TimeSource_get_sent(TimeSource_harness_self()) == 1u);
    (void)wf_time_forget(WF_TB_TAI);
}

void TimeSource_user_tests(void)
{
    TimeSource_harness_run("provides TAI, then ticks", test_provides_tai_then_ticks);
    TimeSource_harness_run("full connection", test_full_connection);
}
