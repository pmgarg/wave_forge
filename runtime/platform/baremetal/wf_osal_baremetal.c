/* OSAL for the bare-metal executive: one core, no operating system, no threads.
 *
 * Execution contexts are cooperative run-to-completion tasks. wf_osal_thread_create()
 * accepts only the context entry point of the core (wf_context.c) and records the context
 * in a static task table sorted by priority; the superloop below calls wf_context_step_()
 * for the highest-priority task with work. Timers are driven by the port's tick counter.
 * Locks are critical sections (interrupt masking on a target, nothing on the host build,
 * which has one thread). Events are flags. Everything is static: nothing allocates.
 *
 * The port layer (time source, interrupt mask, idle, console) is described in wf_bm_port.h.
 * This file is portable C11 and is built for the host (wf_platform_baremetal_sim) and for
 * the target with arm-none-eabi-gcc (no FreeRTOS kernel).
 */
#include <stdatomic.h>
#include <string.h>

#include "wf/wf_osal.h"
#include "wf_bm_port.h"

/* The core's context entry point and step (BAREMETAL hook in runtime/src/wf_context.c). */
extern const wf_osal_thread_fn wf_context_thread_entry_;
int wf_context_step_(void *arg, uint64_t *next_us);

/* ---- task table --------------------------------------------------------------------- */

enum { TASK_FREE = 0, TASK_ACTIVE, TASK_DONE };

typedef struct {
    int state;
    bool on_stack;           /* its step is running (possibly with a nested superloop above it) */
    uint8_t priority;
    uint32_t seq;            /* creation order: ties of priority run in creation order */
    void *ctx;
    uint64_t next_us;        /* earliest deadline reported by its last idle step */
} bm_task;

static bm_task g_tasks[WF_BM_MAX_TASKS];
static uint32_t g_order[WF_BM_MAX_TASKS];   /* indices into g_tasks, highest priority first */
static uint32_t g_order_count;
static uint32_t g_seq;
static uint32_t g_nesting;
static wf_bm_stats g_stats;
static void *g_tls[WF_OSAL_TLS_SLOTS];
static bool g_initialised;

typedef struct {
    uint32_t magic;
    uint32_t index;
    bool joinable;
    uint8_t priority;
    uint32_t affinity_count;
    uint32_t affinity_cpu;
} thread_impl;
#define BM_THREAD_MAGIC 0x57464254u /* "WFBT" */
_Static_assert(sizeof(thread_impl) <= sizeof(wf_osal_thread), "thread storage");

typedef struct {
    uint32_t saved;
    uint32_t held;
} lock_impl;
_Static_assert(sizeof(lock_impl) <= sizeof(wf_osal_lock), "lock storage");

typedef struct {
    volatile uint32_t set;
} event_impl;
_Static_assert(sizeof(event_impl) <= sizeof(wf_osal_event), "event storage");

/* ---- process ------------------------------------------------------------------------ */

wf_status wf_osal_init(void)
{
    if (!g_initialised) {
        wf_bm_port_init();
        g_initialised = true;
    }
    return WF_OK;
}

void wf_osal_shutdown(void) {}

bool wf_osal_termination_requested(void) { return wf_bm_port_termination_requested(); }

/* ---- time: the tick counter of the port ----------------------------------------------- */

static uint64_t ticks_to_ns(uint64_t ticks)
{
    uint64_t hz = wf_bm_port_tick_hz();
    return (ticks / hz) * 1000000000u + ((ticks % hz) * 1000000000u) / hz;
}

uint64_t wf_osal_now_ns(void) { return ticks_to_ns(wf_bm_port_ticks()); }
uint64_t wf_osal_now_us(void) { return wf_osal_now_ns() / 1000u; }
uint32_t wf_osal_time_resolution_ns(void) { return (uint32_t)(1000000000u / wf_bm_port_tick_hz()); }

/* ---- superloop ---------------------------------------------------------------------- */

