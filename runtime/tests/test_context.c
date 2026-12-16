/* wf_context and wf_timer: ordering, posts from many threads, queue full,
 * stop/drain, pool hand-back, skip versus coalesce under a slow handler. */
#include <stdatomic.h>

#include "wf_test.h"

TEST_STACK(g_stacks, 6);

/* ---- ordering and stats ---------------------------------------------------- */
#define ORDER_N 1000u
static wf_context g_ctx;
static wf_event g_queue[ORDER_N];
static _Atomic uint32_t g_seen;
static _Atomic uint32_t g_out_of_order;
static _Atomic uint32_t g_wrong_ctx;
static int g_tag;

static void order_handler(void *instance, void *msg, uint64_t arg)
{
    (void)msg;
    if (instance != &g_tag || !wf_context_is_current(&g_ctx)) {
        atomic_fetch_add(&g_wrong_ctx, 1u);
    }
    if (arg != atomic_load(&g_seen)) {
        atomic_fetch_add(&g_out_of_order, 1u);
    }
    atomic_fetch_add(&g_seen, 1u);
}

static void test_ordering(void)
{
    wf_context_config cfg = { .name = "order", .priority = 20, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue,
                              .queue_capacity = ORDER_N };
    CHECK_ST(wf_context_init(&g_ctx, &cfg), WF_OK);
    CHECK(!wf_context_is_current(&g_ctx));
    /* events posted before start are kept and run in order afterwards */
    for (uint32_t i = 0; i < ORDER_N; i++) {
        wf_event ev = { .fn = order_handler, .instance = &g_tag, .arg = i };
        CHECK_ST(wf_context_post(&g_ctx, &ev), WF_OK);
    }
    wf_event one_more = { .fn = order_handler, .instance = &g_tag, .arg = ORDER_N };
    CHECK_ST(wf_context_post(&g_ctx, &one_more), WF_FULL);
    CHECK_EQ(atomic_load(&g_seen), 0);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    CHECK_ST(wf_context_start(&g_ctx), WF_STATE);
    WAIT_FOR(atomic_load(&g_seen) == ORDER_N, 10000);
    CHECK_EQ(atomic_load(&g_seen), ORDER_N);
    CHECK_EQ(atomic_load(&g_out_of_order), 0);
    CHECK_EQ(atomic_load(&g_wrong_ctx), 0);
    wf_context_stats st;
    wf_context_get_stats(&g_ctx, &st);
    CHECK_EQ(st.dispatched, ORDER_N);
    CHECK_EQ(st.posted, ORDER_N);
    CHECK_EQ(st.post_full, 1);
    CHECK_EQ(st.queue_high_water, ORDER_N);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK); /* idempotent */
    wf_event late = { .fn = order_handler, .instance = &g_tag };
    CHECK_ST(wf_context_post(&g_ctx, &late), WF_UNAVAILABLE);
    CHECK_ST(wf_context_post(&g_ctx, NULL), WF_INVALID);
    wf_context_config bad = cfg;
    bad.queue_capacity = 0;
    wf_context scratch;
    CHECK_ST(wf_context_init(&scratch, &bad), WF_INVALID);
}

/* ---- many producers -------------------------------------------------------- */
#define PRODUCERS 4u
#define PER_PRODUCER 20000u
static wf_context g_sink;
static wf_event g_sink_queue[256];
static wf_context g_prod[PRODUCERS];
static wf_event g_prod_queue[PRODUCERS][2];
static _Atomic uint32_t g_next[PRODUCERS];
static _Atomic uint32_t g_sink_errors;
static _Atomic uint32_t g_sink_total;
static _Atomic uint32_t g_prod_done;
static _Atomic uint64_t g_prod_full;

