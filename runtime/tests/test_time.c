/* WINNF-TIME: tests of the time service (wf_time_*) and of one-shot / absolute timers.
 * Portable: runs on POSIX and as FreeRTOS tasks on the simulator. */
#include <stdatomic.h>

#include "wf_test.h"

#define NS_PER_S 1000000000LL

TEST_STACK(g_stacks, 3);

/* ---- terminal time ------------------------------------------------------------- */
static void test_terminal_monotonic(void)
{
    wf_time prev, t;
    CHECK_ST(wf_time_now(WF_TB_TERMINAL, &prev), WF_OK);
    CHECK(prev.tb == WF_TB_TERMINAL);
    CHECK((prev.flags & WF_TIME_F_MONOTONIC) != 0u);
    CHECK(prev.uncertainty_ns == wf_time_resolution_ns());
    CHECK(wf_time_resolution_ns() >= 1u);
    int64_t first = prev.ns;
    uint32_t backwards = 0u;
    for (uint32_t i = 0; i < 1000000u; i++) {
        (void)wf_time_now(WF_TB_TERMINAL, &t);
        if (t.ns < prev.ns) {
            backwards++;
        }
        prev = t;
    }
    CHECK_EQ(backwards, 0);
    CHECK(prev.ns > first);
    /* the same clock as wf_now_us() */
    uint64_t us0 = wf_now_us();
    CHECK_ST(wf_time_now(WF_TB_MONOTONIC, &t), WF_OK);
    uint64_t us1 = wf_now_us();
    CHECK((uint64_t)t.ns / 1000u + 1u >= us0 && (uint64_t)t.ns / 1000u <= us1 + 1u);
    CHECK_ST(wf_time_rate_uncertainty_ppb(WF_TB_TERMINAL, &(uint32_t){0}), WF_UNAVAILABLE);
}

static void test_invalid_and_unknown(void)
{
    wf_time t;
    CHECK_ST(wf_time_now(4u, &t), WF_INVALID);
    CHECK_ST(wf_time_now(WF_TB_COUNT, &t), WF_INVALID);
    CHECK_ST(wf_time_now(WF_TB_TAI, NULL), WF_INVALID);
    CHECK(strcmp(wf_time_timebase_str(WF_TB_UTC), "utc") == 0);
    CHECK(strcmp(wf_time_timebase_str(WF_TB_SPECIFIC0 + 2u), "specific") == 0);
    CHECK(strcmp(wf_time_timebase_str(WF_TB_XCVR0), "xcvr") == 0);
    CHECK(strcmp(wf_time_timebase_str(7u), "invalid") == 0);
    /* unknown before the first reference */
    CHECK_ST(wf_time_now(WF_TB_TAI, &t), WF_UNAVAILABLE);
    CHECK_EQ(t.uncertainty_ns, WF_TIME_UNCERTAINTY_UNKNOWN);
    CHECK_ST(wf_time_now(WF_TB_UTC, &t), WF_UNAVAILABLE);
    CHECK_ST(wf_time_now(WF_TB_SPECIFIC0, &t), WF_UNAVAILABLE);
    CHECK_ST(wf_time_now(WF_TB_XCVR0 + 1u, &t), WF_UNAVAILABLE);
    wf_time term;
    CHECK_ST(wf_time_now(WF_TB_TERMINAL, &term), WF_OK);
    CHECK_ST(wf_time_convert(&term, WF_TB_TAI, &t), WF_UNAVAILABLE);
    CHECK_EQ(t.uncertainty_ns, WF_TIME_UNCERTAINTY_UNKNOWN);
    wf_time_ref r;
    CHECK_ST(wf_time_last_reference(WF_TB_TAI, &r, NULL), WF_UNAVAILABLE);
    /* terminal and monotonic time are never set; unknown uncertainty is refused */
    wf_time_ref ref = { .value = { .ns = 1, .uncertainty_ns = 10u }, .stamp_terminal_ns = 0 };
    CHECK_ST(wf_time_provide(WF_TB_TERMINAL, &ref, WF_TIME_SOURCE_OPERATOR), WF_INVALID);
    CHECK_ST(wf_time_provide(WF_TB_MONOTONIC, &ref, WF_TIME_SOURCE_OPERATOR), WF_INVALID);
    CHECK_ST(wf_time_provide(5u, &ref, WF_TIME_SOURCE_OPERATOR), WF_INVALID);
    ref.value.uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN;
    CHECK_ST(wf_time_provide(WF_TB_TAI, &ref, WF_TIME_SOURCE_OPERATOR), WF_INVALID);
    wf_time unknown = { .ns = 5, .uncertainty_ns = WF_TIME_UNCERTAINTY_UNKNOWN, .tb = WF_TB_TERMINAL };
    CHECK_ST(wf_time_convert(&unknown, WF_TB_MONOTONIC, &t), WF_UNAVAILABLE);
}

