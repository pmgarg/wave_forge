/* Your tests for component Stats (C++ class API on a std::pmr arena).
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* The tests are C and drive the C++ component through its generated C hooks, like every
 * other component test. With `wf test --strict` the heap guard is armed after bring-up:
 * the pmr containers of Stats must not reach the global heap. */
#include <stdio.h>
#include <string.h>

#include "Stats_harness.h"

static void inject(uint32_t seq, int32_t value)
{
    Reading r;

    memset(&r, 0, sizeof r);
    r.seq = seq;
    r.value = value;
    Stats_harness_inject_in(&r);
}

static bool label_is(const Summary *s, const char *text)
{
    const size_t len = strlen(text);
    return s->label_len == len && memcmp(s->label, text, len) == 0;
}

/* Median and mean of a growing window, and the label built in a std::pmr::string. */
static void test_statistics(void)
{
    static const int32_t values[] = {5, -3, 9, 1, 7};
    const Summary *s;

    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    for (uint32_t i = 0; i < 5u; i++) {
        inject(i, values[i]);
    }
    WF_TEST_CHECK(Stats_harness_out_count() == 5u);
    s = Stats_harness_out_at(0);
    WF_TEST_CHECK(s != NULL && s->seq == 0u && s->count == 1u && s->median == 5 && s->mean == 5);
    WF_TEST_CHECK(s != NULL && label_is(s, "n=1 median=5 mean=5"));
    s = Stats_harness_out_at(1);   /* {5, -3}: sorted {-3, 5}, index 1 */
    WF_TEST_CHECK(s != NULL && s->count == 2u && s->median == 5 && s->mean == 1);
    s = Stats_harness_out_at(4);   /* {5, -3, 9, 1, 7}: sorted {-3, 1, 5, 7, 9}; sum 19 */
    WF_TEST_CHECK(s != NULL && s->seq == 4u && s->count == 5u && s->median == 5 && s->mean == 3);
    WF_TEST_CHECK(s != NULL && label_is(s, "n=5 median=5 mean=3"));
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 5u);
}

/* The window slides: only the last `window` readings count; shrinking it at run time works. */
static void test_window_slides(void)
{
    const Summary *s;

    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(3u), WF_OK);
    for (uint32_t i = 0; i < 10u; i++) {
        inject(i, (int32_t)(i * 10u));
    }
    s = Stats_harness_out_at(9);   /* {70, 80, 90} */
    WF_TEST_CHECK(s != NULL && s->count == 3u && s->median == 80 && s->mean == 80);
    WF_TEST_STATUS(Stats_harness_configure_window(1u), WF_OK);
    inject(10u, -7);
    s = Stats_harness_out_at(10);
    WF_TEST_CHECK(s != NULL && s->count == 1u && s->median == -7 && s->mean == -7);
    WF_TEST_STATUS(Stats_harness_configure_window(256u), WF_OK);
}

/* The largest window, many times over: the reserved capacity is reused, the arena holds. */
static void test_full_window_many_times(void)
{
    const Summary *s;
    uint32_t peak_after_first;

    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(256u), WF_OK);
    for (uint32_t i = 0; i < 300u; i++) {
        inject(i, 1);
        Stats_harness_out_clear();
    }
    peak_after_first = Stats_get_arena_peak(Stats_harness_self());
    for (uint32_t i = 300; i < 1300u; i++) {
        inject(i, 2);
        Stats_harness_out_clear();
    }
    inject(1300u, 2);
    s = Stats_harness_out_at(0);
    WF_TEST_CHECK(s != NULL && s->seq == 1300u && s->count == 256u && s->median == 2 && s->mean == 2);
    /* Reserved at initialize: the handler never grows the arena use. */
    WF_TEST_CHECK(peak_after_first > 0u);
    WF_TEST_CHECK(Stats_get_arena_peak(Stats_harness_self()) == peak_after_first);
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 1301u);
}

/* Window outside 1..256 is refused and the old value stays. */
static void test_window_limits(void)
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(0u), WF_INVALID);
    WF_TEST_STATUS(Stats_harness_configure_window(257u), WF_INVALID);
    WF_TEST_CHECK(Stats_get_window(Stats_harness_self()) == 16u);
}

/* A full queue: the summary is counted as dropped, nothing breaks. */
static void test_queue_full(void)
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    Stats_harness_out_set_full(true);
    inject(0u, 1);
    WF_TEST_CHECK(Stats_harness_out_count() == 0u);
    WF_TEST_CHECK(Stats_state_of(Stats_harness_self())->dropped == 1u);
    Stats_harness_out_set_full(false);
    inject(1u, 3);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u);
    WF_TEST_CHECK(Stats_harness_out_at(0)->count == 2u);
}

/* Release destroys the C++ object and resets its arena; a second life starts from nothing. */
static void test_second_life(void)
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    inject(0u, 100);
    WF_TEST_STATUS(Stats_harness_shut_down(), WF_OK);
    Stats_harness_reset();
    Stats_harness_out_clear();
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    inject(0u, -100);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u);
    WF_TEST_CHECK(Stats_harness_out_at(0)->count == 1u && Stats_harness_out_at(0)->median == -100);
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 1u);
}

void Stats_user_tests(void)
{
    Stats_harness_run("statistics", test_statistics);
    Stats_harness_run("window_slides", test_window_slides);
    Stats_harness_run("full_window_many_times", test_full_window_many_times);
    Stats_harness_run("window_limits", test_window_limits);
    Stats_harness_run("queue_full", test_queue_full);
    Stats_harness_run("second_life", test_second_life);
}
