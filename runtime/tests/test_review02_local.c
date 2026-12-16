/* Regression tests for the findings of docs/review/02-runtime-and-generated-c.md that
 * concern local connections, contexts and timers. Portable: the same source also runs as
 * FreeRTOS tasks on the simulator.
 *
 *   R2  a LOCAL_QUEUE connection whose destination context queue is too small: exact
 *       accounting, nothing stranded (after docs/review/assets/02/t_mq_accounting.c)
 *   R5  stopping a context with messages in flight, then starting it again
 *       (after docs/review/assets/02/t_shutdown.c, cases 3, 4a and 4b)
 *   R6  a timer period close to UINT64_MAX (after t_timer_storm.c, case "big")
 *   R7  keep_latest / drop_oldest with queue_depth 1 while the handler runs: the
 *       documented limit, and depth 2 where the policies hold (after t_depth1.c)
 *
 * WF_REVIEW02_LONG=1 in the environment runs R2 with the reviewer's message count
 * (200000 per producer instead of 20000). */
#include <stdatomic.h>
#include <stdlib.h>

#include "wf_test.h"

TEST_STACK(g_stacks, 5);

static bool long_run(void)
{
    const char *v = getenv("WF_REVIEW02_LONG");
    return v != NULL && v[0] != '\0' && v[0] != '0';
}

/* ---- R2: accounting with an undersized destination queue ----------------------- */
typedef struct {
    uint32_t producer, seq;
    uint64_t check;
    uint8_t pad[40];
} acc_msg;

#define ACC_DEPTH 16u
#define ACC_CTXQ 2u
#define ACC_PRODUCERS 4u

static wf_conn g_acc_conn;
static wf_context g_acc_dst, g_acc_prod[ACC_PRODUCERS];
static wf_event g_acc_dst_queue[ACC_CTXQ], g_acc_prod_queue[ACC_PRODUCERS][2];
static WF_ALIGNAS(16) unsigned char g_acc_pool[WF_POOL_STORAGE_BYTES(sizeof(acc_msg), ACC_DEPTH)];
static uint32_t g_acc_per_producer;
static wf_overflow g_acc_policy;
static _Atomic uint64_t g_acc_delivered, g_acc_bad_content, g_acc_dup_or_reorder;
static _Atomic uint64_t g_acc_loan_ok, g_acc_loan_full, g_acc_loan_dropped, g_acc_loan_other;
static _Atomic uint64_t g_acc_commit_ok, g_acc_commit_full, g_acc_commit_dropped, g_acc_commit_other;
static _Atomic uint32_t g_acc_done;
static uint32_t g_acc_last_seq[ACC_PRODUCERS];   /* touched by the destination context only */
static bool g_acc_have_last[ACC_PRODUCERS];

static uint64_t acc_mix(uint32_t p, uint32_t s) { return (((uint64_t)p << 32) | s) * 0x9E3779B97F4A7C15u + 7u; }

static void acc_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    const acc_msg *x = msg;
    if (x->producer >= ACC_PRODUCERS || x->check != acc_mix(x->producer, x->seq)) {
        atomic_fetch_add(&g_acc_bad_content, 1u);
    } else {
        if (g_acc_have_last[x->producer] && x->seq <= g_acc_last_seq[x->producer]) {
            atomic_fetch_add(&g_acc_dup_or_reorder, 1u);
        }
        g_acc_have_last[x->producer] = true;
        g_acc_last_seq[x->producer] = x->seq;
    }
    atomic_fetch_add(&g_acc_delivered, 1u);
}