/* ---- conversion with golden vectors -------------------------------------------- */
static _Atomic uint32_t g_notified;
static wf_timebase g_notified_tb;
static uint16_t g_notified_src;
static void on_ref(void *arg, wf_timebase tb, const wf_time_ref *ref, uint16_t source_id)
{
    (void)ref;
    atomic_fetch_add((_Atomic uint32_t *)arg, 1u);
    g_notified_tb = tb;
    g_notified_src = source_id;
}

static void test_convert_golden(void)
{
    const int64_t S0 = 1000 * NS_PER_S;            /* terminal stamp of the first reference */
    const int64_t V0 = 788918400LL * NS_PER_S;     /* TAI value: 2025-01-01 on the 2000 epoch (approx.) */
    CHECK_ST(wf_time_subscribe(on_ref, (void *)&g_notified), WF_OK);
    wf_time_ref r1 = { .value = { .ns = V0, .uncertainty_ns = 100u }, .stamp_terminal_ns = S0 };
    CHECK_ST(wf_time_provide(WF_TB_TAI, &r1, WF_TIME_SOURCE_GNSS), WF_OK);
    CHECK_EQ(atomic_load(&g_notified), 1);
    CHECK_EQ(g_notified_tb, WF_TB_TAI);
    CHECK_EQ(g_notified_src, WF_TIME_SOURCE_GNSS);
    int32_t rate = 99;
    CHECK_ST(wf_time_rate_ppb(WF_TB_TAI, &rate), WF_OK);
    CHECK_EQ(rate, 0);
    /* second reference one terminal second later, TAI advanced 1 s + 50 ns: rate 50 ppb */
    wf_time_ref r2 = { .value = { .ns = V0 + NS_PER_S + 50, .uncertainty_ns = 100u, .flags = WF_TIME_F_RATE_ESTIMATE },
                       .stamp_terminal_ns = S0 + NS_PER_S };
    CHECK_ST(wf_time_provide(WF_TB_TAI, &r2, WF_TIME_SOURCE_GNSS), WF_OK);
    CHECK_ST(wf_time_rate_ppb(WF_TB_TAI, &rate), WF_OK);
    CHECK_EQ(rate, 50);
    CHECK_EQ(atomic_load(&g_notified), 2);

    /* terminal S0 + 3 s -> TAI = V0 + 1 s + 50 + 2 s + 2 s * 50 ppb (= 100 ns) */
    wf_time term = { .ns = S0 + 3 * NS_PER_S, .uncertainty_ns = 0u, .tb = WF_TB_TERMINAL };
    wf_time tai, utc, back;
    CHECK_ST(wf_time_convert(&term, WF_TB_TAI, &tai), WF_OK);
    CHECK_EQ(tai.ns, V0 + 3 * NS_PER_S + 150);
    CHECK_EQ(tai.tb, WF_TB_TAI);
    CHECK((tai.flags & WF_TIME_F_MONOTONIC) == 0u);
    CHECK((tai.flags & WF_TIME_F_RATE_UNKNOWN) != 0u); /* rate uncertainty not stated yet */
    CHECK_EQ(tai.uncertainty_ns, 100u + wf_time_resolution_ns());
    /* UTC = TAI - 37 s by default; TAI <-> UTC is an exact shift */
    CHECK_EQ(wf_time_tai_utc_offset(), 37);
    CHECK_ST(wf_time_convert(&tai, WF_TB_UTC, &utc), WF_OK);
    CHECK_EQ(utc.ns, tai.ns - 37 * NS_PER_S);
    CHECK_EQ(utc.uncertainty_ns, tai.uncertainty_ns);
    /* round trips TAI -> terminal -> TAI and UTC -> terminal -> UTC */
    CHECK_ST(wf_time_convert(&tai, WF_TB_TERMINAL, &back), WF_OK);
    CHECK(back.ns >= term.ns - 1 && back.ns <= term.ns + 1);
    CHECK((back.flags & WF_TIME_F_MONOTONIC) != 0u);
    CHECK_ST(wf_time_convert(&back, WF_TB_TAI, &back), WF_OK); /* out aliases in */
    CHECK(back.ns >= tai.ns - 1 && back.ns <= tai.ns + 1);
    for (int64_t k = -5; k <= 5; k++) { /* both sides of the reference, also far away */
        wf_time u = { .ns = utc.ns + k * 1000 * NS_PER_S + k * 7, .uncertainty_ns = 0u, .tb = WF_TB_UTC };
        wf_time m, u2;
        CHECK_ST(wf_time_convert(&u, WF_TB_MONOTONIC, &m), WF_OK);
        CHECK_ST(wf_time_convert(&m, WF_TB_UTC, &u2), WF_OK);
        CHECK(u2.ns >= u.ns - 1 && u2.ns <= u.ns + 1);
    }
    /* a reference given in UTC sets the same joint system time */
    wf_time_ref ru = { .value = { .ns = V0 - 37 * NS_PER_S, .uncertainty_ns = 20u }, .stamp_terminal_ns = S0 };
    CHECK_ST(wf_time_provide(WF_TB_UTC, &ru, WF_TIME_SOURCE_NETWORK), WF_OK);
    wf_time_ref last;
    uint16_t src = 0u;
    CHECK_ST(wf_time_last_reference(WF_TB_TAI, &last, &src), WF_OK);
    CHECK_EQ(last.value.ns, V0);
    CHECK_EQ(last.stamp_terminal_ns, S0);
    CHECK_EQ(src, WF_TIME_SOURCE_NETWORK);
    CHECK_ST(wf_time_last_reference(WF_TB_UTC, &last, NULL), WF_OK);
    CHECK_EQ(last.value.ns, V0 - 37 * NS_PER_S);
    /* a leap second: UTC moves, TAI does not */
    CHECK_ST(wf_time_set_tai_utc_offset(38), WF_OK);
    wf_time term0 = { .ns = S0, .uncertainty_ns = 0u, .tb = WF_TB_TERMINAL };
    CHECK_ST(wf_time_convert(&term0, WF_TB_TAI, &tai), WF_OK);
    CHECK_ST(wf_time_convert(&term0, WF_TB_UTC, &utc), WF_OK);
    CHECK_EQ(tai.ns, V0);
    CHECK_EQ(utc.ns, V0 - 38 * NS_PER_S);
    CHECK_ST(wf_time_set_tai_utc_offset(37), WF_OK);
    CHECK_ST(wf_time_unsubscribe(on_ref, (void *)&g_notified), WF_OK);
    CHECK_ST(wf_time_unsubscribe(on_ref, (void *)&g_notified), WF_INVALID);
    CHECK_ST(wf_time_provide(WF_TB_TAI, &r1, WF_TIME_SOURCE_GNSS), WF_OK);
    CHECK_EQ(atomic_load(&g_notified), 3); /* not called after unsubscribe */
    CHECK_ST(wf_time_forget(WF_TB_UTC), WF_OK);
    CHECK_ST(wf_time_now(WF_TB_TAI, &tai), WF_UNAVAILABLE);
    CHECK_ST(wf_time_forget(WF_TB_TERMINAL), WF_INVALID);
}