static void sink_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    uint32_t producer = (uint32_t)(arg >> 32), n = (uint32_t)arg;
    if (producer >= PRODUCERS || atomic_load(&g_next[producer]) != n) {
        atomic_fetch_add(&g_sink_errors, 1u); /* lost, duplicated or reordered */
    } else {
        atomic_store(&g_next[producer], n + 1u);
    }
    atomic_fetch_add(&g_sink_total, 1u);
}

static void producer_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    for (uint32_t n = 0; n < PER_PRODUCER; n++) {
        wf_event ev = { .fn = sink_handler, .arg = (arg << 32) | n };
        wf_status st;
        while ((st = wf_context_post(&g_sink, &ev)) == WF_FULL) {
            atomic_fetch_add(&g_prod_full, 1u);
            wf_sleep_us(50u); /* nonblocking post: the producer decides what to do when full */
        }
        if (st != WF_OK) {
            atomic_fetch_add(&g_sink_errors, 1u);
        }
    }
    atomic_fetch_add(&g_prod_done, 1u);
}

static void test_many_producers(void)
{
    wf_context_config sink_cfg = { .name = "sink", .priority = 30, .stack = g_stacks[0],
                                   .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_sink_queue,
                                   .queue_capacity = 256 };
    CHECK_ST(wf_context_init(&g_sink, &sink_cfg), WF_OK);
    CHECK_ST(wf_context_start(&g_sink), WF_OK);
    static const char *names[PRODUCERS] = { "prod0", "prod1", "prod2", "prod3" };
    for (uint32_t p = 0; p < PRODUCERS; p++) {
        wf_context_config cfg = { .name = names[p], .priority = 10, .stack = g_stacks[1u + p],
                                  .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_prod_queue[p],
                                  .queue_capacity = 2 };
        CHECK_ST(wf_context_init(&g_prod[p], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_prod[p]), WF_OK);
        wf_event go = { .fn = producer_handler, .arg = p };
        CHECK_ST(wf_context_post(&g_prod[p], &go), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_sink_total) == PRODUCERS * PER_PRODUCER, 60000);
    WAIT_FOR(atomic_load(&g_prod_done) == PRODUCERS, 5000);
    CHECK_EQ(atomic_load(&g_prod_done), PRODUCERS);
    CHECK_EQ(atomic_load(&g_sink_total), PRODUCERS * PER_PRODUCER);
    CHECK_EQ(atomic_load(&g_sink_errors), 0);
    for (uint32_t p = 0; p < PRODUCERS; p++) {
        CHECK_EQ(atomic_load(&g_next[p]), PER_PRODUCER);
        CHECK_ST(wf_context_stop(&g_prod[p], 1000000u), WF_OK);
    }
    wf_context_stats st;
    wf_context_get_stats(&g_sink, &st);
    CHECK_EQ(st.dispatched, PRODUCERS * PER_PRODUCER);
    CHECK_EQ(st.post_full, atomic_load(&g_prod_full));
    CHECK(st.queue_high_water >= 1u && st.queue_high_water <= 256u);
    CHECK_ST(wf_context_stop(&g_sink, 1000000u), WF_OK);
}

/* ---- stop: drain, and the bounded drain window ------------------------------ */
#define DRAIN_N 20u
static wf_context g_drain;
static wf_event g_drain_queue[DRAIN_N];
static WF_ALIGNAS(16) unsigned char g_drain_storage[WF_POOL_STORAGE_BYTES(32, DRAIN_N)];
static wf_pool g_drain_pool;
static _Atomic uint32_t g_drain_seen;
static _Atomic uint32_t g_drain_bad;
static _Atomic uint32_t g_self_stop;

static void slow_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    if (msg == NULL || *(uint32_t *)msg != (uint32_t)arg) {
        atomic_fetch_add(&g_drain_bad, 1u);
    }
    if (arg == 0u) {
        /* a context cannot stop itself */
        atomic_store(&g_self_stop, (uint32_t)wf_context_stop(&g_drain, 0u));
    }
    wf_sleep_us(5000u);
    atomic_fetch_add(&g_drain_seen, 1u);
}