static void acc_producer(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    uint32_t id = (uint32_t)arg, refused = 0;
    for (uint32_t s = 0; s < g_acc_per_producer;) {
        void *b = NULL;
        wf_status st = wf_conn_loan(&g_acc_conn, &b);
        if (st == WF_OK) {
            atomic_fetch_add(&g_acc_loan_ok, 1u);
            acc_msg *x = b;
            x->producer = id;
            x->seq = s;
            x->check = acc_mix(id, s);
            st = wf_conn_commit(&g_acc_conn, b);
            if (st == WF_OK) {
                atomic_fetch_add(&g_acc_commit_ok, 1u);
            } else if (st == WF_FULL) {
                atomic_fetch_add(&g_acc_commit_full, 1u);
            } else if (st == WF_DROPPED) {
                atomic_fetch_add(&g_acc_commit_dropped, 1u);
            } else {
                atomic_fetch_add(&g_acc_commit_other, 1u);
            }
            if (st != WF_OK && (++refused % 32u) == 0u) {
                wf_sleep_us(20u); /* let the destination run, also where all threads are SCHED_FIFO */
            }
            s++;
        } else if (st == WF_FULL) {
            atomic_fetch_add(&g_acc_loan_full, 1u);
            wf_sleep_us(50u);
            if (g_acc_policy != WF_OVF_RETURN_FULL) {
                s++; /* nothing evictable right now: this one is given up */
            }
        } else if (st == WF_DROPPED) {
            atomic_fetch_add(&g_acc_loan_dropped, 1u);
            s++;
        } else {
            atomic_fetch_add(&g_acc_loan_other, 1u);
            s++;
        }
    }
    atomic_fetch_add(&g_acc_done, 1u);
}

static void acc_run(wf_overflow policy)
{
    static const char *names[ACC_PRODUCERS] = { "prod0", "prod1", "prod2", "prod3" };
    g_acc_policy = policy;
    g_acc_per_producer = long_run() ? 200000u : 20000u;
    atomic_store(&g_acc_delivered, 0u);
    atomic_store(&g_acc_bad_content, 0u);
    atomic_store(&g_acc_dup_or_reorder, 0u);
    atomic_store(&g_acc_loan_ok, 0u);
    atomic_store(&g_acc_loan_full, 0u);
    atomic_store(&g_acc_loan_dropped, 0u);
    atomic_store(&g_acc_loan_other, 0u);
    atomic_store(&g_acc_commit_ok, 0u);
    atomic_store(&g_acc_commit_full, 0u);
    atomic_store(&g_acc_commit_dropped, 0u);
    atomic_store(&g_acc_commit_other, 0u);
    atomic_store(&g_acc_done, 0u);
    memset(g_acc_have_last, 0, sizeof(g_acc_have_last));

    /* The destination queue holds 2 events; the connection alone may hold 16 messages.
     * Same priority as the producers: on a single-core RTOS a higher one would empty the
     * queue at every post and the refusal would never happen. */
    wf_context_config dcfg = { .name = "acc_dst", .priority = 10, .stack = g_stacks[0],
                               .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_acc_dst_queue,
                               .queue_capacity = ACC_CTXQ };
    CHECK_ST(wf_context_init(&g_acc_dst, &dcfg), WF_OK);
    wf_conn_config k = { .name = "acc", .kind = WF_CONN_LOCAL_QUEUE, .overflow = policy,
                         .msg_bytes = sizeof(acc_msg), .queue_depth = ACC_DEPTH, .pool_storage = g_acc_pool,
                         .pool_storage_bytes = sizeof(g_acc_pool), .dst_ctx = &g_acc_dst,
                         .dst_handler = acc_handler };
    CHECK_ST(wf_conn_init(&g_acc_conn, &k), WF_OK);
    CHECK_ST(wf_context_start(&g_acc_dst), WF_OK);
    for (uint32_t i = 0; i < ACC_PRODUCERS; i++) {
        wf_context_config pcfg = { .name = names[i], .priority = 10, .stack = g_stacks[1u + i],
                                   .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_acc_prod_queue[i],
                                   .queue_capacity = 2 };
        CHECK_ST(wf_context_init(&g_acc_prod[i], &pcfg), WF_OK);
        CHECK_ST(wf_context_start(&g_acc_prod[i]), WF_OK);
        wf_event go = { .fn = acc_producer, .arg = i };
        CHECK_ST(wf_context_post(&g_acc_prod[i], &go), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_acc_done) == ACC_PRODUCERS, 150000);
    CHECK_EQ(atomic_load(&g_acc_done), ACC_PRODUCERS);
    for (uint32_t i = 0; i < ACC_PRODUCERS; i++) {
        CHECK_ST(wf_context_stop(&g_acc_prod[i], 1000000u), WF_OK);
    }

    /* nothing is sent any more: whatever was accepted must be delivered now */
    WAIT_FOR(wf_conn_pending(&g_acc_conn) == 0u, 5000);
    wf_sleep_us(50000u);
    uint32_t pending = wf_conn_pending(&g_acc_conn);
    wf_conn_stats s;
    wf_context_stats cs;
    wf_conn_get_stats(&g_acc_conn, &s);
    wf_context_get_stats(&g_acc_dst, &cs);
    uint64_t ok = atomic_load(&g_acc_commit_ok), del = atomic_load(&g_acc_delivered);
    uint64_t refused_at_commit = atomic_load(&g_acc_commit_full) + atomic_load(&g_acc_commit_dropped);
    uint64_t evicted = s.dropped - atomic_load(&g_acc_loan_dropped) - atomic_load(&g_acc_commit_dropped);
    wf_log("policy %d: commit ok=%llu full=%llu dropped=%llu | delivered=%llu evicted=%llu pending=%u "
           "post_full=%llu",
           (int)policy, (unsigned long long)ok, (unsigned long long)atomic_load(&g_acc_commit_full),
           (unsigned long long)atomic_load(&g_acc_commit_dropped), (unsigned long long)del,
           (unsigned long long)evicted, pending, (unsigned long long)cs.post_full);

    CHECK_EQ(atomic_load(&g_acc_bad_content), 0);
    CHECK_EQ(atomic_load(&g_acc_dup_or_reorder), 0);
    CHECK_EQ(atomic_load(&g_acc_loan_other), 0);
    CHECK_EQ(atomic_load(&g_acc_commit_other), 0);
    CHECK(s.high_water <= ACC_DEPTH);
    CHECK_EQ(pending, 0);                      /* no accepted message is left without a token */
    CHECK_EQ(ok, del + evicted);               /* every accepted message was delivered or evicted */
    CHECK_EQ(s.sent, ok);
    CHECK_EQ(s.delivered, del);
    CHECK_EQ(s.errors, 0);
    CHECK_EQ(s.dropped_at_stop, 0);
    /* every token the context refused cost exactly the message of the commit that was told so */
    CHECK_EQ(cs.post_full, refused_at_commit);
    if (policy == WF_OVF_RETURN_FULL) {
        CHECK_EQ(s.dropped, 0);
        CHECK_EQ(s.full, atomic_load(&g_acc_commit_full) + atomic_load(&g_acc_loan_full));
    }
    CHECK(refused_at_commit > 0u || policy == WF_OVF_KEEP_LATEST); /* the small queue was really hit */

    /* no block leaked: all of them can be loaned again */
    void *held[ACC_DEPTH];
    uint32_t got = 0;
    for (; got < ACC_DEPTH; got++) {
        if (wf_conn_loan(&g_acc_conn, &held[got]) != WF_OK) {
            break;
        }
    }
    CHECK_EQ(got, ACC_DEPTH);
    for (uint32_t i = 0; i < got; i++) {
        CHECK_ST(wf_conn_cancel(&g_acc_conn, held[i]), WF_OK);
    }
    CHECK_ST(wf_context_stop(&g_acc_dst, 1000000u), WF_OK);
}