/* ---- uncertainty growth -------------------------------------------------------- */
static void test_uncertainty_growth(void)
{
    const int64_t S0 = 50 * NS_PER_S;
    wf_time_ref r = { .value = { .ns = 7 * NS_PER_S, .uncertainty_ns = 100u }, .stamp_terminal_ns = S0 };
    CHECK_ST(wf_time_provide(WF_TB_SPECIFIC0, &r, WF_TIME_SOURCE_APP0), WF_OK);
    CHECK_ST(wf_time_set_rate_uncertainty_ppb(1000u), WF_OK);
    uint32_t ppb = 0u;
    CHECK_ST(wf_time_rate_uncertainty_ppb(WF_TB_SPECIFIC0, &ppb), WF_OK);
    CHECK_EQ(ppb, 1000u);
    const uint32_t res = wf_time_resolution_ns();
    for (int64_t s = 0; s <= 4; s++) {
        wf_time term = { .ns = S0 + s * NS_PER_S, .uncertainty_ns = 0u, .tb = WF_TB_TERMINAL };
        wf_time v;
        CHECK_ST(wf_time_convert(&term, WF_TB_SPECIFIC0, &v), WF_OK);
        CHECK_EQ(v.ns, 7 * NS_PER_S + s * NS_PER_S);
        CHECK_EQ(v.uncertainty_ns, 100 + res + s * 1000); /* base + ppb x elapsed */
        CHECK((v.flags & WF_TIME_F_RATE_UNKNOWN) == 0u);
    }
    /* the input's uncertainty adds up */
    wf_time term = { .ns = S0 - 2 * NS_PER_S, .uncertainty_ns = 30u, .tb = WF_TB_TERMINAL };
    wf_time v;
    CHECK_ST(wf_time_convert(&term, WF_TB_SPECIFIC0, &v), WF_OK);
    CHECK_EQ(v.uncertainty_ns, 30 + 100 + res + 2000);
    /* saturation: 10^7 s later the bound (10 s) no longer fits */
    term.ns = S0 + 10000000 * NS_PER_S;
    CHECK_ST(wf_time_convert(&term, WF_TB_SPECIFIC0, &v), WF_OK);
    CHECK_EQ(v.uncertainty_ns, WF_TIME_UNCERTAINTY_BEYOND);
    CHECK_ST(wf_time_set_rate_uncertainty_ppb(WF_TIME_RATE_UNKNOWN), WF_OK);
    CHECK_ST(wf_time_rate_uncertainty_ppb(WF_TB_SPECIFIC0, &ppb), WF_UNAVAILABLE);
    CHECK_EQ(ppb, WF_TIME_RATE_UNKNOWN);
}