static void fill_drain_queue(void)
{
    for (uint32_t i = 0; i < DRAIN_N; i++) {
        void *block = NULL;
        CHECK_ST(wf_pool_acquire(&g_drain_pool, &block), WF_OK);
        *(uint32_t *)block = i;
        wf_event ev = { .fn = slow_handler, .msg = block, .msg_pool = &g_drain_pool, .arg = i };
        CHECK_ST(wf_context_post(&g_drain, &ev), WF_OK);
    }
}

static void test_stop_drains(void)
{
    wf_context_config cfg = { .name = "drain", .priority = 20, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_drain_queue,
                              .queue_capacity = DRAIN_N };
    wf_pool_stats ps;

    /* generous window: everything queued is handled before stop returns */
    CHECK_ST(wf_pool_init(&g_drain_pool, g_drain_storage, sizeof(g_drain_storage), 32, DRAIN_N), WF_OK);
    CHECK_ST(wf_context_init(&g_drain, &cfg), WF_OK);
    atomic_store(&g_drain_seen, 0u);
    atomic_store(&g_self_stop, (uint32_t)WF_OK);
    fill_drain_queue();
    CHECK_ST(wf_context_start(&g_drain), WF_OK);
    CHECK_ST(wf_context_stop(&g_drain, 5000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_drain_seen), DRAIN_N);
    CHECK_EQ(atomic_load(&g_drain_bad), 0);
    CHECK_EQ(atomic_load(&g_self_stop), WF_STATE);
    wf_pool_get_stats(&g_drain_pool, &ps);
    CHECK_EQ(ps.in_use, 0); /* the context released every message block */
    CHECK_EQ(ps.released, DRAIN_N);

    /* short window: stop returns on time, the rest is discarded, blocks still come home */
    CHECK_ST(wf_pool_init(&g_drain_pool, g_drain_storage, sizeof(g_drain_storage), 32, DRAIN_N), WF_OK);
    CHECK_ST(wf_context_init(&g_drain, &cfg), WF_OK);
    atomic_store(&g_drain_seen, 0u);
    fill_drain_queue();
    CHECK_ST(wf_context_start(&g_drain), WF_OK);
    WAIT_FOR(atomic_load(&g_drain_seen) >= 1u, 5000);
    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_context_stop(&g_drain, 20000u), WF_OK);
    uint64_t took = wf_now_us() - t0;
    uint32_t seen = atomic_load(&g_drain_seen);
    CHECK(seen >= 1u && seen < DRAIN_N);
    CHECK(took < 1000000u);
    wf_pool_get_stats(&g_drain_pool, &ps);
    CHECK_EQ(ps.in_use, 0);
    wf_context_stats cs;
    wf_context_get_stats(&g_drain, &cs);
    CHECK_EQ(cs.dispatched, seen);
    CHECK(cs.max_handler_us >= 4000u);

    /* a stopped context can be started again */
    atomic_store(&g_drain_seen, 0u);
    CHECK_ST(wf_context_start(&g_drain), WF_OK);
    void *block = NULL;
    CHECK_ST(wf_pool_acquire(&g_drain_pool, &block), WF_OK);
    *(uint32_t *)block = 7u;
    wf_event ev = { .fn = slow_handler, .msg = block, .msg_pool = &g_drain_pool, .arg = 7u };
    CHECK_ST(wf_context_post(&g_drain, &ev), WF_OK);
    CHECK_ST(wf_context_stop(&g_drain, 1000000u), WF_OK);
    CHECK_EQ(atomic_load(&g_drain_seen), 1);
}

/* ---- timers ------------------------------------------------------------------ */
#define MAX_CALLS 64u
typedef struct {
    wf_timer timer;
    _Atomic uint32_t calls;
    uint64_t at[MAX_CALLS];   /* now_us given to each call */
    uint64_t call_missed[MAX_CALLS]; /* wf_timer_call_missed() inside each call */
    uint64_t stall_us;        /* the first call takes this long */
    _Atomic uint32_t bad;
} timer_probe;

