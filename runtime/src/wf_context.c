/* Execution contexts and timers.
 *
 * One thread/task per context runs: due timers first, then a bounded batch of
 * queued events, then it sleeps until the next timer deadline or a post. The
 * event queue is a ring in caller-provided storage guarded by a short lock, so
 * any thread may post without blocking. */
#include <stdio.h>

#include "wf_internal.h"
#include "wf_time_internal.h"   /* WINNF-TIME2: message stamps */

#define WF_CONTEXT_MAGIC 0x57464358u /* "WFCX" */
#define WF_TIMER_MAGIC 0x5746544Du   /* "WFTM" */

#define WF_EVENT_BATCH 8u            /* events dispatched between two timer checks */
#define WF_FLUSH_RETRY_US 500u       /* retry interval for unsent REMOTE messages */
#define WF_JOIN_GRACE_US 2000000u    /* extra wait for the thread to exit after the drain window */
#define WF_TIMER_PERIOD_MAX_US (UINT64_MAX / 4u) /* keeps `now + period` far from wrapping */

enum { CTX_INIT = 0, CTX_RUNNING, CTX_STOPPING, CTX_STOPPED };

struct wf_context_impl;

typedef struct wf_timer_impl {
    uint32_t magic;
    bool active;                  /* guarded by the context lock */
    wf_timer_config cfg;
    struct wf_context_impl *ctx;
    struct wf_timer_impl *next;
    uint64_t deadline;            /* absolute, monotonic; guarded by the context lock */
    _Atomic uint64_t missed;
    bool absolute;                /* WINNF-TIME: armed by wf_timer_start_at, not yet fired (context lock) */
} wf_timer_impl;

typedef struct wf_context_impl {
    uint32_t magic;
    _Atomic int state;
    wf_context_config cfg;
    wf_osal_lock lock;
    wf_osal_event wake;
    wf_osal_thread thread;
    uint32_t head, count;         /* event ring (guarded by lock) */
    bool waiting;                 /* the thread is about to sleep or sleeping (guarded by lock) */
    _Atomic uint64_t stop_deadline;
    wf_timer_impl *timers;        /* append-only list (guarded by lock) */
    struct wf_conn_impl *flush_list; /* touched only by the context thread */
    uint64_t call_missed;         /* missed periods of the timer call in progress (context thread only) */
    uint64_t msg_tag;             /* WINNF-TIME2: tag of the message being handled, 0 none (context thread only) */
    bool ever_started;           /* the thread storage holds scheduling results */
    uint32_t stack_storage;      /* SCA-LAST: bytes of the static stack storage (cfg.stack), 0: none */
    _Atomic uint64_t dispatched, posted, post_full, timer_fired, timer_overruns, max_handler_us;
    _Atomic uint32_t queue_high_water;
} wf_context_impl;

WF_STATIC_ASSERT_FITS(wf_context_impl, wf_context);
WF_STATIC_ASSERT_FITS(wf_timer_impl, wf_timer);

static inline wf_context_impl *cimpl(wf_context *ctx) { return (wf_context_impl *)(void *)ctx; }
static inline wf_timer_impl *timpl(wf_timer *t) { return (wf_timer_impl *)(void *)t; }

static void note_handler_time(wf_context_impl *c, uint64_t t0, uint64_t t1)
{
    uint64_t d = t1 - t0;
    if (d > atomic_load_explicit(&c->max_handler_us, memory_order_relaxed)) {
        atomic_store_explicit(&c->max_handler_us, d, memory_order_relaxed); /* single writer */
    }
}

/* Fires every due timer once (twice for a coalesced catch-up) and returns the
 * earliest next deadline, or WF_OSAL_FOREVER when no timer is active. */