static void test_r2_return_full(void) { acc_run(WF_OVF_RETURN_FULL); }
static void test_r2_drop_new(void) { acc_run(WF_OVF_DROP_NEW); }
static void test_r2_drop_oldest(void) { acc_run(WF_OVF_DROP_OLDEST); }
static void test_r2_keep_latest(void) { acc_run(WF_OVF_KEEP_LATEST); }

/* ---- shared by R2 (deterministic), R5, R7 --------------------------------------- */
typedef struct {
    uint32_t seq;
    uint32_t pad;
} small_msg;

#define SMALL_DEPTH 8u
static wf_conn g_conn;
static wf_context g_ctx;
static wf_event g_queue[32];
static WF_ALIGNAS(16) unsigned char g_pool[WF_POOL_STORAGE_BYTES(sizeof(small_msg), SMALL_DEPTH)];
static _Atomic uint32_t g_delivered, g_slow_us, g_last_seq, g_stale, g_gate_open, g_in_handler;
static _Atomic uint32_t g_min_seq; /* a delivered seq below this is stale */

static void small_handler(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)arg;
    const small_msg *m = msg;
    if (m->seq < atomic_load(&g_min_seq)) {
        atomic_fetch_add(&g_stale, 1u);
    }
    atomic_store(&g_last_seq, m->seq);
    atomic_fetch_add(&g_delivered, 1u);
    uint32_t slow = atomic_load(&g_slow_us);
    if (slow != 0u) {
        wf_sleep_us(slow);
    }
    atomic_store(&g_in_handler, 1u);
    while (atomic_load(&g_gate_open) == 0u) {
        wf_sleep_us(200u);
    }
}