static wf_context g_tctx;
static wf_event g_tqueue[8];
static timer_probe g_a, g_b;

static void timer_handler(void *instance, void *msg, uint64_t now_us)
{
    timer_probe *p = instance;
    uint32_t n = atomic_load(&p->calls);
    if (msg != NULL || !wf_context_is_current(&g_tctx)) {
        atomic_fetch_add(&p->bad, 1u);
    }
    if (n < MAX_CALLS) {
        p->at[n] = now_us;
        p->call_missed[n] = wf_timer_call_missed();
    }
    if (n == 0u && p->stall_us != 0u) {
        wf_sleep_us(p->stall_us);
    }
    atomic_store(&p->calls, n + 1u);
}

static void start_timer_ctx(void)
{
    wf_context_config cfg = { .name = "timers", .priority = 40, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_tqueue, .queue_capacity = 8 };
    CHECK_ST(wf_context_init(&g_tctx, &cfg), WF_OK);
    memset(&g_a, 0, sizeof(g_a));
    memset(&g_b, 0, sizeof(g_b));
}

static uint64_t sum_call_missed(const timer_probe *p)
{
    uint64_t sum = 0u;
    uint32_t n = atomic_load(&p->calls);
    for (uint32_t i = 0; i < n && i < MAX_CALLS; i++) {
        sum += p->call_missed[i];
    }
    return sum;
}

static void test_timer_periodic(void)
{
    start_timer_ctx();
    wf_timer_config ca = { .name = "a", .period_us = 5000u, .overrun = WF_OVERRUN_SKIP, .fn = timer_handler,
                           .instance = &g_a };
    wf_timer_config cb = { .name = "b", .period_us = 20000u, .overrun = WF_OVERRUN_COALESCE, .fn = timer_handler,
                           .instance = &g_b };
    wf_timer_config bad = ca;
    bad.period_us = 0u;
    CHECK_ST(wf_timer_init(&g_a.timer, &g_tctx, &bad), WF_INVALID);
    CHECK_ST(wf_timer_init(&g_a.timer, &g_tctx, &ca), WF_OK);
    CHECK_ST(wf_timer_init(&g_b.timer, &g_tctx, &cb), WF_OK);
    wf_timer never;
    memset(&never, 0, sizeof(never));
    CHECK_ST(wf_timer_start(&never), WF_INVALID);
    CHECK_ST(wf_context_start(&g_tctx), WF_OK);
    wf_sleep_us(30000u);
    CHECK_EQ(atomic_load(&g_a.calls), 0); /* initialised but not started: silent */
    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_timer_start(&g_a.timer), WF_OK);
    CHECK_ST(wf_timer_start(&g_b.timer), WF_OK);
    wf_sleep_us(200000u);
    CHECK_ST(wf_timer_stop(&g_a.timer), WF_OK);
    CHECK_ST(wf_timer_stop(&g_b.timer), WF_OK);
    uint64_t window = wf_now_us() - t0;
    wf_sleep_us(10000u); /* a handler that was already running may still finish */
    uint32_t a = atomic_load(&g_a.calls), b = atomic_load(&g_b.calls);
    uint64_t a_missed = wf_timer_missed(&g_a.timer), b_missed = wf_timer_missed(&g_b.timer);
    /* Every period is either served or counted as missed; nothing fires early or twice. */
    CHECK(a + a_missed <= window / 5000u);
    CHECK(a + a_missed + 2u >= 200000u / 5000u);
    CHECK(b <= window / 20000u + b_missed);
    CHECK(b + b_missed + 2u >= 200000u / 20000u);
    CHECK(a >= 10u); /* a sanity floor that survives a very loaded host */
    for (uint32_t i = 0; i < a && i < MAX_CALLS; i++) {
        if (g_a.at[i] < t0 + 5000u || (i > 0u && g_a.at[i] <= g_a.at[i - 1u])) {
            CHECK(g_a.at[i] >= t0 + 5000u);          /* never before the first deadline */
            CHECK(i == 0u || g_a.at[i] > g_a.at[i - 1u]);
            break;
        }
    }
    CHECK_EQ(atomic_load(&g_a.bad), 0);
    CHECK_EQ(atomic_load(&g_b.bad), 0);
    wf_sleep_us(30000u);
    CHECK_EQ(atomic_load(&g_a.calls), a); /* stopped timers stay silent */
    wf_context_stats st;
    wf_context_get_stats(&g_tctx, &st);
    CHECK_EQ(st.timer_fired, a + b);
    CHECK_EQ(st.timer_overruns, a_missed + b_missed);
    CHECK_ST(wf_context_stop(&g_tctx, 1000000u), WF_OK);
    /* every missed period was reported to exactly one call, by both policies */
    CHECK_EQ(sum_call_missed(&g_a), a_missed);
    CHECK_EQ(sum_call_missed(&g_b), b_missed);
    CHECK_EQ(wf_timer_call_missed(), 0); /* not in a timer handler */
}

