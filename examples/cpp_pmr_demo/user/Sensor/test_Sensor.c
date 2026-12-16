/* Your tests for component Sensor.
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
#include <string.h>

#include "Sensor_harness.h"
#include "Sensor_logic.h"

/* One reading per tick, with the deterministic values. */
static void test_sends_readings(void)
{
    WF_TEST_STATUS(Sensor_harness_bring_up(), WF_OK);
    Sensor_harness_fire_tick(500u);
    Sensor_harness_fire_tick(1000u);
    WF_TEST_CHECK(Sensor_harness_out_count() == 2u);
    WF_TEST_CHECK(Sensor_harness_out_at(1)->seq == 1u);
    WF_TEST_CHECK(Sensor_harness_out_at(1)->value == sensor_value(1u));
}

/* A summary equal to the reference counts, a different one does not. */
static void test_checks_summaries(void)
{
    Summary ref;

    WF_TEST_STATUS(Sensor_harness_bring_up(), WF_OK);
    sensor_reference(0u, 16u, &ref);
    WF_TEST_CHECK(ref.count == 1u && ref.median == sensor_value(0u));
    Sensor_harness_inject_back(&ref);
    WF_TEST_CHECK(Sensor_get_summaries_ok(Sensor_harness_self()) == 1u);
    sensor_reference(1u, 16u, &ref);
    ref.median++;
    Sensor_harness_inject_back(&ref);
    WF_TEST_CHECK(Sensor_get_summaries_ok(Sensor_harness_self()) == 1u);
    WF_TEST_CHECK(Sensor_state_of(Sensor_harness_self())->bad == 1u);
}

/* The reference agrees with a hand computation, also once the window is full. */
static void test_reference(void)
{
    Summary ref;
    int32_t v[3];

    sensor_reference(5u, 3u, &ref);   /* readings 3, 4, 5 */
    v[0] = sensor_value(3u);
    v[1] = sensor_value(4u);
    v[2] = sensor_value(5u);
    WF_TEST_CHECK(ref.count == 3u);
    WF_TEST_CHECK(ref.mean == (int32_t)(((int64_t)v[0] + v[1] + v[2]) / 3));
    for (int i = 0; i < 2; i++) {   /* sort the three, the median is the middle one */
        for (int j = 0; j < 2 - i; j++) {
            if (v[j] > v[j + 1]) {
                const int32_t t = v[j];
                v[j] = v[j + 1];
                v[j + 1] = t;
            }
        }
    }
    WF_TEST_CHECK(ref.median == v[1]);
    WF_TEST_CHECK(ref.label_len > 0u && memcmp(ref.label, "n=3 ", 4u) == 0);
}

/* Window outside 1..256 is refused. */
static void test_window_limits(void)
{
    WF_TEST_STATUS(Sensor_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Sensor_harness_configure_window(0u), WF_INVALID);
    WF_TEST_STATUS(Sensor_harness_configure_window(257u), WF_INVALID);
    WF_TEST_STATUS(Sensor_harness_configure_window(256u), WF_OK);
}

void Sensor_user_tests(void)
{
    Sensor_harness_run("sends_readings", test_sends_readings);
    Sensor_harness_run("checks_summaries", test_checks_summaries);
    Sensor_harness_run("reference", test_reference);
    Sensor_harness_run("window_limits", test_window_limits);
}
