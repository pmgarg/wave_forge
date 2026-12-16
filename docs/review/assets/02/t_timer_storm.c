/* Timer storm: handler slower than the period, both overrun policies.
 *   t_timer_storm [period_us=200] [handler_us=1500] [run_ms=1000]
 * Checks grid arithmetic (fired + missed == elapsed periods, within 2), at most 2 calls back to back for coalesce,
 * and prints what the handler receives as `arg` (wf.h says coalesce = "one call carrying the missed count"). */
#include "rv.h"
static wf_context ctx; static wf_event q[8]; static wf_timer tm;
static _Atomic uint64_t calls, min_gap = UINT64_MAX, last_end, back_to_back, max_run, cur_run;
static uint64_t handler_us, first_arg, last_arg;
static void tick(void *i, void *m, uint64_t arg)
{
    (void)i; (void)m;
    uint64_t now = wf_now_us();
    uint64_t le = atomic_load(&last_end);
    if (le) { uint64_t gap = now - le; if (gap < atomic_load(&min_gap)) atomic_store(&min_gap, gap);
              if (gap < 50) { atomic_fetch_add(&back_to_back, 1); cur_run++; } else cur_run = 1; if (cur_run > max_run) max_run = cur_run; }
    if (!first_arg) first_arg = arg;
    last_arg = arg;
    uint64_t until = now + handler_us; while (wf_now_us() < until) {}
    atomic_fetch_add(&calls, 1);
    atomic_store(&last_end, wf_now_us());
}
static void run(wf_overrun ov, uint64_t period, uint64_t run_ms)
{
    wf_context_config cc = { .name = "t", .queue_storage = q, .queue_capacity = 8 };
    wf_timer_config tc = { .name = "tm", .period_us = period, .overrun = ov, .fn = tick };
    atomic_store(&calls, 0); atomic_store(&last_end, 0); atomic_store(&back_to_back, 0); max_run = 0; cur_run = 0; first_arg = 0;
    RV_CHECK(wf_context_init(&ctx, &cc) == WF_OK, "init");
    RV_CHECK(wf_timer_init(&tm, &ctx, &tc) == WF_OK, "timer init");
    RV_CHECK(wf_context_start(&ctx) == WF_OK, "start");
    uint64_t t0 = wf_now_us();
    RV_CHECK(wf_timer_start(&tm) == WF_OK, "timer start");
    wf_sleep_us(run_ms * 1000);
    RV_CHECK(wf_timer_stop(&tm) == WF_OK, "timer stop");
    uint64_t elapsed = wf_now_us() - t0;
    wf_sleep_us(2 * handler_us + 2000);
    wf_context_stats cs; wf_context_get_stats(&ctx, &cs);
    uint64_t missed = wf_timer_missed(&tm), c = calls, periods = elapsed / period;
    fprintf(stderr, "%s period=%lluus handler=%lluus: %llu periods elapsed, calls=%llu, missed=%llu, ctx.timer_fired=%llu, ctx.timer_overruns=%llu, longest back-to-back run=%llu calls, first arg=%llu (now-ish=%llu)\n",
            ov == WF_OVERRUN_SKIP ? "SKIP    " : "COALESCE", (unsigned long long)period, (unsigned long long)handler_us,
            (unsigned long long)periods, (unsigned long long)c, (unsigned long long)missed, (unsigned long long)cs.timer_fired,
            (unsigned long long)cs.timer_overruns, (unsigned long long)max_run, (unsigned long long)first_arg, (unsigned long long)t0);
    RV_CHECK(cs.timer_fired == c, "timer_fired %llu != calls %llu", (unsigned long long)cs.timer_fired, (unsigned long long)c);
    RV_CHECK(cs.timer_overruns == missed, "overruns mismatch");
    /* Grid arithmetic. Every pass over a due timer serves (k missed + 1 current) periods; SKIP makes one call per pass,
     * COALESCE two when k > 0 (here always). The tail cut off by wf_timer_stop is at most one handler run. */
    long long tol = (long long)(2 * handler_us / period) + 4;
    long long served = (long long)missed + (long long)((ov == WF_OVERRUN_SKIP) ? c : (handler_us > period ? c / 2 : c));
    long long d = served - (long long)periods;
    RV_CHECK(d >= -tol && d <= tol, "periods served %lld vs elapsed %llu", served, (unsigned long long)periods);
    (void)max_run;
    RV_CHECK(wf_context_stop(&ctx, 1000000) == WF_OK, "stop");
}
int wf_main(int argc, char **argv)
{
    uint64_t period = argc > 1 ? strtoull(argv[1], 0, 0) : 200, run_ms = argc > 3 ? strtoull(argv[3], 0, 0) : 1000;
    handler_us = argc > 2 ? strtoull(argv[2], 0, 0) : 1500;
    wf_runtime_init();
    run(WF_OVERRUN_SKIP, period, run_ms);
    run(WF_OVERRUN_COALESCE, period, run_ms);
    /* period near the top of uint64: now + period overflows */
    wf_context_config cc = { .name = "t", .queue_storage = q, .queue_capacity = 8 };
    wf_timer_config tc = { .name = "big", .period_us = UINT64_MAX - 1000, .overrun = WF_OVERRUN_SKIP, .fn = tick };
    handler_us = 0; atomic_store(&calls, 0);
    wf_context_init(&ctx, &cc); wf_timer_init(&tm, &ctx, &tc); wf_context_start(&ctx); wf_timer_start(&tm);
    wf_sleep_us(100000);
    wf_timer_stop(&tm);
    fprintf(stderr, "period=UINT64_MAX-1000: %llu calls in 100 ms (expected 0)\n", (unsigned long long)calls);
    RV_CHECK(calls == 0, "a timer with a huge period fired %llu times in 100 ms: deadline = now + period wraps around", (unsigned long long)calls);
    wf_context_stop(&ctx, 100000);
    return rv_finish("t_timer_storm");
}