static uint64_t run_timers(wf_context_impl *c)
{
    uint64_t earliest = WF_OSAL_FOREVER;
    wf_osal_lock_acquire(&c->lock);
    for (wf_timer_impl *t = c->timers; t != NULL; t = t->next) {
        if (!t->active) {
            continue;
        }
        uint64_t now = wf_osal_now_us();
        if (now >= t->deadline) {
            uint64_t period = t->cfg.period_us;
            uint64_t missed = 0u;
            t->absolute = false;
            if (t->cfg.oneshot) {
                t->active = false;                           /* WINNF-TIME: fires once, never "missed" */
            } else {
                missed = (now - t->deadline) / period;       /* whole periods that passed unserved */
                t->deadline += (missed + 1u) * period;       /* stays on the original grid */
            }
            wf_handler_fn fn = t->cfg.fn;
            void *instance = t->cfg.instance;
            unsigned calls = 1u;
            if (missed > 0u) {
                atomic_fetch_add_explicit(&t->missed, missed, memory_order_relaxed);
                atomic_fetch_add_explicit(&c->timer_overruns, missed, memory_order_relaxed);
                if (t->cfg.overrun == WF_OVERRUN_COALESCE) {
                    calls = 2u; /* one catch-up call for all missed periods, then the current one */
                }
            }
            wf_osal_lock_release(&c->lock);
            for (unsigned i = 0; i < calls; i++) {
                /* skip: the one call accounts for the dropped periods. coalesce: the
                 * catch-up call does, the call for the current period is on time. */
                c->call_missed = (i == 0u) ? missed : 0u;
                uint64_t t0 = wf_osal_now_us();
                fn(instance, NULL, t0);
                note_handler_time(c, t0, wf_osal_now_us());
                atomic_fetch_add_explicit(&c->timer_fired, 1u, memory_order_relaxed);
            }
            c->call_missed = 0u;
            wf_osal_lock_acquire(&c->lock);
        }
        if (t->active && t->deadline < earliest) {
            earliest = t->deadline;
        }
    }
    wf_osal_lock_release(&c->lock);
    return earliest;
}

static bool pop_event(wf_context_impl *c, wf_event *ev)
{
    bool got = false;
    wf_osal_lock_acquire(&c->lock);
    if (c->count > 0u) {
        *ev = c->cfg.queue_storage[c->head];
        c->head = (c->head + 1u == c->cfg.queue_capacity) ? 0u : c->head + 1u;
        c->count--;
        got = true;
    }
    wf_osal_lock_release(&c->lock);
    return got;
}

static void context_main(void *arg)
{
    wf_context_impl *c = (wf_context_impl *)arg;
    wf_osal_tls_set(WF_OSAL_TLS_CONTEXT, c);
    wf_osal_tls_set(WF_OSAL_TLS_STRICT, c->cfg.strict_heap ? (void *)c : NULL);

    for (;;) {
        uint64_t next = WF_OSAL_FOREVER;
        if (atomic_load_explicit(&c->state, memory_order_acquire) == CTX_RUNNING) {
            next = run_timers(c);
        }
        if (c->flush_list != NULL) {
            wf_conn_ctx_flush_all_(&c->flush_list, false);
        }

        unsigned handled = 0u;
        bool expired = false;
        wf_event ev;
        while (handled < WF_EVENT_BATCH) {
            if (atomic_load_explicit(&c->state, memory_order_acquire) == CTX_STOPPING &&
                wf_osal_now_us() >= atomic_load_explicit(&c->stop_deadline, memory_order_relaxed)) {
                expired = true;
                break;
            }
            if (!pop_event(c, &ev)) {
                break;
            }
            uint64_t t0 = wf_osal_now_us();
            if (ev.fn != NULL) {
                ev.fn(ev.instance, ev.msg, ev.arg);
            }
            note_handler_time(c, t0, wf_osal_now_us());
            if (ev.msg_pool != NULL && ev.msg != NULL) {
                (void)wf_pool_release(ev.msg_pool, ev.msg);
            }
            atomic_fetch_add_explicit(&c->dispatched, 1u, memory_order_relaxed);
            handled++;
        }
        if (expired) {
            break;
        }
        if (handled == WF_EVENT_BATCH) {
            continue; /* more may be queued; look at the timers first */
        }
        if (atomic_load_explicit(&c->state, memory_order_acquire) == CTX_STOPPING) {
            break; /* queue drained */
        }

        wf_osal_lock_acquire(&c->lock);
        bool empty = (c->count == 0u);
        if (empty) {
            c->waiting = true;
        }
        wf_osal_lock_release(&c->lock);
        if (!empty) {
            continue;
        }
        uint64_t timeout = WF_OSAL_FOREVER;
        uint64_t now = wf_osal_now_us();
        if (c->flush_list != NULL && next > now && next - now > WF_FLUSH_RETRY_US) {
            /* unsent REMOTE messages (possibly committed by the handlers that just ran) */
            next = now + WF_FLUSH_RETRY_US;
        }
        if (next != WF_OSAL_FOREVER) {
            if (next <= now) {
                continue;
            }
            timeout = next - now;
        }
        (void)wf_osal_event_wait(&c->wake, timeout);
    }

    /* Whatever the drain window left behind is discarded; loaned blocks go home. A
     * service token of a connection or ingress stands for one message waiting there:
     * that message is given up with it, returned to its pool and counted as dropped, so
     * nothing stays behind in the queue of a context that is no longer running. */
    wf_event ev;
    while (pop_event(c, &ev)) {
        if (ev.fn == wf_mq_service_ && ev.instance != NULL) {
            wf_mq_abandon_token_((wf_mq *)ev.instance);
        }
        if (ev.msg_pool != NULL && ev.msg != NULL) {
            (void)wf_pool_release(ev.msg_pool, ev.msg);
        }
    }
    if (c->flush_list != NULL) {
        wf_conn_ctx_flush_all_(&c->flush_list, true);
    }
    wf_osal_tls_set(WF_OSAL_TLS_STRICT, NULL);
    wf_osal_tls_set(WF_OSAL_TLS_CONTEXT, NULL);
}