/* One slow call of a 20 ms timer swallows several periods. SKIP serves the current
 * period once and waits for the next grid point. COALESCE first makes one catch-up
 * call for all missed periods, then serves the current period: two calls back to
 * back, never one per missed period. */
static void run_overrun_case(wf_overrun policy, timer_probe *p)
{
    const uint64_t period = 20000u, stall = 90000u;
    start_timer_ctx();
    p->stall_us = stall;
    wf_timer_config cfg = { .name = "slow", .period_us = period, .overrun = policy, .fn = timer_handler,
                            .instance = p };
    CHECK_ST(wf_timer_init(&p->timer, &g_tctx, &cfg), WF_OK);
    CHECK_ST(wf_timer_start(&p->timer), WF_OK); /* before the context: first deadline is start + period */
    CHECK_ST(wf_context_start(&g_tctx), WF_OK);
    WAIT_FOR(atomic_load(&p->calls) >= 5u, 5000);
    CHECK_ST(wf_timer_stop(&p->timer), WF_OK);
    wf_sleep_us(5000u);
    CHECK(atomic_load(&p->calls) >= 5u);
    CHECK_ST(wf_context_stop(&g_tctx, 1000000u), WF_OK);
}

static void test_timer_skip(void)
{
    run_overrun_case(WF_OVERRUN_SKIP, &g_a);
    uint64_t missed = wf_timer_missed(&g_a.timer);
    CHECK(missed >= 3u);                         /* 90 ms of a 20 ms grid: at least 3 whole periods */
    CHECK(missed <= 12u);                        /* and not many more, even on a loaded host */
    /* call 1 is the late service of the current period; call 2 waits for the next grid point */
    CHECK(g_a.at[1] - g_a.at[0] >= 90000u);
    /* Call 0 served a grid point G at most one period late; call 1 served G + (1 + k) periods
     * with k missed; so call 2 is not before G + (2 + k) periods, which is more than
     * (1 + k) periods after call 0. (How long after call 1 that is depends on where in the
     * period the slow call ended, so that gap is only bounded from above.) */
    CHECK(g_a.at[2] - g_a.at[0] > (g_a.call_missed[1] + 1u) * 20000u);
    /* Upper bound: the next grid point is at most one period after call 1 began, and call 2
     * is served less than (its own missed periods + 1) periods after its grid point; one
     * more period of slack for a loaded host between that computation and the call. */
    CHECK(g_a.at[2] - g_a.at[1] <= (g_a.call_missed[2] + 3u) * 20000u);
    wf_context_stats st;
    wf_context_get_stats(&g_tctx, &st);
    CHECK_EQ(st.timer_overruns, missed);
    /* the handler can see it: the late call accounts for the periods that were dropped */
    CHECK(g_a.call_missed[1] >= 3u);
    CHECK(atomic_load(&g_a.calls) < MAX_CALLS);
    CHECK_EQ(sum_call_missed(&g_a), missed);
}

