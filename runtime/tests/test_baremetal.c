/* The bare-metal executive (runtime/platform/baremetal), host build.
 *
 * Checks the superloop: contexts are cooperative run-to-completion tasks picked by
 * priority, timers driven by the tick counter, a full queue refuses the post, a nested
 * wait inside a handler runs the other tasks, contexts stop and drain, and nothing but an
 * execution context can be started as a "thread". Linked with wf_platform_baremetal_sim. */
#include "wf/wf_osal.h"
#include "wf_bm_port.h"
#include "wf_test.h"

#define LOG_MAX 64u

static int g_log[LOG_MAX];
static unsigned g_log_n;
static uint32_t g_ticks_a, g_ticks_b, g_ticks_side;
static bool g_wrong_context;

static void record(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    (void)instance;
    if (g_log_n < LOG_MAX) {
        g_log[g_log_n++] = (int)arg;
    }
}

static wf_context g_ctx[3];
static wf_event g_q[3][16];
static const uint8_t g_prio[3] = { 10u, 50u, 30u };
static const char *const g_names[3] = { "low", "high", "mid" };

static void init_ctx(wf_context *ctx, wf_event *q, uint32_t cap, uint8_t prio, const char *name)
{
    wf_context_config cfg = { .name = name, .priority = prio, .queue_storage = q, .queue_capacity = cap };
    CHECK_ST(wf_context_init(ctx, &cfg), WF_OK);
}

static void post(wf_context *ctx, wf_handler_fn fn, uint64_t arg, wf_status expect)
{
    wf_event ev = { .fn = fn, .arg = arg };
    CHECK_ST(wf_context_post(ctx, &ev), expect);
}

static void test_tick_source(void)
{
    CHECK_EQ(wf_osal_time_resolution_ns(), 1000000000u / WF_BM_TICK_HZ);
    uint64_t a = wf_osal_now_ns();
    CHECK_EQ(a % (1000000000u / WF_BM_TICK_HZ), 0);      /* time moves in whole ticks */
    wf_sleep_us(3000u);
    uint64_t b = wf_osal_now_ns();
    CHECK(b >= a + 2900000u);
    CHECK_EQ(wf_osal_now_us(), wf_osal_now_ns() / 1000u);
}

/* Events posted while nothing runs are dispatched by priority: every event of the
 * highest-priority context first, then the next one. */
static void test_scheduler_order(void)
{
    g_log_n = 0u;
    for (unsigned i = 0; i < 3u; i++) {
        init_ctx(&g_ctx[i], g_q[i], 16u, g_prio[i], g_names[i]);
        CHECK_ST(wf_context_start(&g_ctx[i]), WF_OK);
    }
    post(&g_ctx[0], record, 10, WF_OK);
    post(&g_ctx[0], record, 11, WF_OK);
    post(&g_ctx[2], record, 30, WF_OK);
    post(&g_ctx[1], record, 50, WF_OK);
    post(&g_ctx[2], record, 31, WF_OK);
    post(&g_ctx[1], record, 51, WF_OK);
    CHECK_EQ(g_log_n, 0);                 /* nothing runs until the main stack waits */
    wf_sleep_us(2000u);
    static const int expect[] = { 50, 51, 30, 31, 10, 11 };
    CHECK_EQ(g_log_n, 6);
    for (unsigned i = 0; i < 6u && i < g_log_n; i++) {
        CHECK_EQ(g_log[i], expect[i]);
    }
    wf_context_sched s;
    CHECK_ST(wf_context_get_sched(&g_ctx[1], &s), WF_OK);
    CHECK(s.started);
    CHECK_EQ(s.effective_priority, 50);
    CHECK_EQ(s.effective_cpus, 1);
}

/* A handler that posts to a higher-priority context does not lose the CPU: the step
 * runs to completion, and the higher-priority task runs before the next lower step. */
static void chain(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    record(NULL, NULL, arg);
    if (arg == 10) {
        post(&g_ctx[1], record, 50, WF_OK);
    }
}

static void test_run_to_completion(void)
{
    g_log_n = 0u;
    post(&g_ctx[0], chain, 10, WF_OK);
    post(&g_ctx[0], chain, 11, WF_OK);
    post(&g_ctx[2], chain, 30, WF_OK);
    wf_sleep_us(2000u);
    static const int expect[] = { 30, 10, 11, 50 };
    CHECK_EQ(g_log_n, 4);
    for (unsigned i = 0; i < 4u && i < g_log_n; i++) {
        CHECK_EQ(g_log[i], expect[i]);
    }
}

static wf_context g_full;
static wf_event g_full_q[4];

static void test_queue_full(void)
{
    g_log_n = 0u;
    init_ctx(&g_full, g_full_q, 4u, 20u, "full");
    CHECK_ST(wf_context_start(&g_full), WF_OK);
    for (int i = 0; i < 4; i++) {
        post(&g_full, record, (uint64_t)i, WF_OK);
    }
    post(&g_full, record, 99, WF_FULL);   /* bounded queue: refused, nothing is taken */
    wf_context_stats st;
    wf_context_get_stats(&g_full, &st);
    CHECK_EQ(st.post_full, 1);
    CHECK_EQ(st.queue_high_water, 4);
    wf_sleep_us(2000u);
    CHECK_EQ(g_log_n, 4);
    for (unsigned i = 0; i < 4u && i < g_log_n; i++) {
        CHECK_EQ(g_log[i], (int)i);
    }
    post(&g_full, record, 5, WF_OK);      /* room again after the dispatch */
    wf_sleep_us(1000u);
    CHECK_EQ(g_log_n, 5);
}