/* ---- BAREMETAL hook: run-to-completion step ---------------------------------
 * A platform without threads (runtime/platform/baremetal) never runs context_main.
 * wf_osal_thread_create of that platform accepts only this entry point and keeps the
 * context as a cooperative task; its superloop calls wf_context_step_() instead. One
 * step does what one pass of context_main does up to its wait, and never blocks:
 * due timers, unsent REMOTE messages, then at most WF_EVENT_BATCH queued events.
 * Returns 1 when it ran something or more is queued, 0 when it is idle until
 * *next_us (absolute; WF_OSAL_FOREVER: no deadline), -1 once the context has stopped
 * (the queue is discarded exactly as at the end of context_main). Unused elsewhere. */
const wf_osal_thread_fn wf_context_thread_entry_ = context_main;

int wf_context_step_(void *arg, uint64_t *next_us);
int wf_context_step_(void *arg, uint64_t *next_us)
{
    wf_context_impl *c = (wf_context_impl *)arg;
    void *prev_ctx = wf_osal_tls_get(WF_OSAL_TLS_CONTEXT);
    void *prev_strict = wf_osal_tls_get(WF_OSAL_TLS_STRICT);
    wf_osal_tls_set(WF_OSAL_TLS_CONTEXT, c);
    wf_osal_tls_set(WF_OSAL_TLS_STRICT, c->cfg.strict_heap ? (void *)c : NULL);

    int result = 0;
    uint64_t next = WF_OSAL_FOREVER;
    uint64_t fired0 = atomic_load_explicit(&c->timer_fired, memory_order_relaxed);
    if (atomic_load_explicit(&c->state, memory_order_acquire) == CTX_RUNNING) {
        next = run_timers(c);
    }
    if (atomic_load_explicit(&c->timer_fired, memory_order_relaxed) != fired0) {
        result = 1;
    }
    if (c->flush_list != NULL) {
        wf_conn_ctx_flush_all_(&c->flush_list, false);
    }
    unsigned handled = 0u;
    bool expired = false;
    wf_event ev;
    while (handled < WF_EVENT_BATCH) {
        if (atomic_load_explicit(&c->state, memory_order_acquire) == CTX_STOPPING &&
            wf_osal_now_us() >= atomic_load_explicit(&c->stop_deadline, memory_order_relaxed)) {
            expired = true;
            break;
        }
        if (!pop_event(c, &ev)) {
            break;
        }
        uint64_t t0 = wf_osal_now_us();
        if (ev.fn != NULL) {
            ev.fn(ev.instance, ev.msg, ev.arg);
        }
        note_handler_time(c, t0, wf_osal_now_us());
        if (ev.msg_pool != NULL && ev.msg != NULL) {
            (void)wf_pool_release(ev.msg_pool, ev.msg);
        }
        atomic_fetch_add_explicit(&c->dispatched, 1u, memory_order_relaxed);
        handled++;
    }
    if (handled > 0u) {
        result = 1;
    }
    wf_osal_lock_acquire(&c->lock);
    bool empty = (c->count == 0u);
    wf_osal_lock_release(&c->lock);
    bool stopping = atomic_load_explicit(&c->state, memory_order_acquire) == CTX_STOPPING;
    if (expired || (stopping && empty)) {
        while (pop_event(c, &ev)) {     /* as at the end of context_main */
            if (ev.fn == wf_mq_service_ && ev.instance != NULL) {
                wf_mq_abandon_token_((wf_mq *)ev.instance);
            }
            if (ev.msg_pool != NULL && ev.msg != NULL) {
                (void)wf_pool_release(ev.msg_pool, ev.msg);
            }
        }
        if (c->flush_list != NULL) {
            wf_conn_ctx_flush_all_(&c->flush_list, true);
        }
        result = -1;
    } else if (!empty) {
        result = 1;
    } else if (result == 0) {
        uint64_t now = wf_osal_now_us();
        if (c->flush_list != NULL && (next == WF_OSAL_FOREVER || (next > now && next - now > WF_FLUSH_RETRY_US))) {
            next = now + WF_FLUSH_RETRY_US;
        }
        if (next != WF_OSAL_FOREVER && next <= now) {
            result = 1;
        }
    }
    *next_us = next;
    wf_osal_tls_set(WF_OSAL_TLS_STRICT, prev_strict);
    wf_osal_tls_set(WF_OSAL_TLS_CONTEXT, prev_ctx);
    return result;
}
/* ---- end BAREMETAL hook ---- */

