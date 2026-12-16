/* Your tests for component Stats (C++ class implementations).
 *
 * Created once by WaveForge for model CppPmrDemo. This file is yours: `wf generate`
 * never overwrites it.
 */
/* C++ tests of the C++ Stats component, run by `wf test` for each of its class implementations
 * (linux_cpp, rtos_cpp). They drive the instance through the generated C harness and look at its
 * std::pmr arena with wf_gen::Stats_arena_of(). With `wf test --strict` the heap guard is armed
 * after bring-up: the containers of the component, and of these tests, must not reach the heap. */
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <memory_resource>
#include <vector>

#include "Stats.hpp"
#include "Stats_harness.h"

namespace {

void inject(uint32_t seq, int32_t value)
{
    Reading r;
    std::memset(&r, 0, sizeof r);
    r.seq = seq;
    r.value = value;
    Stats_harness_inject_in(&r);
}

bool label_is(const Summary *s, const char *text)
{
    const std::size_t len = std::strlen(text);
    return s != nullptr && s->label_len == len && std::memcmp(s->label, text, len) == 0;
}

wf::pmr::arena_resource *arena()
{
    return wf_gen::Stats_arena_of(Stats_harness_self());
}

/* Median and mean of a growing window, and the label built in a std::pmr::string. */
void test_statistics()
{
    static const int32_t values[] = {5, -3, 9, 1, 7};

    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    for (uint32_t i = 0; i < 5u; i++) {
        inject(i, values[i]);
    }
    WF_TEST_CHECK(Stats_harness_out_count() == 5u);
    const Summary *s = Stats_harness_out_at(0);
    WF_TEST_CHECK(s != nullptr && s->seq == 0u && s->count == 1u && s->median == 5 && s->mean == 5);
    WF_TEST_CHECK(label_is(s, "n=1 median=5 mean=5"));
    s = Stats_harness_out_at(1);   // {5, -3}: sorted {-3, 5}, index 1
    WF_TEST_CHECK(s != nullptr && s->count == 2u && s->median == 5 && s->mean == 1);
    s = Stats_harness_out_at(4);   // {5, -3, 9, 1, 7}: sorted {-3, 1, 5, 7, 9}; sum 19
    WF_TEST_CHECK(s != nullptr && s->seq == 4u && s->count == 5u && s->median == 5 && s->mean == 3);
    WF_TEST_CHECK(label_is(s, "n=5 median=5 mean=3"));
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 5u);
}

/* The window slides: only the last `window` readings count; shrinking it at run time works. */
void test_window_slides()
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(3u), WF_OK);
    for (uint32_t i = 0; i < 10u; i++) {
        inject(i, static_cast<int32_t>(i * 10u));
    }
    const Summary *s = Stats_harness_out_at(9);   // {70, 80, 90}
    WF_TEST_CHECK(s != nullptr && s->count == 3u && s->median == 80 && s->mean == 80);
    WF_TEST_STATUS(Stats_harness_configure_window(1u), WF_OK);
    inject(10u, -7);
    s = Stats_harness_out_at(10);
    WF_TEST_CHECK(s != nullptr && s->count == 1u && s->median == -7 && s->mean == -7);
}

/* A pseudo-random stream against a reference computed here with std::pmr containers on a
 * test arena of our own: the test itself stays off the heap as well. */
void test_against_pmr_reference()
{
    alignas(std::max_align_t) static unsigned char buffer[4096];
    wf::pmr::arena_resource ref_arena(buffer, sizeof buffer, wf::pmr::arena_kind::monotonic, "test_reference");
    std::pmr::vector<int32_t> stream(&ref_arena);
    std::pmr::vector<int32_t> sorted(&ref_arena);
    stream.reserve(200);
    sorted.reserve(16);   // reserved once: the loop below allocates nothing more

    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(10u), WF_OK);
    uint32_t x = 12345u;
    uint32_t mismatches = 0;
    for (uint32_t i = 0; i < 200u; i++) {
        x = x * 1103515245u + 12345u;
        const int32_t v = static_cast<int32_t>((x >> 16) % 2001u) - 1000;
        stream.push_back(v);
        Stats_harness_out_clear();
        inject(i, v);
        const std::size_t first = stream.size() > 10u ? stream.size() - 10u : 0u;
        sorted.assign(stream.begin() + static_cast<std::ptrdiff_t>(first), stream.end());
        int64_t sum = 0;
        for (const int32_t value : sorted) {
            sum += value;
        }
        std::sort(sorted.begin(), sorted.end());
        const Summary *s = Stats_harness_out_at(0);
        if (s == nullptr || s->count != sorted.size() || s->median != sorted[sorted.size() / 2u]
            || s->mean != static_cast<int32_t>(sum / static_cast<int64_t>(sorted.size()))) {
            mismatches++;
        }
    }
    WF_TEST_CHECK(mismatches == 0u);
    WF_TEST_CHECK(ref_arena.allocations() == 2u);
}

