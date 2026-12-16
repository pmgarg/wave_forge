/* Test fixture (WINNF-TIME2): user tests of Stamper (a time property, a time message field). */
#include <string.h>

#include "Stamper_harness.h"

static void test_default_and_send(void)
{
    Stamper_epoch_t epoch;
    wf_time before;

    if (!WF_TEST_STATUS(Stamper_harness_bring_up(), WF_OK)) {
        return;
    }
    /* the model default (the harness has no assembly): 123456789 ns TAI, 1 us */
    Stamper_get_epoch(Stamper_harness_self(), &epoch);
    WF_TEST_CHECK(epoch.ns == 123456789 && epoch.tb == WF_TB_TAI && epoch.uncertainty_ns == 1000u && epoch.flags == 0u);
    WF_TEST_STATUS(wf_time_now(WF_TB_TERMINAL, &before), WF_OK);
    Stamper_harness_fire_beat(5000u);
    WF_TEST_CHECK(Stamper_harness_out_count() == 1u);
    const Stamp *m = Stamper_harness_out_at(0);
    WF_TEST_CHECK(m != NULL && m->at.tb == WF_TB_TERMINAL && m->at.ns >= before.ns && m->mark == 0xA5u);
}

static void test_configure_checks_the_timebase(void)
{
    Stamper_epoch_t v = {.ns = 42, .uncertainty_ns = 3u, .tb = WF_TB_SPECIFIC0 + 2u, .flags = 0u};
    Stamper_epoch_t got;

    if (!WF_TEST_STATUS(Stamper_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(Stamper_harness_configure_epoch(&v), WF_OK);
    Stamper_get_epoch(Stamper_harness_self(), &got);
    WF_TEST_CHECK(got.ns == 42 && got.tb == WF_TB_SPECIFIC0 + 2u && got.uncertainty_ns == 3u);
    v.tb = 7u;   /* reserved id */
    WF_TEST_STATUS(Stamper_harness_configure_epoch(&v), WF_INVALID);
    Stamper_get_epoch(Stamper_harness_self(), &got);
    WF_TEST_CHECK(got.tb == WF_TB_SPECIFIC0 + 2u);   /* refused: unchanged */
}

void Stamper_user_tests(void)
{
    Stamper_harness_run("default and send", test_default_and_send);
    Stamper_harness_run("configure checks the timebase", test_configure_checks_the_timebase);
}
