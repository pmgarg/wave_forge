/* Test fixture (WINNF-TIME2): user tests of TimeReader, in one process (the harness). */
#include <string.h>

#include "TimeReader_harness.h"

static void provide_tai(int64_t offset_ns)
{
    wf_time now;
    wf_time_ref ref;
    memset(&ref, 0, sizeof ref);
    (void)wf_time_now(WF_TB_TERMINAL, &now);
    ref.value.ns = 790000000LL * 1000000000LL + offset_ns + now.ns;
    ref.value.uncertainty_ns = 2000u;
    ref.stamp_terminal_ns = now.ns;
    WF_TEST_STATUS(wf_time_provide(WF_TB_TAI, &ref, WF_TIME_SOURCE_SIMULATED), WF_OK);
}

static void tick(void)
{
    Tick msg;
    memset(&msg, 0, sizeof msg);
    TimeReader_harness_inject_in(&msg);
}

static void test_unknown_tai_is_bad(void)
{
    (void)wf_time_forget(WF_TB_TAI);
    if (!WF_TEST_STATUS(TimeReader_harness_bring_up(), WF_OK)) {
        return;
    }
    tick();
    WF_TEST_CHECK(TimeReader_get_checked(TimeReader_harness_self()) == 1u);
    WF_TEST_CHECK(TimeReader_get_bad(TimeReader_harness_self()) == 1u);
    WF_TEST_CHECK(TimeReader_get_uncertainty_ns(TimeReader_harness_self()) == WF_TIME_UNCERTAINTY_UNKNOWN);
}

static void test_right_tai_is_good(void)
{
    provide_tai(0);
    if (!WF_TEST_STATUS(TimeReader_harness_bring_up(), WF_OK)) {
        return;
    }
    tick();
    tick();
    WF_TEST_CHECK(TimeReader_get_checked(TimeReader_harness_self()) == 2u);
    WF_TEST_CHECK(TimeReader_get_bad(TimeReader_harness_self()) == 0u);
    WF_TEST_CHECK(TimeReader_get_uncertainty_ns(TimeReader_harness_self()) >= 2000u);
    (void)wf_time_forget(WF_TB_TAI);
}

/* A reference 10 us off, with 2 us uncertainty: outside, so bad. */
static void test_wrong_tai_is_bad(void)
{
    provide_tai(10000);
    if (!WF_TEST_STATUS(TimeReader_harness_bring_up(), WF_OK)) {
        return;
    }
    tick();
    WF_TEST_CHECK(TimeReader_get_bad(TimeReader_harness_self()) == 1u);
    (void)wf_time_forget(WF_TB_TAI);
}

static void test_expect_unknown(void)
{
    (void)wf_time_forget(WF_TB_TAI);
    if (!WF_TEST_STATUS(TimeReader_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(TimeReader_harness_configure_expect_shared(false), WF_OK);
    tick();
    WF_TEST_CHECK(TimeReader_get_bad(TimeReader_harness_self()) == 0u);
    provide_tai(0);
    tick();   /* known although it should not be: bad */
    WF_TEST_CHECK(TimeReader_get_bad(TimeReader_harness_self()) == 1u);
    (void)wf_time_forget(WF_TB_TAI);
}

static void test_rounds_zero_refused(void)
{
    if (!WF_TEST_STATUS(TimeReader_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(TimeReader_harness_configure_rounds(0u), WF_INVALID);
    WF_TEST_CHECK(TimeReader_get_rounds(TimeReader_harness_self()) == 20u);
}

void TimeReader_user_tests(void)
{
    TimeReader_harness_run("unknown TAI is bad", test_unknown_tai_is_bad);
    TimeReader_harness_run("right TAI is good", test_right_tai_is_good);
    TimeReader_harness_run("wrong TAI is bad", test_wrong_tai_is_bad);
    TimeReader_harness_run("expect unknown", test_expect_unknown);
    TimeReader_harness_run("rounds 0 refused", test_rounds_zero_refused);
}