static void small_setup(wf_overflow ovf, uint32_t depth, uint32_t ctx_queue)
{
    wf_context_config cc = { .name = "small_dst", .priority = 20, .stack = g_stacks[0],
                             .stack_bytes = TEST_STACK_BYTES, .queue_storage = g_queue,
                             .queue_capacity = ctx_queue };
    wf_conn_config k = { .name = "small", .kind = WF_CONN_LOCAL_QUEUE, .overflow = ovf,
                         .msg_bytes = sizeof(small_msg), .queue_depth = depth, .pool_storage = g_pool,
                         .pool_storage_bytes = WF_POOL_STORAGE_BYTES(sizeof(small_msg), depth), .dst_ctx = &g_ctx,
                         .dst_handler = small_handler };
    CHECK_ST(wf_context_init(&g_ctx, &cc), WF_OK);
    CHECK_ST(wf_conn_init(&g_conn, &k), WF_OK);
    atomic_store(&g_delivered, 0u);
    atomic_store(&g_slow_us, 0u);
    atomic_store(&g_last_seq, 0u);
    atomic_store(&g_stale, 0u);
    atomic_store(&g_min_seq, 0u);
    atomic_store(&g_gate_open, 1u);
    atomic_store(&g_in_handler, 0u);
}

static uint32_t loanable(uint32_t depth)
{
    void *h[SMALL_DEPTH];
    uint32_t n = 0;
    for (; n < depth; n++) {
        if (wf_conn_loan(&g_conn, &h[n]) != WF_OK) {
            break;
        }
    }
    for (uint32_t i = 0; i < n; i++) {
        (void)wf_conn_cancel(&g_conn, h[i]);
    }
    return n;
}

/* R2 without threads: the context is not running yet, its queue takes two tokens. The
 * third commit is told WF_FULL, and it is its own message that is discarded. */
static void test_r2_refused_token_is_exact(void)
{
    small_setup(WF_OVF_RETURN_FULL, SMALL_DEPTH, 2);
    small_msg m = { 0u, 0u };
    for (uint32_t i = 0; i < 2u; i++) {
        m.seq = 10u + i;
        CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
    }
    m.seq = 99u;
    CHECK_ST(wf_conn_send(&g_conn, &m), WF_FULL);
    CHECK_ST(wf_conn_send(&g_conn, &m), WF_FULL);
    CHECK_EQ(wf_conn_pending(&g_conn), 2);
    wf_conn_stats s;
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(s.sent, 2);
    CHECK_EQ(s.full, 2);
    CHECK_EQ(s.dropped, 0);
    CHECK_EQ(loanable(SMALL_DEPTH), SMALL_DEPTH - 2u); /* the refused blocks went home */
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    WAIT_FOR(atomic_load(&g_delivered) == 2u, 5000);
    CHECK_EQ(atomic_load(&g_delivered), 2);
    CHECK_EQ(atomic_load(&g_last_seq), 11);             /* the refused 99 never arrives */
    WAIT_FOR(wf_conn_pending(&g_conn) == 0u, 2000);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK_EQ(loanable(SMALL_DEPTH), SMALL_DEPTH);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);

    /* the same with a dropping policy: WF_DROPPED, counted, nothing else touched */
    small_setup(WF_OVF_DROP_OLDEST, SMALL_DEPTH, 2);
    for (uint32_t i = 0; i < 2u; i++) {
        m.seq = 20u + i;
        CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
    }
    m.seq = 98u;
    CHECK_ST(wf_conn_send(&g_conn, &m), WF_DROPPED);
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(s.sent, 2);
    CHECK_EQ(s.dropped, 1);
    CHECK_EQ(wf_conn_pending(&g_conn), 2);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    WAIT_FOR(atomic_load(&g_delivered) == 2u, 5000);
    CHECK_EQ(atomic_load(&g_delivered), 2);
    CHECK_EQ(atomic_load(&g_last_seq), 21);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
}