static wf_timer g_ta, g_tb, g_tside;

static void tick_a(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    (void)now;
    g_ticks_a++;
    if (!wf_context_is_current(&g_ctx[1])) {
        g_wrong_context = true;
    }
}

static void tick_b(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    (void)now;
    g_ticks_b++;
    if (!wf_context_is_current(&g_ctx[2])) {
        g_wrong_context = true;
    }
}

static void test_timers(void)
{
    wf_timer_config a = { .name = "a", .period_us = 1000u, .overrun = WF_OVERRUN_SKIP, .fn = tick_a };
    wf_timer_config b = { .name = "b", .period_us = 2000u, .overrun = WF_OVERRUN_SKIP, .fn = tick_b };
    CHECK_ST(wf_timer_init(&g_ta, &g_ctx[1], &a), WF_OK);
    CHECK_ST(wf_timer_init(&g_tb, &g_ctx[2], &b), WF_OK);
    CHECK_ST(wf_timer_start(&g_ta), WF_OK);
    CHECK_ST(wf_timer_start(&g_tb), WF_OK);
    wf_sleep_us(40000u);
    CHECK_ST(wf_timer_stop(&g_ta), WF_OK);
    CHECK_ST(wf_timer_stop(&g_tb), WF_OK);
    wf_log("timers: a %u calls in 40 ms (period 1 ms), b %u calls (period 2 ms)", (unsigned)g_ticks_a,
           (unsigned)g_ticks_b);
    CHECK(g_ticks_a >= 30u && g_ticks_a <= 40u);
    CHECK(g_ticks_b >= 15u && g_ticks_b <= 20u);
    CHECK(!g_wrong_context);
    uint32_t a_then = g_ticks_a;
    wf_sleep_us(5000u);
    CHECK_EQ(g_ticks_a, a_then);          /* stopped */
}

/* A handler that waits runs the superloop nested: other tasks keep running, the waiting
 * one is skipped (it is on the stack). */
static wf_context g_side;
static wf_event g_side_q[8];

static void side_tick(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    (void)now;
    g_ticks_side++;
}

static uint32_t g_side_during;

static void waits(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    uint32_t before = g_ticks_side;
    wf_sleep_us(10000u);
    g_side_during = g_ticks_side - before;
    if (!wf_context_is_current(&g_ctx[0])) {
        g_wrong_context = true;          /* the slots are restored after the nested steps */
    }
}

static void test_nested_wait(void)
{
    init_ctx(&g_side, g_side_q, 8u, 5u, "side");
    wf_timer_config c = { .name = "side", .period_us = 1000u, .overrun = WF_OVERRUN_SKIP, .fn = side_tick };
    CHECK_ST(wf_timer_init(&g_tside, &g_side, &c), WF_OK);
    CHECK_ST(wf_context_start(&g_side), WF_OK);
    CHECK_ST(wf_timer_start(&g_tside), WF_OK);
    post(&g_ctx[0], waits, 0, WF_OK);
    wf_sleep_us(15000u);
    CHECK(g_side_during >= 7u);
    CHECK(!g_wrong_context);
    wf_bm_stats s;
    wf_bm_get_stats(&s);
    CHECK(s.max_nesting >= 2u);
    CHECK(s.steps > 0u && s.passes >= s.steps);
}

static void not_a_context(void *arg) { (void)arg; }

static void test_no_threads(void)
{
    wf_osal_thread th;
    wf_osal_thread_config cfg = { .name = "thread", .priority = 1u };
    int dummy = 0;
    CHECK_ST(wf_osal_thread_create(&th, &cfg, not_a_context, &dummy), WF_INVALID);
}

static void test_stop(void)
{
    g_log_n = 0u;
    post(&g_ctx[2], record, 7, WF_OK);
    wf_bm_stats before;
    wf_bm_get_stats(&before);
    CHECK_ST(wf_context_stop(&g_ctx[2], 100000u), WF_OK);   /* drains the queued event, then ends */
    CHECK_EQ(g_log_n, 1);
    post(&g_ctx[2], record, 8, WF_UNAVAILABLE);
    wf_bm_stats after;
    wf_bm_get_stats(&after);
    CHECK_EQ(after.tasks + 1u, before.tasks);
    CHECK_ST(wf_context_start(&g_ctx[2]), WF_OK);           /* a stopped context starts again */
    post(&g_ctx[2], record, 9, WF_OK);
    wf_sleep_us(1000u);
    CHECK_EQ(g_log_n, 2);
    for (unsigned i = 0; i < 3u; i++) {
        CHECK_ST(wf_context_stop(&g_ctx[i], 100000u), WF_OK);
    }
    CHECK_ST(wf_context_stop(&g_full, 100000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_side, 100000u), WF_OK);
    wf_bm_get_stats(&after);
    CHECK_EQ(after.tasks, 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    RUN(test_tick_source);
    RUN(test_scheduler_order);
    RUN(test_run_to_completion);
    RUN(test_queue_full);
    RUN(test_timers);
    RUN(test_nested_wait);
    RUN(test_no_threads);
    RUN(test_stop);
    return wf_test_finish("test_baremetal");
}