static void test_timer_coalesce(void)
{
    run_overrun_case(WF_OVERRUN_COALESCE, &g_b);
    uint64_t missed = wf_timer_missed(&g_b.timer);
    CHECK(missed >= 3u);
    CHECK(missed <= 12u);                        /* and not many more, even on a loaded host */
    /* On a loaded host the very first service can itself be a period late. Then call 0 is
     * already a catch-up call (the slow one) and the call for its current period follows it
     * directly, so the calls examined below are one position further on. */
    uint32_t s = (g_b.call_missed[0] > 0u) ? 1u : 0u;
    CHECK(g_b.at[1u + s] - g_b.at[0] >= 90000u);
    CHECK(g_b.at[2u + s] - g_b.at[1u + s] < 10000u); /* catch-up call and current call, back to back (no wait for a grid point) */
    /* and then back to the grid, no further catch-up: the next call is not before the grid
     * point (2 + k) periods after the one call 0 served (same reasoning as in the skip case) */
    CHECK(g_b.at[3u + s] - g_b.at[0] > (g_b.call_missed[1u + s] + 1u) * 20000u);
    wf_context_stats st;
    wf_context_get_stats(&g_tctx, &st);
    CHECK_EQ(st.timer_overruns, missed);
    CHECK(st.max_handler_us >= 90000u);
    /* the catch-up call carries the missed count, the call for the current period none */
    CHECK(g_b.call_missed[1u + s] >= 3u);
    CHECK_EQ(g_b.call_missed[2u + s], 0);
    CHECK(atomic_load(&g_b.calls) < MAX_CALLS);
    CHECK_EQ(sum_call_missed(&g_b), missed);
}

/* ---- requested and effective scheduling ----------------------------------------- */
static _Atomic uint32_t g_sched_ran;

static void sched_probe(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    atomic_fetch_add(&g_sched_ran, 1u);
}

