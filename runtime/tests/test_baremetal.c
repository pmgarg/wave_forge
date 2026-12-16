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
static uint64_t g_last_a, g_last_b;     /* `now` of the latest call of timer a / b */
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

/* Waits on the main stack (each runs the superloop) until `n` events were recorded. A fixed
 * sleep is not enough on a loaded host: the process may be stopped past its deadline before
 * the superloop ran once. At most 2 s; the checks after it report a shortfall. */
static void wait_for_log(unsigned n)
{
    for (int i = 0; i < 2000 && g_log_n < n; i++) {
        wf_sleep_us(1000u);
    }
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
    wait_for_log(6u);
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
    wait_for_log(4u);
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
    wait_for_log(4u);
    CHECK_EQ(g_log_n, 4);
    for (unsigned i = 0; i < 4u && i < g_log_n; i++) {
        CHECK_EQ(g_log[i], (int)i);
    }
    post(&g_full, record, 5, WF_OK);      /* room again after the dispatch */
    wait_for_log(5u);
    CHECK_EQ(g_log_n, 5);
}

static wf_timer g_ta, g_tb, g_tside;

static void tick_a(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    g_last_a = now;
    g_ticks_a++;
    if (!wf_context_is_current(&g_ctx[1])) {
        g_wrong_context = true;
    }
}

static void tick_b(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    g_last_b = now;
    g_ticks_b++;
    if (!wf_context_is_current(&g_ctx[2])) {
        g_wrong_context = true;
    }
}

/* Periodic timers with WF_OVERRUN_SKIP. A loaded host may stop the process for any time, so
 * the check does not count calls in a fixed time window. It checks what holds under any load:
 * the timer serves each deadline start + k * period (k >= 1) at most once, as a call or as a
 * missed period, and only once it is due; so after the latest call at `last`, calls + missed
 * <= (last - start) / period <= (last - start_lo) / period, start_lo read just before
 * wf_timer_start. (No exact lower bound: the host may also stop the process between the clock read of the timer and the call.) */
static void grid_check(const char *name, uint32_t calls, uint64_t missed, uint64_t last, uint64_t start_lo,
                       uint64_t period)
{
    uint64_t hi = (last - start_lo) / period;
    wf_log("timers: %s %u calls + %u missed, at most %u deadlines due", name, (unsigned)calls, (unsigned)missed,
           (unsigned)hi);
    CHECK(calls >= 1u);
    CHECK(calls + missed <= hi);
}