bool wf_bm_poll(uint64_t *next_us)
{
    uint64_t earliest = WF_OSAL_FOREVER;
    g_stats.passes++;
    for (uint32_t k = 0; k < g_order_count; k++) {
        bm_task *t = &g_tasks[g_order[k]];
        if (t->state != TASK_ACTIVE || t->on_stack) {
            continue;
        }
        uint64_t next = WF_OSAL_FOREVER;
        t->on_stack = true;
        int r = wf_context_step_(t->ctx, &next);
        t->on_stack = false;
        if (r < 0) {
            t->state = TASK_DONE;
            continue;
        }
        /* A step that ran user code (a handler or timer may create or join contexts, which
         * reorders g_order) always returns 1, so the pass ends before g_order is read again. */
        if (r > 0) {
            g_stats.steps++;    /* the highest-priority task with work ran: start again from the top */
            if (next_us != NULL) {
                *next_us = 0u;
            }
            return true;
        }
        t->next_us = next;
        if (next < earliest) {
            earliest = next;
        }
    }
    if (next_us != NULL) {
        *next_us = earliest;
    }
    return false;
}

/* Runs the superloop until done(arg) is true or `until` (absolute us) has passed. Returns
 * done(arg). A termination request does not end a wait early (as on the POSIX platform, the
 * callers poll wf_osal_termination_requested()); it only cuts the current idle short. */
static bool run_until(bool (*done)(void *), void *arg, uint64_t until)
{
    g_nesting++;
    if (g_nesting > g_stats.max_nesting) {
        g_stats.max_nesting = g_nesting;
    }
    bool result = false;
    for (;;) {
        if (done != NULL && done(arg)) {
            result = true;
            break;
        }
        uint64_t now = wf_osal_now_us();
        if (now >= until) {
            break;
        }
        uint64_t next = WF_OSAL_FOREVER;
        if (wf_bm_poll(&next)) {
            continue;
        }
        if (done != NULL && done(arg)) {
            result = true;
            break;
        }
        uint64_t wake = (next < until) ? next : until;
        now = wf_osal_now_us();
        if (wake > now) {
            g_stats.idles++;
            uint64_t hz = wf_bm_port_tick_hz();
            uint64_t span = wake - now;
            if (span > 1000000u) {
                span = 1000000u;    /* idle at most 1 s at a time (no overflow below; the loop goes on) */
            }
            uint64_t ticks = (span * hz + 999999u) / 1000000u;
            wf_bm_port_idle(ticks == 0u ? 1u : ticks);
        }
    }
    g_nesting--;
    return result;
}

void wf_osal_sleep_us(uint64_t us)
{
    uint64_t now = wf_osal_now_us();
    (void)run_until(NULL, NULL, (us > UINT64_MAX - now) ? UINT64_MAX : now + us);
}

void wf_bm_get_stats(wf_bm_stats *out)
{
    if (out == NULL) {
        return;
    }
    *out = g_stats;
    uint32_t live = 0u;
    for (uint32_t k = 0; k < g_order_count; k++) {
        live += (g_tasks[g_order[k]].state == TASK_ACTIVE) ? 1u : 0u;
    }
    out->tasks = live;
}

/* ---- locks: critical sections ------------------------------------------------------- */

wf_status wf_osal_lock_init(wf_osal_lock *lock)
{
    memset(lock, 0, sizeof(*lock));
    return WF_OK;
}

/* FIX-RT R15: depth of nested critical sections and when the outermost one began, to
 * record the longest one (g_stats.max_lock_held_us). Only touched with interrupts masked. */
static uint32_t g_lock_depth;
static uint64_t g_lock_since_us;

void wf_osal_lock_acquire(wf_osal_lock *lock)
{
    lock_impl *l = (lock_impl *)(void *)lock;
    uint32_t saved = wf_bm_port_irq_save();
    l->saved = saved;
    l->held = 1u;
    if (g_lock_depth++ == 0u) {
        g_lock_since_us = wf_osal_now_us();   /* FIX-RT R15 */
    }
}

void wf_osal_lock_release(wf_osal_lock *lock)
{
    lock_impl *l = (lock_impl *)(void *)lock;
    l->held = 0u;
    if (g_lock_depth > 0u && --g_lock_depth == 0u) {   /* FIX-RT R15 */
        const uint64_t held = wf_osal_now_us() - g_lock_since_us;
        if (held > g_stats.max_lock_held_us) {
            g_stats.max_lock_held_us = held;
        }
    }
    wf_bm_port_irq_restore(l->saved);
}