/* ---- R5: stop with messages in flight, then start again ------------------------- */
static void test_r5_stop_accounts_and_restart_is_clean(void)
{
    small_setup(WF_OVF_RETURN_FULL, SMALL_DEPTH, 32);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    atomic_store(&g_slow_us, 20000u);
    small_msg m = { 0u, 0u };
    uint32_t accepted = 0;
    for (uint32_t i = 0; i < SMALL_DEPTH; i++) {
        m.seq = i;
        if (wf_conn_send(&g_conn, &m) == WF_OK) {
            accepted++;
        }
    }
    CHECK_EQ(accepted, SMALL_DEPTH);
    CHECK_ST(wf_context_stop(&g_ctx, 30000u), WF_OK); /* the drain window ends before the queue does */
    uint32_t got = atomic_load(&g_delivered);
    wf_conn_stats s;
    wf_conn_get_stats(&g_conn, &s);
    wf_log("R5: accepted=%u delivered=%u dropped=%llu dropped_at_stop=%llu pending=%u", accepted, got,
           (unsigned long long)s.dropped, (unsigned long long)s.dropped_at_stop, wf_conn_pending(&g_conn));
    CHECK(got < accepted);                                /* something really was in flight */
    CHECK_EQ(accepted, got + s.dropped);                  /* every abandoned message is counted */
    CHECK_EQ(s.dropped_at_stop, s.dropped);               /* and counted as given up at the stop */
    CHECK_EQ(s.sent, accepted);
    CHECK_EQ(s.delivered, got);
    CHECK_EQ(s.errors, 0);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);                /* nothing waits in a stopped context */
    CHECK_EQ(loanable(SMALL_DEPTH), SMALL_DEPTH);         /* all blocks are back */

    /* a commit while the context is stopped: refused, the block goes home */
    void *loan = NULL;
    CHECK_ST(wf_conn_loan(&g_conn, &loan), WF_OK);
    CHECK_ST(wf_conn_commit(&g_conn, loan), WF_UNAVAILABLE);
    CHECK_EQ(loanable(SMALL_DEPTH), SMALL_DEPTH);

    /* start again: nothing old arrives, the connection has its full capacity */
    atomic_store(&g_slow_us, 0u);
    atomic_store(&g_min_seq, 100u);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    wf_sleep_us(100000u);
    CHECK_EQ(atomic_load(&g_delivered), got);             /* no stale delivery while idle */
    for (uint32_t i = 0; i < SMALL_DEPTH; i++) {
        m.seq = 100u + i;
        CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
    }
    WAIT_FOR(atomic_load(&g_delivered) == got + SMALL_DEPTH, 5000);
    CHECK_EQ(atomic_load(&g_delivered), got + SMALL_DEPTH);
    CHECK_EQ(atomic_load(&g_stale), 0);
    CHECK_EQ(atomic_load(&g_last_seq), 100u + SMALL_DEPTH - 1u);
    WAIT_FOR(wf_conn_pending(&g_conn) == 0u, 2000);
    CHECK_EQ(wf_conn_pending(&g_conn), 0);
    CHECK_EQ(loanable(SMALL_DEPTH), SMALL_DEPTH);
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(s.sent, accepted + SMALL_DEPTH);
    CHECK_EQ(s.sent, s.delivered + s.dropped);

    /* a second stop with an empty queue abandons nothing */
    uint64_t before = s.dropped_at_stop;
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
    wf_conn_get_stats(&g_conn, &s);
    CHECK_EQ(s.dropped_at_stop, before);
}

/* ---- R6: timer period close to UINT64_MAX ---------------------------------------- */
static _Atomic uint32_t g_ticks;
static void on_tick(void *instance, void *msg, uint64_t now_us)
{
    (void)instance;
    (void)msg;
    (void)now_us;
    atomic_fetch_add(&g_ticks, 1u);
}

static void test_r6_huge_timer_period(void)
{
    static wf_timer timer;
    small_setup(WF_OVF_RETURN_FULL, SMALL_DEPTH, 32);
    wf_timer_config cfg = { .name = "big", .period_us = UINT64_MAX - 1000u, .overrun = WF_OVERRUN_SKIP,
                            .fn = on_tick };
    CHECK_ST(wf_timer_init(&timer, &g_ctx, &cfg), WF_INVALID);
    cfg.period_us = UINT64_MAX;
    CHECK_ST(wf_timer_init(&timer, &g_ctx, &cfg), WF_INVALID);
    cfg.period_us = UINT64_MAX / 4u + 1u;
    CHECK_ST(wf_timer_init(&timer, &g_ctx, &cfg), WF_INVALID);
    cfg.period_us = UINT64_MAX / 4u; /* the largest period accepted: about 146000 years */
    CHECK_ST(wf_timer_init(&timer, &g_ctx, &cfg), WF_OK);
    atomic_store(&g_ticks, 0u);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    CHECK_ST(wf_timer_start(&timer), WF_OK);
    wf_sleep_us(100000u);
    CHECK_EQ(atomic_load(&g_ticks), 0); /* it fired about 350000 times in 100 ms before */
    CHECK_EQ(wf_timer_missed(&timer), 0);
    CHECK_ST(wf_timer_stop(&timer), WF_OK);
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
}