/* ---- specific time set, then read advances ------------------------------------- */
static void test_specific_time(void)
{
    wf_time now;
    CHECK_ST(wf_time_now(WF_TB_TERMINAL, &now), WF_OK);
    wf_time_ref r = { .value = { .ns = 5 * NS_PER_S, .uncertainty_ns = 0u }, .stamp_terminal_ns = now.ns };
    const wf_timebase tb = (wf_timebase)(WF_TB_SPECIFIC0 + 3u);
    CHECK_ST(wf_time_provide(tb, &r, WF_TIME_SOURCE_APP0), WF_OK);
    wf_sleep_us(20000u);
    wf_time a, b;
    CHECK_ST(wf_time_now(tb, &a), WF_OK);
    CHECK(a.ns >= 5 * NS_PER_S + 20000000LL);
    CHECK(a.ns < 5 * NS_PER_S + 20 * NS_PER_S);
    wf_sleep_us(5000u);
    CHECK_ST(wf_time_now(tb, &b), WF_OK);
    CHECK(b.ns > a.ns);
    /* a transceiver time works the same way */
    CHECK_ST(wf_time_provide(WF_TB_XCVR0, &r, WF_TIME_SOURCE_APP0), WF_OK);
    CHECK_ST(wf_time_now(WF_TB_XCVR0, &a), WF_OK);
    CHECK(a.ns >= 5 * NS_PER_S);
    CHECK_ST(wf_time_forget(tb), WF_OK);
    CHECK_ST(wf_time_forget(WF_TB_XCVR0), WF_OK);
}