void wf_osal_lock_destroy(wf_osal_lock *lock) { (void)lock; }

/* ---- FIX-RT R15: sleeping mutex: an ownership flag ---------------------------------
 * Tasks are cooperative and run to completion, and nothing that holds the mutex waits, so
 * no task can find it held: it is taken and given back with interrupts enabled in between.
 * Finding it held means it was used from an interrupt handler or re-entered (not allowed);
 * waiting would hang a single core, so it is counted in mutex_reentries instead. */

typedef struct {
    uint32_t held;
} bm_mutex_impl;
_Static_assert(sizeof(bm_mutex_impl) <= sizeof(wf_osal_mutex), "mutex storage");

wf_status wf_osal_mutex_init(wf_osal_mutex *mutex)
{
    memset(mutex, 0, sizeof(*mutex));
    return WF_OK;
}

void wf_osal_mutex_acquire(wf_osal_mutex *mutex)
{
    bm_mutex_impl *m = (bm_mutex_impl *)(void *)mutex;
    uint32_t saved = wf_bm_port_irq_save();
    if (m->held != 0u) {
        g_stats.mutex_reentries++;
    }
    m->held++;
    wf_bm_port_irq_restore(saved);
}

void wf_osal_mutex_release(wf_osal_mutex *mutex)
{
    bm_mutex_impl *m = (bm_mutex_impl *)(void *)mutex;
    uint32_t saved = wf_bm_port_irq_save();
    if (m->held != 0u) {
        m->held--;
    }
    wf_bm_port_irq_restore(saved);
}

void wf_osal_mutex_destroy(wf_osal_mutex *mutex) { (void)mutex; }

/* ---- events: flags ------------------------------------------------------------------ */

wf_status wf_osal_event_init(wf_osal_event *event)
{
    memset(event, 0, sizeof(*event));
    return WF_OK;
}

void wf_osal_event_signal(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    uint32_t saved = wf_bm_port_irq_save();
    e->set = 1u;
    wf_bm_port_irq_restore(saved);
}

static bool event_take(void *arg)
{
    event_impl *e = (event_impl *)arg;
    uint32_t saved = wf_bm_port_irq_save();
    bool got = e->set != 0u;
    e->set = 0u;
    wf_bm_port_irq_restore(saved);
    return got;
}

bool wf_osal_event_wait(wf_osal_event *event, uint64_t timeout_us)
{
    uint64_t now = wf_osal_now_us();
    uint64_t until = (timeout_us == WF_OSAL_FOREVER || timeout_us > UINT64_MAX - now) ? UINT64_MAX : now + timeout_us;
    return run_until(event_take, event, until);
}

void wf_osal_event_destroy(wf_osal_event *event) { (void)event; }

/* ---- tasks -------------------------------------------------------------------------- */