/* ---- R7: keep_latest / drop_oldest and the block the handler holds --------------- */
static void depth_case(wf_overflow policy, uint32_t depth)
{
    small_setup(policy, depth, 32);
    atomic_store(&g_gate_open, 0u);
    CHECK_ST(wf_context_start(&g_ctx), WF_OK);
    small_msg m = { 1u, 0u };
    CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
    WAIT_FOR(atomic_load(&g_in_handler) == 1u, 5000);
    CHECK_EQ(atomic_load(&g_in_handler), 1);
    uint32_t newest = depth + 2u;
    wf_conn_stats s;
    if (depth == 1u) {
        /* The only block is in the handler: there is no storage for a second message, and
         * the runtime says so instead of pretending. Nothing is dropped behind the back of
         * the sender: both sends return WF_FULL and are counted. */
        for (uint32_t v = 2u; v <= newest; v++) {
            m.seq = v;
            CHECK_ST(wf_conn_send(&g_conn, &m), WF_FULL);
        }
        wf_conn_get_stats(&g_conn, &s);
        CHECK_EQ(s.sent, 1);
        CHECK_EQ(s.full, 2);
        CHECK_EQ(s.dropped, 0);
        atomic_store(&g_gate_open, 1u);
        WAIT_FOR(wf_conn_pending(&g_conn) == 0u && loanable(1u) == 1u, 5000);
        m.seq = 50u; /* as soon as the handler has returned the next value is taken */
        CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
        WAIT_FOR(atomic_load(&g_last_seq) == 50u, 5000);
        CHECK_EQ(atomic_load(&g_last_seq), 50);
    } else {
        /* One block beyond the one in the handler is enough for both policies to hold:
         * every send is accepted and the newest value is the one delivered next. */
        for (uint32_t v = 2u; v <= newest; v++) {
            m.seq = v;
            CHECK_ST(wf_conn_send(&g_conn, &m), WF_OK);
        }
        wf_conn_get_stats(&g_conn, &s);
        CHECK_EQ(s.sent, newest);
        CHECK_EQ(s.full, 0);
        atomic_store(&g_gate_open, 1u);
        WAIT_FOR(atomic_load(&g_last_seq) == newest && wf_conn_pending(&g_conn) == 0u, 5000);
        CHECK_EQ(atomic_load(&g_last_seq), newest);
        wf_conn_get_stats(&g_conn, &s);
        CHECK_EQ(s.sent, s.delivered + s.dropped);
        if (policy == WF_OVF_KEEP_LATEST) {
            CHECK_EQ(s.delivered, 2); /* message 1 and the newest */
        }
    }
    CHECK_ST(wf_context_stop(&g_ctx, 1000000u), WF_OK);
}

static void test_r7_depth_one_and_two(void)
{
    depth_case(WF_OVF_KEEP_LATEST, 1u);
    depth_case(WF_OVF_DROP_OLDEST, 1u);
    depth_case(WF_OVF_KEEP_LATEST, 2u);
    depth_case(WF_OVF_DROP_OLDEST, 2u);
    depth_case(WF_OVF_KEEP_LATEST, 4u);
    depth_case(WF_OVF_DROP_OLDEST, 4u);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_r2_refused_token_is_exact);
    RUN(test_r2_return_full);
    RUN(test_r2_drop_new);
    RUN(test_r2_drop_oldest);
    RUN(test_r2_keep_latest);
    RUN(test_r5_stop_accounts_and_restart_is_clean);
    RUN(test_r6_huge_timer_period);
    RUN(test_r7_depth_one_and_two);
    wf_runtime_shutdown();
    return wf_test_finish("test_review02_local");
}