wf_status wf_context_init(wf_context *ctx, const wf_context_config *cfg)
{
    if (ctx == NULL || cfg == NULL || cfg->queue_storage == NULL || cfg->queue_capacity == 0u ||
        cfg->priority > 99u || (cfg->affinity_count > 0u && cfg->affinity == NULL)) {
        return WF_INVALID;
    }
    wf_context_impl *c = cimpl(ctx);
    memset(c, 0, sizeof(*c));
    c->cfg = *cfg;
    if (c->cfg.name == NULL) {
        c->cfg.name = "wf";
    }
    c->stack_storage = (cfg->stack != NULL) ? cfg->stack_bytes : 0u;   /* SCA-LAST */
    wf_status st = wf_osal_lock_init(&c->lock);
    if (st != WF_OK) {
        return st;
    }
    st = wf_osal_event_init(&c->wake);
    if (st != WF_OK) {
        wf_osal_lock_destroy(&c->lock);
        return st;
    }
    atomic_init(&c->state, CTX_INIT);
    atomic_init(&c->stop_deadline, 0u);
    atomic_init(&c->dispatched, 0u);
    atomic_init(&c->posted, 0u);
    atomic_init(&c->post_full, 0u);
    atomic_init(&c->timer_fired, 0u);
    atomic_init(&c->timer_overruns, 0u);
    atomic_init(&c->max_handler_us, 0u);
    atomic_init(&c->queue_high_water, 0u);
    c->magic = WF_CONTEXT_MAGIC;
    return WF_OK;
}

