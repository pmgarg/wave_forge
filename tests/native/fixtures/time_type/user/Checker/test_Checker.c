/* Test fixture (WINNF-TIME2): user tests of Checker. */
#include <string.h>

#include "Checker_harness.h"

static void stamp(uint32_t seq, wf_timebase tb, int64_t ns)
{
    Stamp m;
    memset(&m, 0, sizeof m);
    m.seq = seq;
    m.mark = 0xA5u;
    m.at.ns = ns;
    m.at.tb = tb;
    m.at.uncertainty_ns = 1u;
    m.at.flags = WF_TIME_F_MONOTONIC;
    Checker_harness_inject_in(&m);
}

static void test_checks(void)
{
    wf_time now;
    Checker_last_t last;

    if (!WF_TEST_STATUS(Checker_harness_bring_up(), WF_OK)) {
        return;
    }
    Checker_get_last(Checker_harness_self(), &last);
    WF_TEST_CHECK(last.uncertainty_ns == WF_TIME_UNCERTAINTY_UNKNOWN && last.tb == WF_TB_TERMINAL && last.ns == 0);
    (void)wf_time_now(WF_TB_TERMINAL, &now);
    stamp(0u, WF_TB_TERMINAL, now.ns - 10);
    WF_TEST_CHECK(Checker_get_bad(Checker_harness_self()) == 0u);
    Checker_get_last(Checker_harness_self(), &last);
    WF_TEST_CHECK(last.ns == now.ns - 10 && last.tb == WF_TB_TERMINAL && last.uncertainty_ns == 1u);
    stamp(1u, WF_TB_TAI, now.ns);                         /* wrong timebase */
    stamp(2u, WF_TB_TERMINAL, now.ns + 1000000000LL);     /* from the future */
    stamp(3u, WF_TB_TERMINAL, 5);                          /* goes back */
    WF_TEST_CHECK(Checker_get_bad(Checker_harness_self()) == 3u);
    WF_TEST_CHECK(Checker_get_checked(Checker_harness_self()) == 4u);
}

void Checker_user_tests(void)
{
    Checker_harness_run("checks", test_checks);
}