/* Capacity is reserved at initialize: the handler never allocates, whatever the window. */
void test_handler_allocates_nothing()
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    wf::pmr::arena_resource *a = arena();
    WF_TEST_CHECK(a != nullptr);
    if (a == nullptr) {
        return;
    }
    const uint64_t allocations = a->allocations();
    const std::size_t in_use = a->in_use();
    WF_TEST_CHECK(allocations == 3u);   // window, scratch, label
    WF_TEST_CHECK(in_use > 0u && in_use <= a->capacity());
    for (uint32_t i = 0; i < 1000u; i++) {
        if (i % 100u == 0u) {
            WF_TEST_STATUS(Stats_harness_configure_window(static_cast<uint16_t>(1u + (i * 7u) % 256u)), WF_OK);
        }
        inject(i, static_cast<int32_t>(i));
        Stats_harness_out_clear();
    }
    WF_TEST_CHECK(a->allocations() == allocations);
    WF_TEST_CHECK(a->in_use() == in_use);
    WF_TEST_CHECK(a->peak() == in_use);
    WF_TEST_CHECK(Stats_get_arena_peak(Stats_harness_self()) == in_use);
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 1000u);
}

/* Window outside 1..256 is refused and the old value stays. */
void test_window_limits()
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_STATUS(Stats_harness_configure_window(0u), WF_INVALID);
    WF_TEST_STATUS(Stats_harness_configure_window(257u), WF_INVALID);
    WF_TEST_CHECK(Stats_get_window(Stats_harness_self()) == 16u);
}

/* A full queue: the summary is counted as dropped, nothing breaks. */
void test_queue_full()
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    Stats_harness_out_set_full(true);
    inject(0u, 1);
    WF_TEST_CHECK(Stats_harness_out_count() == 0u);
    WF_TEST_CHECK(Stats_state_of(Stats_harness_self())->dropped == 1u);
    Stats_harness_out_set_full(false);
    inject(1u, 3);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u && Stats_harness_out_at(0)->count == 2u);
}

/* Release destroys the C++ object and its arena; a second life starts from nothing. */
void test_second_life()
{
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    const std::size_t first_in_use = arena() != nullptr ? arena()->in_use() : 0u;
    inject(0u, 100);
    WF_TEST_STATUS(Stats_harness_shut_down(), WF_OK);
    WF_TEST_CHECK(arena() == nullptr);
    Stats_harness_reset();
    Stats_harness_out_clear();
    WF_TEST_STATUS(Stats_harness_bring_up(), WF_OK);
    WF_TEST_CHECK(arena() != nullptr && arena()->in_use() == first_in_use && arena()->allocations() == 3u);
    inject(0u, -100);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u);
    WF_TEST_CHECK(Stats_harness_out_count() == 1u && Stats_harness_out_at(0)->count == 1u
                  && Stats_harness_out_at(0)->median == -100);
    WF_TEST_CHECK(Stats_get_processed(Stats_harness_self()) == 1u);
}

}  // namespace

void Stats_user_tests(void)
{
    Stats_harness_run("statistics", test_statistics);
    Stats_harness_run("window_slides", test_window_slides);
    Stats_harness_run("against_pmr_reference", test_against_pmr_reference);
    Stats_harness_run("handler_allocates_nothing", test_handler_allocates_nothing);
    Stats_harness_run("window_limits", test_window_limits);
    Stats_harness_run("queue_full", test_queue_full);
    Stats_harness_run("second_life", test_second_life);
}