wf_status wf_context_start(wf_context *ctx)
{
    if (ctx == NULL || cimpl(ctx)->magic != WF_CONTEXT_MAGIC) {
        return WF_INVALID;
    }
    wf_context_impl *c = cimpl(ctx);
    int state = atomic_load_explicit(&c->state, memory_order_acquire);
    if (state != CTX_INIT && state != CTX_STOPPED) {
        return WF_STATE;
    }
    /* Timers started before the context get their first deadline one period from now. */
    wf_osal_lock_acquire(&c->lock);
    uint64_t now = wf_osal_now_us();
    for (wf_timer_impl *t = c->timers; t != NULL; t = t->next) {
        if (!t->absolute) { /* WINNF-TIME: wf_timer_start_at keeps its absolute deadline */
            t->deadline = now + t->cfg.period_us;
        }
    }
    c->waiting = false;
    wf_osal_lock_release(&c->lock);

    atomic_store_explicit(&c->state, CTX_RUNNING, memory_order_release);
    wf_osal_thread_config tc = {
        .name = c->cfg.name,
        .priority = c->cfg.priority,
        .stack = c->cfg.stack,
        .stack_bytes = c->cfg.stack_bytes,
        .affinity = c->cfg.affinity,
        .affinity_count = c->cfg.affinity_count,
    };
    wf_status st = wf_osal_thread_create(&c->thread, &tc, context_main, c);
    if (st != WF_OK) {
        atomic_store_explicit(&c->state, state, memory_order_release);
    } else {
        c->ever_started = true;
    }
    return st;
}

uint64_t wf_timer_call_missed(void)
{
    const wf_context_impl *c = (const wf_context_impl *)wf_osal_tls_get(WF_OSAL_TLS_CONTEXT);
    return (c != NULL) ? c->call_missed : 0u;
}

/* WINNF-TIME2: the send stamp of the message whose handler runs (wf_time_msg_stamp). */
void wf_context_set_msg_tag_(uint64_t tag)
{
    wf_context_impl *c = (wf_context_impl *)wf_osal_tls_get(WF_OSAL_TLS_CONTEXT);
    if (c != NULL) {
        c->msg_tag = tag;
    }
}

uint64_t wf_context_msg_tag_(void)
{
    const wf_context_impl *c = (const wf_context_impl *)wf_osal_tls_get(WF_OSAL_TLS_CONTEXT);
    return (c != NULL) ? c->msg_tag : 0u;
}

/* ---- requested and effective scheduling ----------------------------------- */

wf_status wf_context_get_sched(const wf_context *ctx, wf_context_sched *out)
{
    if (out == NULL) {
        return WF_INVALID;
    }
    memset(out, 0, sizeof(*out));
    const wf_context_impl *c = (const wf_context_impl *)(const void *)ctx;
    if (ctx == NULL || c->magic != WF_CONTEXT_MAGIC) {
        return WF_INVALID;
    }
    out->requested_priority = c->cfg.priority;
    out->requested_stack_bytes = c->cfg.stack_bytes;   /* SCA-LAST */
    out->requested_cpus = (c->cfg.affinity != NULL) ? c->cfg.affinity_count : 0u;
    if (!c->ever_started) {
        out->priority_result = WF_SCHED_NOT_STARTED;
        out->affinity_result = WF_SCHED_NOT_STARTED;
        return WF_OK;
    }
    out->started = true;
    wf_osal_thread_sched(&c->thread, out);
    return WF_OK;
}

/* SCA-LAST: STACK_SIZE / PRIORITY before the thread exists. Called by the thread that starts the
 * contexts (the application factory's create), before wf_context_start. */
wf_status wf_context_exec_check_(const wf_context *ctx, uint32_t stack_bytes, uint32_t priority)
{
    const wf_context_impl *c = (const wf_context_impl *)(const void *)ctx;
    if (ctx == NULL || c->magic != WF_CONTEXT_MAGIC || priority > WF_CONTEXT_PRIORITY_MAX ||
        stack_bytes < WF_CONTEXT_STACK_MIN || stack_bytes > WF_CONTEXT_STACK_MAX) {
        return WF_INVALID;
    }
    if (c->ever_started || atomic_load_explicit(&c->state, memory_order_acquire) != CTX_INIT) {
        return WF_STATE;
    }
    if (c->stack_storage != 0u && stack_bytes > c->stack_storage) {
        return WF_TOO_SMALL;   /* static storage is sized at generation: no heap to grow it */
    }
    return WF_OK;
}

const char *wf_context_name(const wf_context *ctx)
{
    const wf_context_impl *c = (const wf_context_impl *)(const void *)ctx;
    return (ctx != NULL && c->magic == WF_CONTEXT_MAGIC) ? c->cfg.name : NULL;
}