static void test_timers(void)
{
    wf_timer_config a = { .name = "a", .period_us = 1000u, .overrun = WF_OVERRUN_SKIP, .fn = tick_a };
    wf_timer_config b = { .name = "b", .period_us = 2000u, .overrun = WF_OVERRUN_SKIP, .fn = tick_b };
    CHECK_ST(wf_timer_init(&g_ta, &g_ctx[1], &a), WF_OK);
    CHECK_ST(wf_timer_init(&g_tb, &g_ctx[2], &b), WF_OK);
    uint64_t a_lo = wf_now_us();
    CHECK_ST(wf_timer_start(&g_ta), WF_OK);
    uint64_t a_hi = wf_now_us();
    CHECK_ST(wf_timer_start(&g_tb), WF_OK);
    for (int i = 0; i < 2000 && (g_ticks_a < 20u || g_ticks_b < 10u); i++) {
        wf_sleep_us(1000u);             /* at most 2 s; 40 ms when the host is idle */
    }
    CHECK_ST(wf_timer_stop(&g_ta), WF_OK);
    CHECK_ST(wf_timer_stop(&g_tb), WF_OK);
    grid_check("a (1 ms)", g_ticks_a, wf_timer_missed(&g_ta), g_last_a, a_lo, 1000u);
    grid_check("b (2 ms)", g_ticks_b, wf_timer_missed(&g_tb), g_last_b, a_hi, 2000u);
    CHECK(g_ticks_a >= 20u && g_ticks_b >= 10u);   /* reached within 2 s */
    CHECK(!g_wrong_context);
    uint32_t a_then = g_ticks_a;
    uint32_t b_then = g_ticks_b;
    wf_sleep_us(5000u);
    CHECK_EQ(g_ticks_a, a_then);          /* stopped */
    CHECK_EQ(g_ticks_b, b_then);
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
static bool g_waits_done;

static void waits(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    uint32_t before = g_ticks_side;
    for (int i = 0; i < 2000 && g_ticks_side - before < 5u; i++) {
        wf_sleep_us(1000u);              /* 5 ms when the host is idle, at most 2 s */
        if (!wf_context_is_current(&g_ctx[0])) {
            g_wrong_context = true;      /* the slots are restored after the nested steps */
        }
    }
    g_side_during = g_ticks_side - before;
    g_waits_done = true;
}

static bool waits_done(void)
{
    return g_waits_done;
}

static void test_nested_wait(void)
{
    init_ctx(&g_side, g_side_q, 8u, 5u, "side");
    wf_timer_config c = { .name = "side", .period_us = 1000u, .overrun = WF_OVERRUN_SKIP, .fn = side_tick };
    CHECK_ST(wf_timer_init(&g_tside, &g_side, &c), WF_OK);
    CHECK_ST(wf_context_start(&g_side), WF_OK);
    CHECK_ST(wf_timer_start(&g_tside), WF_OK);
    post(&g_ctx[0], waits, 0, WF_OK);
    for (int i = 0; i < 3000 && !waits_done(); i++) {
        wf_sleep_us(1000u);
    }
    CHECK(g_waits_done);
    CHECK(g_side_during >= 5u);          /* the timer of the other task ran during the nested wait */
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
    wait_for_log(2u);
    CHECK_EQ(g_log_n, 2);
    for (unsigned i = 0; i < 3u; i++) {
        CHECK_ST(wf_context_stop(&g_ctx[i], 100000u), WF_OK);
    }
    CHECK_ST(wf_context_stop(&g_full, 100000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_side, 100000u), WF_OK);
    wf_bm_get_stats(&after);
    CHECK_EQ(after.tasks, 0);
}

/* ---- events: flags, waits run the superloop ------------------------------------------ */
static wf_osal_event g_ev;
static wf_context g_sig;
static wf_event g_sig_q[4];

static void signal_ev(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    wf_osal_event_signal(&g_ev);
}

static void test_event_wait(void)
{
    CHECK_ST(wf_osal_event_init(&g_ev), WF_OK);
    uint64_t t0 = wf_now_us();
    CHECK(!wf_osal_event_wait(&g_ev, 3000u));            /* nobody signals: times out */
    CHECK(wf_now_us() - t0 >= 2900u);
    wf_osal_event_signal(&g_ev);
    wf_osal_event_signal(&g_ev);                          /* signals do not accumulate */
    CHECK(wf_osal_event_wait(&g_ev, 0u));
    CHECK(!wf_osal_event_wait(&g_ev, 0u));
    init_ctx(&g_sig, g_sig_q, 4u, 15u, "sig");
    CHECK_ST(wf_context_start(&g_sig), WF_OK);
    CHECK_ST(wf_context_start(&g_sig), WF_STATE);         /* already running: no second task */
    post(&g_sig, signal_ev, 0, WF_OK);
    t0 = wf_now_us();
    CHECK(wf_osal_event_wait(&g_ev, 1000000u));           /* a task signals while main waits */
    CHECK(wf_now_us() - t0 < 100000u);
    CHECK_ST(wf_context_stop(&g_sig, 100000u), WF_OK);
    wf_osal_event_destroy(&g_ev);
}

/* ---- run to completion: a long handler makes its timer overrun ------------------------- */
static wf_context g_busy;
static wf_event g_busy_q[4];
static wf_timer g_busy_timer;
static uint32_t g_busy_calls;
static bool g_spin_done;
static uint32_t g_spin_end_calls;           /* timer calls when the spin ended */
static uint64_t g_catchup_missed;           /* missed periods of the first timer call after it */

static void busy_tick(void *instance, void *msg, uint64_t now)
{
    (void)instance;
    (void)msg;
    (void)now;
    g_busy_calls++;
    if (g_spin_done && g_busy_calls == g_spin_end_calls + 1u) {
        g_catchup_missed = wf_timer_call_missed();   /* the catch-up call stands for the missed periods */
    }
}

static void spin_5ms(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    uint64_t until = wf_now_us() + 5500u;
    while (wf_now_us() < until) {
        /* no wait: nothing else runs, the timer of this core falls behind */
    }
    g_spin_end_calls = g_busy_calls;
    g_spin_done = true;
}

/* The timer and the spin share one context: the step that runs the spin served the timer
 * first, so its next deadline is at most one period after the spin began. The spin takes
 * >= 5.5 ms (more if the host stops the process), so the first timer call after it is the
 * catch-up call for >= 4 missed periods, followed by the call of the current period. */
static void test_overrun_coalesce(void)
{
    init_ctx(&g_busy, g_busy_q, 4u, 25u, "busy");
    wf_timer_config c = { .name = "busy", .period_us = 1000u, .overrun = WF_OVERRUN_COALESCE, .fn = busy_tick };
    CHECK_ST(wf_timer_init(&g_busy_timer, &g_busy, &c), WF_OK);
    CHECK_ST(wf_context_start(&g_busy), WF_OK);
    CHECK_ST(wf_timer_start(&g_busy_timer), WF_OK);
    wf_sleep_us(1500u);
    post(&g_busy, spin_5ms, 0, WF_OK);
    /* Wait for the calls after the spin, not for a fixed time: a loaded host may stop the
     * process for longer than any fixed sleep. At most 2 s. */
    for (int i = 0; i < 2000 && (!g_spin_done || g_busy_calls < g_spin_end_calls + 2u); i++) {
        wf_sleep_us(1000u);
    }
    CHECK_ST(wf_timer_stop(&g_busy_timer), WF_OK);
    wf_context_stats st;
    wf_context_get_stats(&g_busy, &st);
    wf_log("overrun: calls %u (%u after the spin), missed %u, catch-up for %u, overruns %u, max handler %u us",
           (unsigned)g_busy_calls, (unsigned)(g_busy_calls - g_spin_end_calls),
           (unsigned)wf_timer_missed(&g_busy_timer), (unsigned)g_catchup_missed, (unsigned)st.timer_overruns,
           (unsigned)st.max_handler_us);
    CHECK(g_spin_done);
    CHECK(g_busy_calls - g_spin_end_calls >= 2u);          /* coalesce: catch-up call, then the current one */
    CHECK(g_catchup_missed >= 4u);                          /* the periods the spin covered */
    CHECK(wf_timer_missed(&g_busy_timer) >= 4u);
    CHECK(st.timer_overruns >= 4u);
    CHECK(st.max_handler_us >= 5000u);
    CHECK_ST(wf_context_stop(&g_busy, 100000u), WF_OK);
}

/* ---- stop from a handler: itself (refused) and a context below it on the stack -------- */
static wf_context g_upper, g_lower;
static wf_event g_upper_q[4], g_lower_q[4];
static wf_status g_self_stop = WF_OK, g_lower_stop = WF_OK;
static bool g_upper_ran, g_lower_done;

static void upper_stops(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    g_self_stop = wf_context_stop(&g_upper, 1000u);
    g_lower_stop = wf_context_stop(&g_lower, 1000u);    /* lower waits below us: cannot finish now */
    g_upper_ran = true;
}

static void lower_waits(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    post(&g_upper, upper_stops, 0, WF_OK);
    for (int i = 0; i < 2000 && !g_upper_ran; i++) {
        wf_sleep_us(1000u);                              /* nested superloop: runs g_upper */
    }
    g_lower_done = true;
}

static void test_stop_from_handler(void)
{
    init_ctx(&g_upper, g_upper_q, 4u, 70u, "upper");
    init_ctx(&g_lower, g_lower_q, 4u, 40u, "lower");
    CHECK_ST(wf_context_start(&g_upper), WF_OK);
    CHECK_ST(wf_context_start(&g_lower), WF_OK);
    post(&g_lower, lower_waits, 0, WF_OK);
    for (int i = 0; i < 4000 && !g_lower_done; i++) {
        wf_sleep_us(1000u);
    }
    CHECK(g_upper_ran && g_lower_done);
    CHECK_ST(g_self_stop, WF_STATE);                     /* a context cannot join itself */
    CHECK_ST(g_lower_stop, WF_TIMEOUT);                  /* the join gave up; nothing hung */
    CHECK_ST(wf_context_stop(&g_lower, 100000u), WF_OK); /* from main it finishes */
    CHECK_ST(wf_context_stop(&g_upper, 100000u), WF_OK);
    wf_bm_stats s;
    wf_bm_get_stats(&s);
    CHECK_EQ(s.tasks, 0);
}

/* ---- the static task table -------------------------------------------------------------- */
static wf_context g_many[WF_BM_MAX_TASKS + 1u];
static wf_event g_many_q[WF_BM_MAX_TASKS + 1u][2];

static void test_task_table_full(void)
{
    for (uint32_t i = 0; i <= WF_BM_MAX_TASKS; i++) {
        init_ctx(&g_many[i], g_many_q[i], 2u, (uint8_t)(i % 100u), "many");
    }
    for (uint32_t i = 0; i < WF_BM_MAX_TASKS; i++) {
        CHECK_ST(wf_context_start(&g_many[i]), WF_OK);
    }
    CHECK_ST(wf_context_start(&g_many[WF_BM_MAX_TASKS]), WF_EXHAUSTED);   /* no allocation: a fixed table */
    for (uint32_t i = 0; i < WF_BM_MAX_TASKS; i++) {
        CHECK_ST(wf_context_stop(&g_many[i], 100000u), WF_OK);
    }
    CHECK_ST(wf_context_start(&g_many[WF_BM_MAX_TASKS]), WF_OK);          /* joined slots are free again */
    post(&g_many[WF_BM_MAX_TASKS], record, 1, WF_OK);
    wf_sleep_us(1000u);
    CHECK_ST(wf_context_stop(&g_many[WF_BM_MAX_TASKS], 100000u), WF_OK);
    wf_bm_stats s;
    wf_bm_get_stats(&s);
    CHECK_EQ(s.tasks, 0);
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
    RUN(test_event_wait);
    RUN(test_overrun_coalesce);
    RUN(test_stop_from_handler);
    RUN(test_task_table_full);
    return wf_test_finish("test_baremetal");
}