static void test_sched_report(void)
{
    static const int no_such_cpu[1] = { 1000 };
    wf_context_sched s;
    char line[200];
    CHECK_ST(wf_context_get_sched(NULL, &s), WF_INVALID);
    CHECK_ST(wf_context_get_sched(&g_tctx, NULL), WF_INVALID);
    CHECK_EQ(wf_context_sched_str(NULL, line, sizeof(line)), 0);

    /* priority 40, no affinity */
    wf_context_config cfg = { .name = "prio40", .priority = 40, .stack = g_stacks[0],
                              .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_tqueue, .queue_capacity = 8 };
    CHECK_ST(wf_context_init(&g_tctx, &cfg), WF_OK);
    CHECK_ST(wf_context_get_sched(&g_tctx, &s), WF_OK);
    CHECK(!s.started);
    CHECK_EQ(s.requested_priority, 40);
    CHECK_EQ(s.requested_cpus, 0);
    CHECK_EQ(s.priority_result, WF_SCHED_NOT_STARTED);
    CHECK(wf_context_sched_str(&g_tctx, line, sizeof(line)) > 0u);
    CHECK(strstr(line, "not started") != NULL);
    CHECK_ST(wf_context_start(&g_tctx), WF_OK);
    CHECK_ST(wf_context_get_sched(&g_tctx, &s), WF_OK);
    CHECK(s.started);
    CHECK_EQ(s.requested_priority, 40);
    CHECK(s.requested_policy == WF_SCHED_FIFO || s.requested_policy == WF_SCHED_RTOS);
    if (s.priority_result == WF_SCHED_APPLIED) {
        CHECK_EQ(s.effective_policy, s.requested_policy);
        CHECK(s.effective_priority > 0u);
        if (s.effective_policy == WF_SCHED_FIFO) {
            CHECK_EQ(s.effective_priority, 40);
        }
    } else {
        /* the request was not met and the report says so instead of hiding it */
        CHECK(s.priority_result == WF_SCHED_NOT_ENABLED || s.priority_result == WF_SCHED_DENIED ||
              s.priority_result == WF_SCHED_UNSUPPORTED);
        CHECK(s.effective_policy != WF_SCHED_FIFO || s.effective_priority != 40u);
    }
    CHECK_EQ(s.affinity_result, WF_SCHED_APPLIED); /* nothing was asked for */
    CHECK(s.effective_cpus >= 1u);
    size_t n = wf_context_sched_str(&g_tctx, line, sizeof(line));
    CHECK(n > 0u && n == strlen(line));
    CHECK(strncmp(line, "prio40: requested ", 18u) == 0);
    CHECK(strstr(line, " 40, got ") != NULL);
    CHECK(strstr(line, "no affinity requested") != NULL);
    wf_log("sched: %s", line);
    char tiny[12];
    CHECK_EQ(wf_context_sched_str(&g_tctx, tiny, sizeof(tiny)), sizeof(tiny) - 1u); /* truncated, terminated */
    CHECK_EQ(strlen(tiny), sizeof(tiny) - 1u);
    CHECK_ST(wf_context_stop(&g_tctx, 1000000u), WF_OK);
    CHECK_ST(wf_context_get_sched(&g_tctx, &s), WF_OK); /* still readable for the end-of-run report */
    CHECK(s.started);

    /* priority 0 and a CPU that does not exist: the context runs, the report tells */
    wf_context_config odd = cfg;
    odd.name = "cpu1000";
    odd.priority = 0;
    odd.affinity = no_such_cpu;
    odd.affinity_count = 1u;
    atomic_store(&g_sched_ran, 0u);
    CHECK_ST(wf_context_init(&g_tctx, &odd), WF_OK);
    CHECK_ST(wf_context_start(&g_tctx), WF_OK);
    wf_event ev = { .fn = sched_probe };
    CHECK_ST(wf_context_post(&g_tctx, &ev), WF_OK);
    WAIT_FOR(atomic_load(&g_sched_ran) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_sched_ran), 1);
    CHECK_ST(wf_context_get_sched(&g_tctx, &s), WF_OK);
    CHECK_EQ(s.requested_cpus, 1);
    CHECK(s.affinity_result != WF_SCHED_APPLIED && s.affinity_result != WF_SCHED_NOT_STARTED);
    CHECK(s.effective_cpus >= 1u);
    CHECK_EQ(s.requested_priority, 0);
    CHECK_EQ(s.priority_result, WF_SCHED_APPLIED);
    CHECK(s.requested_policy == WF_SCHED_OTHER || s.requested_policy == WF_SCHED_RTOS);
    CHECK(wf_context_sched_str(&g_tctx, line, sizeof(line)) > 0u);
    CHECK(strstr(line, "affinity 1 cpu(s) requested, not applied") != NULL);
    wf_log("sched: %s", line);
    CHECK_ST(wf_context_stop(&g_tctx, 1000000u), WF_OK);
    CHECK(strcmp(wf_sched_policy_str(WF_SCHED_FIFO), "FIFO") == 0);
    CHECK(strcmp(wf_sched_policy_str(WF_SCHED_OTHER), "OTHER") == 0);
    CHECK(strcmp(wf_sched_result_str(WF_SCHED_APPLIED), "applied") == 0);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_ordering);
    RUN(test_many_producers);
    RUN(test_stop_drains);
    RUN(test_timer_periodic);
    RUN(test_timer_skip);
    RUN(test_timer_coalesce);
    RUN(test_sched_report);
    wf_runtime_shutdown();
    return wf_test_finish("test_context");
}