wf_status wf_context_set_exec(wf_context *ctx, uint32_t stack_bytes, uint32_t priority)
{
    wf_status st = wf_context_exec_check_(ctx, stack_bytes, priority);
    if (st != WF_OK) {
        return st;
    }
    wf_context_impl *c = cimpl(ctx);
    c->cfg.stack_bytes = stack_bytes;
    c->cfg.priority = (uint8_t)priority;
    return WF_OK;
}

const char *wf_sched_policy_str(wf_sched_policy policy)
{
    switch (policy) {
    case WF_SCHED_OTHER: return "OTHER";
    case WF_SCHED_FIFO: return "FIFO";
    case WF_SCHED_RR: return "RR";
    case WF_SCHED_RTOS: return "RTOS";
    default: return "?";
    }
}

const char *wf_sched_result_str(wf_sched_result result)
{
    switch (result) {
    case WF_SCHED_APPLIED: return "applied";
    case WF_SCHED_NOT_ENABLED: return "WF_RT_SCHED not set";
    case WF_SCHED_DENIED: return "not permitted";
    case WF_SCHED_UNSUPPORTED: return "not possible on this target";
    case WF_SCHED_PARTIAL: return "only some of the CPUs exist";
    case WF_SCHED_NOT_STARTED: return "not started";
    default: return "?";
    }
}

size_t wf_context_sched_str(const wf_context *ctx, char *buf, size_t cap)
{
    wf_context_sched s;
    if (buf == NULL || cap == 0u || wf_context_get_sched(ctx, &s) != WF_OK) {
        return 0u;
    }
    const wf_context_impl *c = (const wf_context_impl *)(const void *)ctx;
    int n;
    if (!s.started) {
        n = snprintf(buf, cap, "%s: requested priority %u, %u cpu(s); not started", c->cfg.name,
                     (unsigned)s.requested_priority, (unsigned)s.requested_cpus);
    } else {
        char prio[64] = "", aff[96];
        if (s.priority_result != WF_SCHED_APPLIED) {
            (void)snprintf(prio, sizeof(prio), " (%s)", wf_sched_result_str(s.priority_result));
        }
        if (s.requested_cpus == 0u) {
            (void)snprintf(aff, sizeof(aff), "no affinity requested");
        } else if (s.affinity_result == WF_SCHED_APPLIED) {
            (void)snprintf(aff, sizeof(aff), "affinity %u cpu(s) requested, applied", (unsigned)s.requested_cpus);
        } else {
            (void)snprintf(aff, sizeof(aff), "affinity %u cpu(s) requested, not applied (%s)",
                           (unsigned)s.requested_cpus, wf_sched_result_str(s.affinity_result));
        }
        n = snprintf(buf, cap, "%s: requested %s %u, got %s %u%s; %s, runs on %u cpu(s)", c->cfg.name,
                     wf_sched_policy_str(s.requested_policy), (unsigned)s.requested_priority,
                     wf_sched_policy_str(s.effective_policy), (unsigned)s.effective_priority, prio, aff,
                     (unsigned)s.effective_cpus);
    }
    if (n < 0) {
        buf[0] = '\0';
        return 0u;
    }
    return ((size_t)n < cap) ? (size_t)n : cap - 1u;
}