/* ---- seqlock: one writer against readers ---------------------------------------- */
#define SEQ_WRITES 20000u
#define SEQ_STAMP0 (1000 * NS_PER_S)
static wf_context g_seq_ctx[3];
static wf_event g_seq_q[3][4];
static _Atomic uint32_t g_seq_done, g_seq_torn, g_seq_reads;
static _Atomic int g_seq_stop;

static void seq_writer(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    for (uint32_t i = 1; i <= SEQ_WRITES; i++) {
        /* every reference satisfies value = 3 * unc and stamp = SEQ_STAMP0 + unc */
        wf_time_ref r = { .value = { .ns = 3 * (int64_t)i, .uncertainty_ns = i }, .stamp_terminal_ns = SEQ_STAMP0 + i };
        (void)wf_time_provide((wf_timebase)(WF_TB_SPECIFIC0 + 9u), &r, (uint16_t)(i & 0xFFFFu));
    }
    atomic_store(&g_seq_stop, 1);
    atomic_fetch_add(&g_seq_done, 1u);
}

static void seq_reader(void *instance, void *msg, uint64_t arg)
{
    (void)instance;
    (void)msg;
    (void)arg;
    uint32_t reads = 0u;
    while (atomic_load(&g_seq_stop) == 0 || reads < 1000u) {
        wf_time_ref r;
        uint16_t src = 0u;
        if (wf_time_last_reference((wf_timebase)(WF_TB_SPECIFIC0 + 9u), &r, &src) == WF_OK) {
            int64_t u = (int64_t)r.value.uncertainty_ns;
            if (r.value.ns != 3 * u || r.stamp_terminal_ns != SEQ_STAMP0 + u || src != (uint16_t)(u & 0xFFFF)) {
                atomic_fetch_add(&g_seq_torn, 1u);
            }
        }
        reads++;
    }
    atomic_fetch_add(&g_seq_reads, reads);
    atomic_fetch_add(&g_seq_done, 1u);
}

static void test_seqlock(void)
{
    const char *names[3] = { "tw", "tr1", "tr2" };
    for (uint32_t i = 0; i < 3u; i++) {
        wf_context_config cfg = { .name = names[i], .priority = 10, .stack = g_stacks[i], .stack_bytes = TEST_STACK_BYTES,
                                  .queue_storage = g_seq_q[i], .queue_capacity = 4 };
        CHECK_ST(wf_context_init(&g_seq_ctx[i], &cfg), WF_OK);
        CHECK_ST(wf_context_start(&g_seq_ctx[i]), WF_OK);
    }
    wf_event r = { .fn = seq_reader };
    wf_event w = { .fn = seq_writer };
    CHECK_ST(wf_context_post(&g_seq_ctx[1], &r), WF_OK);
    CHECK_ST(wf_context_post(&g_seq_ctx[2], &r), WF_OK);
    CHECK_ST(wf_context_post(&g_seq_ctx[0], &w), WF_OK);
    WAIT_FOR(atomic_load(&g_seq_done) == 3u, 60000);
    CHECK_EQ(atomic_load(&g_seq_done), 3);
    CHECK_EQ(atomic_load(&g_seq_torn), 0);
    CHECK(atomic_load(&g_seq_reads) >= 2000u);
    wf_log("seqlock: %u writes, %u reads, %u torn", SEQ_WRITES, atomic_load(&g_seq_reads), atomic_load(&g_seq_torn));
    for (uint32_t i = 0; i < 3u; i++) {
        CHECK_ST(wf_context_stop(&g_seq_ctx[i], 1000000u), WF_OK);
    }
    CHECK_ST(wf_time_forget((wf_timebase)(WF_TB_SPECIFIC0 + 9u)), WF_OK);
}