wf_status wf_osal_thread_create(wf_osal_thread *thread, const wf_osal_thread_config *cfg,
                                wf_osal_thread_fn fn, void *arg)
{
    if (thread == NULL || cfg == NULL || arg == NULL) {
        return WF_INVALID;
    }
    if (fn != wf_context_thread_entry_) {
        return WF_INVALID;      /* only execution contexts run here: there are no threads */
    }
    uint32_t index = WF_BM_MAX_TASKS;
    for (uint32_t i = 0; i < WF_BM_MAX_TASKS; i++) {
        if (g_tasks[i].ctx == arg) {
            if (g_tasks[i].state == TASK_ACTIVE || g_tasks[i].on_stack) {
                return WF_STATE;    /* already running */
            }
            index = i;          /* finished but not joined: started again in the same slot */
            break;
        }
    }
    if (index == WF_BM_MAX_TASKS) {
        for (uint32_t i = 0; i < WF_BM_MAX_TASKS; i++) {
            if (g_tasks[i].state == TASK_FREE) {
                index = i;
                break;
            }
        }
    }
    if (index == WF_BM_MAX_TASKS) {
        return WF_EXHAUSTED;
    }
    bm_task *t = &g_tasks[index];
    bool listed = (t->ctx == arg && t->state != TASK_FREE);
    t->ctx = arg;
    t->priority = cfg->priority;
    t->seq = g_seq++;
    t->next_us = 0u;
    t->on_stack = false;
    t->state = TASK_ACTIVE;
    if (!listed) {
        g_order[g_order_count++] = index;
    }
    /* insertion sort: priority descending, then creation order */
    for (uint32_t k = 1; k < g_order_count; k++) {
        uint32_t v = g_order[k];
        uint32_t j = k;
        while (j > 0u) {
            const bm_task *a = &g_tasks[g_order[j - 1u]];
            const bm_task *b = &g_tasks[v];
            if (a->priority > b->priority || (a->priority == b->priority && a->seq < b->seq)) {
                break;
            }
            g_order[j] = g_order[j - 1u];
            j--;
        }
        g_order[j] = v;
    }

    thread_impl *th = (thread_impl *)(void *)thread;
    memset(th, 0, sizeof(*th));
    th->magic = BM_THREAD_MAGIC;
    th->index = index;
    th->joinable = true;
    th->priority = cfg->priority;
    th->affinity_count = (cfg->affinity != NULL) ? cfg->affinity_count : 0u;
    th->affinity_cpu = (th->affinity_count > 0u && cfg->affinity[0] >= 0) ? (uint32_t)cfg->affinity[0] : 0u;
    return WF_OK;
}

static bool task_done(void *arg)
{
    const bm_task *t = (const bm_task *)arg;
    return t->state != TASK_ACTIVE;
}

wf_status wf_osal_thread_join(wf_osal_thread *thread, uint64_t timeout_us)
{
    thread_impl *th = (thread_impl *)(void *)thread;
    if (th->magic != BM_THREAD_MAGIC || !th->joinable) {
        return WF_STATE;
    }
    bm_task *t = &g_tasks[th->index];
    uint64_t now = wf_osal_now_us();
    uint64_t until = (timeout_us == WF_OSAL_FOREVER || timeout_us > UINT64_MAX - now) ? UINT64_MAX : now + timeout_us;
    if (!run_until(task_done, t, until)) {
        return WF_TIMEOUT;      /* still running, or on the stack below the caller */
    }
    /* joined: the slot is free for any context again */
    uint32_t k = 0u;
    while (k < g_order_count && g_order[k] != th->index) {
        k++;
    }
    if (k < g_order_count) {
        memmove(&g_order[k], &g_order[k + 1u], (g_order_count - k - 1u) * sizeof(g_order[0]));
        g_order_count--;
    }
    memset(t, 0, sizeof(*t));   /* state TASK_FREE */
    th->joinable = false;
    return WF_OK;
}

void wf_osal_thread_sched(const wf_osal_thread *thread, wf_context_sched *out)
{
    const thread_impl *th = (const thread_impl *)(const void *)thread;
    /* A cooperative priority scheduler: the priority is applied as the order of the
     * superloop; there is one core, so an affinity to CPU 0 is applied, any other is not. */
    out->requested_policy = WF_SCHED_RTOS;
    out->effective_policy = WF_SCHED_RTOS;
    out->effective_priority = th->priority;
    out->priority_result = WF_SCHED_APPLIED;
    out->effective_cpus = 1u;
    out->affinity_result = (th->affinity_count == 0u || (th->affinity_count == 1u && th->affinity_cpu == 0u))
                               ? WF_SCHED_APPLIED : WF_SCHED_UNSUPPORTED;
}

/* ---- per-task slots: one stack, so plain globals saved and restored by each step ----- */

void *wf_osal_tls_get(unsigned slot) { return (slot < WF_OSAL_TLS_SLOTS) ? g_tls[slot] : NULL; }

void wf_osal_tls_set(unsigned slot, void *value)
{
    if (slot < WF_OSAL_TLS_SLOTS) {
        g_tls[slot] = value;
    }
}

/* ---- console ------------------------------------------------------------------------ */

void wf_osal_console_lock(void) {}
void wf_osal_console_unlock(void) {}
void wf_osal_console_write(const char *buf, size_t len) { wf_bm_port_console_write(buf, len); }

void wf_osal_hostcall_enter(void) {}
void wf_osal_hostcall_exit(void) {}