wf_status wf_context_post_nowake_(wf_context *ctx, const wf_event *event, bool *wake_out)
{
    *wake_out = false;
    if (ctx == NULL || event == NULL || cimpl(ctx)->magic != WF_CONTEXT_MAGIC) {
        return WF_INVALID;
    }
    wf_context_impl *c = cimpl(ctx);
    wf_status st = WF_OK;
    bool wake = false;
    wf_osal_lock_acquire(&c->lock);
    int state = atomic_load_explicit(&c->state, memory_order_relaxed);
    if (state != CTX_INIT && state != CTX_RUNNING) {
        st = WF_UNAVAILABLE;
    } else if (c->count == c->cfg.queue_capacity) {
        atomic_fetch_add_explicit(&c->post_full, 1u, memory_order_relaxed);
        st = WF_FULL;
    } else {
        uint32_t slot = c->head + c->count;
        if (slot >= c->cfg.queue_capacity) {
            slot -= c->cfg.queue_capacity;
        }
        c->cfg.queue_storage[slot] = *event;
        c->count++;
        if (c->count > atomic_load_explicit(&c->queue_high_water, memory_order_relaxed)) {
            atomic_store_explicit(&c->queue_high_water, c->count, memory_order_relaxed);
        }
        atomic_fetch_add_explicit(&c->posted, 1u, memory_order_relaxed);
        wake = c->waiting;
        c->waiting = false;
    }
    wf_osal_lock_release(&c->lock);
    *wake_out = wake;
    return st;
}

void wf_context_wake_(wf_context *ctx)
{
    wf_osal_event_signal(&cimpl(ctx)->wake);
}

wf_status wf_context_post(wf_context *ctx, const wf_event *event)
{
    bool wake = false;
    wf_status st = wf_context_post_nowake_(ctx, event, &wake);
    if (wake) {
        wf_context_wake_(ctx);
    }
    return st;
}

wf_status wf_context_stop(wf_context *ctx, uint64_t timeout_us)
{
    if (ctx == NULL || cimpl(ctx)->magic != WF_CONTEXT_MAGIC) {
        return WF_INVALID;
    }
    wf_context_impl *c = cimpl(ctx);
    if (wf_context_is_current(ctx)) {
        return WF_STATE; /* a context cannot join itself */
    }
    wf_osal_lock_acquire(&c->lock);
    int state = atomic_load_explicit(&c->state, memory_order_relaxed);
    if (state == CTX_RUNNING) {
        uint64_t now = wf_osal_now_us();
        uint64_t deadline = (timeout_us > UINT64_MAX - now) ? UINT64_MAX : now + timeout_us;
        atomic_store_explicit(&c->stop_deadline, deadline, memory_order_relaxed);
        atomic_store_explicit(&c->state, CTX_STOPPING, memory_order_release);
    }
    wf_osal_lock_release(&c->lock);
    if (state == CTX_INIT || state == CTX_STOPPED) {
        return WF_OK; /* nothing is running */
    }
    wf_osal_event_signal(&c->wake);
    uint64_t wait = (timeout_us > UINT64_MAX - WF_JOIN_GRACE_US) ? UINT64_MAX : timeout_us + WF_JOIN_GRACE_US;
    wf_status st = wf_osal_thread_join(&c->thread, wait);
    if (st == WF_OK) {
        atomic_store_explicit(&c->state, CTX_STOPPED, memory_order_release);
    }
    return st;
}

bool wf_context_is_current(const wf_context *ctx)
{
    return ctx != NULL && wf_osal_tls_get(WF_OSAL_TLS_CONTEXT) == (const void *)ctx;
}

struct wf_conn_impl **wf_context_current_flush_list_(void)
{
    wf_context_impl *c = (wf_context_impl *)wf_osal_tls_get(WF_OSAL_TLS_CONTEXT);
    return (c != NULL) ? &c->flush_list : NULL;
}

void wf_context_get_stats(const wf_context *ctx, wf_context_stats *out)
{
    if (out == NULL) {
        return;
    }
    memset(out, 0, sizeof(*out));
    if (ctx == NULL) {
        return;
    }
    wf_context_impl *c = (wf_context_impl *)(uintptr_t)ctx; /* atomics are loaded, not modified */
    if (c->magic != WF_CONTEXT_MAGIC) {
        return;
    }
    out->dispatched = atomic_load_explicit(&c->dispatched, memory_order_relaxed);
    out->posted = atomic_load_explicit(&c->posted, memory_order_relaxed);
    out->post_full = atomic_load_explicit(&c->post_full, memory_order_relaxed);
    out->timer_fired = atomic_load_explicit(&c->timer_fired, memory_order_relaxed);
    out->timer_overruns = atomic_load_explicit(&c->timer_overruns, memory_order_relaxed);
    out->queue_high_water = atomic_load_explicit(&c->queue_high_water, memory_order_relaxed);
    out->max_handler_us = atomic_load_explicit(&c->max_handler_us, memory_order_relaxed);
}

