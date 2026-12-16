/* Test fixture (WINNF-TIME): user tests of Alarm. The unit-test harness has no runtime timer
 * behind the component, so start_at reports WF_UNAVAILABLE there; the hooks still run. */
#include <string.h>

#include "Alarm_harness.h"

static void test_hooks_without_runtime_timer(void)
{
    wf_time at;

    if (!WF_TEST_STATUS(Alarm_harness_bring_up(), WF_OK)) {
        return;
    }
    WF_TEST_STATUS(wf_time_now(ALARM_TIMER_ALARM_TIMEBASE, &at), WF_OK);
    WF_TEST_STATUS(Alarm_alarm_start_at(Alarm_harness_self(), &at), WF_UNAVAILABLE);
    WF_TEST_STATUS(Alarm_alarm_cancel(Alarm_harness_self()), WF_UNAVAILABLE);
    WF_TEST_STATUS(Alarm_alarm_start_at(Alarm_harness_self(), NULL), WF_INVALID);
    Alarm_harness_fire_beat(5000u);
    Alarm_harness_fire_alarm(1u);
    WF_TEST_CHECK(Alarm_get_fired(Alarm_harness_self()) == 1u);
    WF_TEST_CHECK(ALARM_TIMER_ALARM_TIMEBASE == WF_TB_TERMINAL);
}

void Alarm_user_tests(void)
{
    Alarm_harness_run("hooks without a runtime timer", test_hooks_without_runtime_timer);
}