/* ---- one-shot and absolute timers ----------------------------------------------- */
#define MAX_CALLS 16u
typedef struct {
    wf_timer timer;
    _Atomic uint32_t calls;
    uint64_t at[MAX_CALLS];
    uint64_t missed_in_call[MAX_CALLS];
} probe;

static wf_context g_tctx;
static wf_event g_tqueue[8];
static probe g_p1, g_p2, g_p3;

static void probe_fn(void *instance, void *msg, uint64_t now_us)
{
    probe *p = instance;
    (void)msg;
    uint32_t n = atomic_load(&p->calls);
    if (n < MAX_CALLS) {
        p->at[n] = now_us;
        p->missed_in_call[n] = wf_timer_call_missed();
    }
    atomic_store(&p->calls, n + 1u);
}

static wf_time terminal_in_us(int64_t delta_us)
{
    wf_time t;
    (void)wf_time_now(WF_TB_TERMINAL, &t);
    t.ns += delta_us * 1000;
    return t;
}

static void test_timers(void)
{
    wf_context_config cfg = { .name = "ttimers", .priority = 40, .stack = g_stacks[0], .stack_bytes = TEST_STACK_BYTES,
                              .queue_storage = g_tqueue, .queue_capacity = 8 };
    CHECK_ST(wf_context_init(&g_tctx, &cfg), WF_OK);
    memset(&g_p1, 0, sizeof(g_p1));
    memset(&g_p2, 0, sizeof(g_p2));
    memset(&g_p3, 0, sizeof(g_p3));

    /* the periodic path still refuses period 0 */
    wf_timer_config bad = { .name = "bad", .period_us = 0u, .fn = probe_fn, .instance = &g_p1 };
    CHECK_ST(wf_timer_init(&g_p1.timer, &g_tctx, &bad), WF_INVALID);
    wf_timer_config one = { .name = "one", .period_us = 0u, .fn = probe_fn, .instance = &g_p1, .oneshot = true };
    CHECK_ST(wf_timer_init(&g_p1.timer, &g_tctx, &one), WF_OK);
    wf_timer_config one2 = { .name = "one2", .period_us = 10000u, .fn = probe_fn, .instance = &g_p2, .oneshot = true };
    CHECK_ST(wf_timer_init(&g_p2.timer, &g_tctx, &one2), WF_OK);
    wf_timer_config per = { .name = "per", .period_us = 50000u, .overrun = WF_OVERRUN_SKIP, .fn = probe_fn,
                            .instance = &g_p3 };
    CHECK_ST(wf_timer_init(&g_p3.timer, &g_tctx, &per), WF_OK);
    CHECK_ST(wf_timer_start_at(NULL, NULL), WF_INVALID);
    wf_time unknown_tai = { .ns = 1, .uncertainty_ns = 0u, .tb = WF_TB_TAI };
    CHECK_ST(wf_timer_start_at(&g_p1.timer, &unknown_tai), WF_UNAVAILABLE);

    /* armed before the context starts: the absolute deadline is kept */
    wf_time at = terminal_in_us(40000);
    uint64_t at_us = (uint64_t)at.ns / 1000u;
    CHECK_ST(wf_timer_start_at(&g_p1.timer, &at), WF_OK);
    CHECK_ST(wf_context_start(&g_tctx), WF_OK);
    WAIT_FOR(atomic_load(&g_p1.calls) >= 1u, 2000);
    wf_sleep_us(60000u);
    CHECK_EQ(atomic_load(&g_p1.calls), 1); /* once */
    CHECK(g_p1.at[0] >= at_us);            /* never early */
    CHECK_EQ(wf_timer_missed(&g_p1.timer), 0);
    wf_log("one-shot at +40 ms fired %lld us late", (long long)(g_p1.at[0] - at_us));

    /* wf_timer_start on a one-shot: once, period_us after the start */
    uint64_t t0 = wf_now_us();
    CHECK_ST(wf_timer_start(&g_p2.timer), WF_OK);
    WAIT_FOR(atomic_load(&g_p2.calls) >= 1u, 2000);
    wf_sleep_us(50000u);
    CHECK_EQ(atomic_load(&g_p2.calls), 1);
    CHECK(g_p2.at[0] >= t0 + 10000u);

    /* in the past: fires at once, missed 0 */
    wf_time past = terminal_in_us(-1000000);
    t0 = wf_now_us();
    CHECK_ST(wf_timer_start_at(&g_p1.timer, &past), WF_OK);
    WAIT_FOR(atomic_load(&g_p1.calls) >= 2u, 2000);
    CHECK_EQ(atomic_load(&g_p1.calls), 2);
    CHECK(g_p1.at[1] - t0 < 500000u);
    CHECK_EQ(g_p1.missed_in_call[1], 0);
    CHECK_EQ(wf_timer_missed(&g_p1.timer), 0);

    /* periodic, first deadline in the past: first call at once with missed 0, then on the grid */
    wf_time ppast = terminal_in_us(-120000);
    CHECK_ST(wf_timer_start_at(&g_p3.timer, &ppast), WF_OK);
    WAIT_FOR(atomic_load(&g_p3.calls) >= 3u, 2000);
    CHECK_ST(wf_timer_stop(&g_p3.timer), WF_OK);
    CHECK(atomic_load(&g_p3.calls) >= 3u);
    CHECK_EQ(g_p3.missed_in_call[0], 0);

    /* an absolute deadline given in TAI is converted once when armed */
    wf_time now_term;
    CHECK_ST(wf_time_now(WF_TB_TERMINAL, &now_term), WF_OK);
    wf_time_ref ref = { .value = { .ns = 800000000LL * NS_PER_S, .uncertainty_ns = 50u }, .stamp_terminal_ns = now_term.ns };
    CHECK_ST(wf_time_provide(WF_TB_TAI, &ref, WF_TIME_SOURCE_SIMULATED), WF_OK);
    wf_time tai_at = { .ns = ref.value.ns + 30 * 1000000LL, .uncertainty_ns = 0u, .tb = WF_TB_TAI };
    uint64_t tai_at_us = (uint64_t)(now_term.ns + 30 * 1000000LL) / 1000u;
    CHECK_ST(wf_timer_start_at(&g_p1.timer, &tai_at), WF_OK);
    /* a later jump of TAI does not move the armed timer */
    ref.value.ns += 3600 * NS_PER_S;
    CHECK_ST(wf_time_provide(WF_TB_TAI, &ref, WF_TIME_SOURCE_SIMULATED), WF_OK);
    WAIT_FOR(atomic_load(&g_p1.calls) >= 3u, 2000);
    CHECK_EQ(atomic_load(&g_p1.calls), 3);
    CHECK(g_p1.at[2] >= tai_at_us);
    CHECK(g_p1.at[2] < tai_at_us + 1000000u);
    CHECK_ST(wf_time_forget(WF_TB_TAI), WF_OK);

    /* re-armed from its own handler is allowed; stopped one-shots stay silent */
    wf_time later = terminal_in_us(20000);
    CHECK_ST(wf_timer_start_at(&g_p2.timer, &later), WF_OK);
    CHECK_ST(wf_timer_stop(&g_p2.timer), WF_OK);
    wf_sleep_us(50000u);
    CHECK_EQ(atomic_load(&g_p2.calls), 1);

    wf_context_stats st;
    wf_context_get_stats(&g_tctx, &st);
    CHECK_EQ(st.timer_overruns, wf_timer_missed(&g_p3.timer));
    CHECK_ST(wf_context_stop(&g_tctx, 1000000u), WF_OK);
}

int wf_main(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    CHECK_ST(wf_runtime_init(), WF_OK);
    RUN(test_terminal_monotonic);
    RUN(test_invalid_and_unknown);
    RUN(test_convert_golden);
    RUN(test_uncertainty_growth);
    RUN(test_specific_time);
    RUN(test_seqlock);
    RUN(test_timers);
    wf_runtime_shutdown();
    return wf_test_finish("test_time");
}