/* ---- timers ------------------------------------------------------------- */

wf_status wf_timer_init(wf_timer *timer, wf_context *ctx, const wf_timer_config *cfg)
{
    if (timer == NULL || ctx == NULL || cfg == NULL || cfg->fn == NULL || (cfg->period_us == 0u && !cfg->oneshot) ||
        cfg->period_us > WF_TIMER_PERIOD_MAX_US || cimpl(ctx)->magic != WF_CONTEXT_MAGIC ||
        (cfg->overrun != WF_OVERRUN_SKIP && cfg->overrun != WF_OVERRUN_COALESCE)) {
        return WF_INVALID;
    }
    wf_context_impl *c = cimpl(ctx);
    wf_timer_impl *t = timpl(timer);
    wf_osal_lock_acquire(&c->lock);
    bool listed = false;
    wf_timer_impl **link = &c->timers;
    while (*link != NULL) {
        if (*link == t) {
            listed = true; /* re-initialised: keep its place in the list */
        }
        link = &(*link)->next;
    }
    if (!listed) {
        memset(t, 0, sizeof(*t));
        atomic_init(&t->missed, 0u);
        t->ctx = c;
        *link = t;
    }
    t->cfg = *cfg;
    t->active = false;
    t->magic = WF_TIMER_MAGIC;
    wf_osal_lock_release(&c->lock);
    return WF_OK;
}

wf_status wf_timer_start(wf_timer *timer)
{
    if (timer == NULL || timpl(timer)->magic != WF_TIMER_MAGIC) {
        return WF_INVALID;
    }
    wf_timer_impl *t = timpl(timer);
    wf_context_impl *c = t->ctx;
    wf_osal_lock_acquire(&c->lock);
    t->deadline = wf_osal_now_us() + t->cfg.period_us;
    t->absolute = false;
    t->active = true;
    wf_osal_lock_release(&c->lock);
    wf_osal_event_signal(&c->wake); /* the context recomputes its sleep */
    return WF_OK;
}

/* WINNF-TIME: first deadline at an absolute time, converted once to this domain's clock. */
wf_status wf_timer_start_at(wf_timer *timer, const wf_time *first_deadline)
{
    if (timer == NULL || first_deadline == NULL || timpl(timer)->magic != WF_TIMER_MAGIC) {
        return WF_INVALID;
    }
    uint64_t at_us = 0u;
    wf_status st = wf_time_to_monotonic_us_(first_deadline, &at_us);
    if (st != WF_OK) {
        return st;
    }
    wf_timer_impl *t = timpl(timer);
    wf_context_impl *c = t->ctx;
    wf_osal_lock_acquire(&c->lock);
    uint64_t now = wf_osal_now_us();
    if (at_us < now && !t->cfg.oneshot) {
        /* in the past: move along the grid to the last point not after now, so the first
         * call happens at once and counts no missed period */
        at_us += ((now - at_us) / t->cfg.period_us) * t->cfg.period_us;
    }
    t->deadline = at_us;
    t->absolute = true;
    t->active = true;
    wf_osal_lock_release(&c->lock);
    wf_osal_event_signal(&c->wake);
    return WF_OK;
}

wf_status wf_timer_stop(wf_timer *timer)
{
    if (timer == NULL || timpl(timer)->magic != WF_TIMER_MAGIC) {
        return WF_INVALID;
    }
    wf_timer_impl *t = timpl(timer);
    wf_osal_lock_acquire(&t->ctx->lock);
    t->active = false;
    wf_osal_lock_release(&t->ctx->lock);
    return WF_OK;
}

uint64_t wf_timer_missed(const wf_timer *timer)
{
    if (timer == NULL) {
        return 0u;
    }
    wf_timer_impl *t = (wf_timer_impl *)(uintptr_t)timer;
    if (t->magic != WF_TIMER_MAGIC) {
        return 0u;
    }
    return atomic_load_explicit(&t->missed, memory_order_relaxed);
}
