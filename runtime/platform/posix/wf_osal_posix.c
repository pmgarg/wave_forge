/* OSAL for POSIX/Linux.
 *
 * Nothing here calls the allocator. What glibc does inside pthread_create
 * (thread descriptor, TLS vector, and the stack when none is supplied) is
 * outside the runtime's control; it happens once per context at start-up. */
#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#include "wf/wf_osal.h"

/* ---- process ------------------------------------------------------------ */

static volatile sig_atomic_t g_terminate;
static volatile sig_atomic_t g_first_ds; /* time of the first signal, tenths of a second */
static int g_initialised;
static struct sigaction g_old_int, g_old_term, g_old_quit;   /* WP-B: SIGQUIT (SCA167, SCA314) */

/* Tenths of a second on the monotonic clock, truncated; only differences are used. */
static sig_atomic_t signal_time_ds(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (sig_atomic_t)(unsigned)(((uint64_t)ts.tv_sec * 10u) + ((uint64_t)ts.tv_nsec / 100000000u));
}

/* The first SIGINT, SIGTERM or SIGQUIT only sets the flag, so that the program can stop in order.
 * (SIGQUIT is the AEP stop signal of SCA 4.1, SCA167 / SCA314: it stops in order like SIGTERM.)
 * A later one that arrives WF_OSAL_FORCE_AFTER_DS or more after the first means the program
 * did not stop: the default action is restored and the signal is raised again, which ends the
 * process. Signals that arrive closer together count as one request (`timeout` and process
 * supervisors often signal the process and its group in the same instant). Only
 * async-signal-safe calls are used here. */
#define WF_OSAL_FORCE_AFTER_DS 10u

static void on_terminate(int sig)
{
    int saved = errno;
    sig_atomic_t now = signal_time_ds();
    if (g_terminate == 0) {
        g_first_ds = now;
        g_terminate = 1;
    } else if ((unsigned)now - (unsigned)g_first_ds >= WF_OSAL_FORCE_AFTER_DS) {
        (void)signal(sig, SIG_DFL);
        (void)raise(sig); /* delivered when this handler returns */
    }
    errno = saved;
}

wf_status wf_osal_init(void)
{
    if (g_initialised) {
        return WF_OK;
    }
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_terminate;
    sigemptyset(&sa.sa_mask);
    sigaddset(&sa.sa_mask, SIGINT);
    sigaddset(&sa.sa_mask, SIGTERM);
    sigaddset(&sa.sa_mask, SIGQUIT);
    sa.sa_flags = SA_RESTART;
    if (sigaction(SIGINT, &sa, &g_old_int) != 0 || sigaction(SIGTERM, &sa, &g_old_term) != 0 ||
        sigaction(SIGQUIT, &sa, &g_old_quit) != 0) {
        return WF_IO;
    }
    g_initialised = 1;
    return WF_OK;
}

void wf_osal_shutdown(void)
{
    if (g_initialised) {
        (void)sigaction(SIGINT, &g_old_int, NULL);
        (void)sigaction(SIGTERM, &g_old_term, NULL);
        (void)sigaction(SIGQUIT, &g_old_quit, NULL);
        g_initialised = 0;
    }
}

bool wf_osal_termination_requested(void) { return g_terminate != 0; }

/* ---- time --------------------------------------------------------------- */

uint64_t wf_osal_now_us(void)
{
    struct timespec ts;
    (void)clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
}

/* WINNF-TIME: terminal time in ns, the same clock as wf_osal_now_us(). */
uint64_t wf_osal_now_ns(void)
{
    struct timespec ts;
    (void)clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
}

uint32_t wf_osal_time_resolution_ns(void)
{
    struct timespec res;
    if (clock_getres(CLOCK_MONOTONIC, &res) != 0 || res.tv_sec != 0 || res.tv_nsec <= 0) {
        return 1000u; /* not stated by the system: assume 1 us */
    }
    return (uint32_t)res.tv_nsec;
}

void wf_osal_sleep_us(uint64_t us)
{
    struct timespec ts = { .tv_sec = (time_t)(us / 1000000u), .tv_nsec = (long)(us % 1000000u) * 1000L };
    while (nanosleep(&ts, &ts) != 0 && errno == EINTR) {
        if (g_terminate != 0) {
            break; /* let the caller notice the signal */
        }
    }
}

/* ---- lock --------------------------------------------------------------- */

typedef struct { pthread_mutex_t mutex; } lock_impl;
_Static_assert(sizeof(lock_impl) <= sizeof(wf_osal_lock), "lock storage");
_Static_assert(_Alignof(lock_impl) <= _Alignof(wf_osal_lock), "lock alignment");

/* FIX-RT R15: shared by the lock and the sleeping mutex. */
static wf_status pi_mutex_init(lock_impl *l)
{
    pthread_mutexattr_t attr;
    if (pthread_mutexattr_init(&attr) != 0) {
        return WF_IO;
    }
    /* Priority inheritance bounds inversion when contexts run with real-time priorities. */
    (void)pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
    int rc = pthread_mutex_init(&l->mutex, &attr);
    (void)pthread_mutexattr_destroy(&attr);
    return (rc == 0) ? WF_OK : WF_IO;
}

wf_status wf_osal_lock_init(wf_osal_lock *lock) { return pi_mutex_init((lock_impl *)(void *)lock); }

void wf_osal_lock_acquire(wf_osal_lock *lock) { (void)pthread_mutex_lock(&((lock_impl *)(void *)lock)->mutex); }
void wf_osal_lock_release(wf_osal_lock *lock) { (void)pthread_mutex_unlock(&((lock_impl *)(void *)lock)->mutex); }
void wf_osal_lock_destroy(wf_osal_lock *lock) { (void)pthread_mutex_destroy(&((lock_impl *)(void *)lock)->mutex); }

/* ---- FIX-RT R15: sleeping mutex ---------------------------------------------
 * The same priority-inheritance pthread mutex: on POSIX the short lock already sleeps. */
_Static_assert(sizeof(lock_impl) <= sizeof(wf_osal_mutex), "mutex storage");
_Static_assert(_Alignof(lock_impl) <= _Alignof(wf_osal_mutex), "mutex alignment");

wf_status wf_osal_mutex_init(wf_osal_mutex *mutex) { return pi_mutex_init((lock_impl *)(void *)mutex); }
void wf_osal_mutex_acquire(wf_osal_mutex *mutex) { (void)pthread_mutex_lock(&((lock_impl *)(void *)mutex)->mutex); }
void wf_osal_mutex_release(wf_osal_mutex *mutex) { (void)pthread_mutex_unlock(&((lock_impl *)(void *)mutex)->mutex); }
void wf_osal_mutex_destroy(wf_osal_mutex *mutex) { (void)pthread_mutex_destroy(&((lock_impl *)(void *)mutex)->mutex); }

/* ---- event -------------------------------------------------------------- */

typedef struct {
    pthread_mutex_t mutex;
    pthread_cond_t cond;
    bool set;
} event_impl;
_Static_assert(sizeof(event_impl) <= sizeof(wf_osal_event), "event storage");
_Static_assert(_Alignof(event_impl) <= _Alignof(wf_osal_event), "event alignment");

wf_status wf_osal_event_init(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    pthread_condattr_t ca;
    if (pthread_condattr_init(&ca) != 0) {
        return WF_IO;
    }
    (void)pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
    int rc = pthread_cond_init(&e->cond, &ca);
    (void)pthread_condattr_destroy(&ca);
    if (rc != 0 || pthread_mutex_init(&e->mutex, NULL) != 0) {
        return WF_IO;
    }
    e->set = false;
    return WF_OK;
}

void wf_osal_event_signal(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    (void)pthread_mutex_lock(&e->mutex);
    e->set = true;
    (void)pthread_cond_signal(&e->cond);
    (void)pthread_mutex_unlock(&e->mutex);
}

bool wf_osal_event_wait(wf_osal_event *event, uint64_t timeout_us)
{
    event_impl *e = (event_impl *)(void *)event;
    struct timespec until;
    if (timeout_us != WF_OSAL_FOREVER) {
        (void)clock_gettime(CLOCK_MONOTONIC, &until);
        uint64_t ns = (uint64_t)until.tv_nsec + (timeout_us % 1000000u) * 1000u;
        until.tv_sec += (time_t)(timeout_us / 1000000u) + (time_t)(ns / 1000000000u);
        until.tv_nsec = (long)(ns % 1000000000u);
    }
    (void)pthread_mutex_lock(&e->mutex);
    while (!e->set) {
        int rc = (timeout_us == WF_OSAL_FOREVER) ? pthread_cond_wait(&e->cond, &e->mutex)
                                                 : pthread_cond_timedwait(&e->cond, &e->mutex, &until);
        if (rc == ETIMEDOUT) {
            break;
        }
    }
    bool got = e->set;
    e->set = false;
    (void)pthread_mutex_unlock(&e->mutex);
    return got;
}

void wf_osal_event_destroy(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    (void)pthread_cond_destroy(&e->cond);
    (void)pthread_mutex_destroy(&e->mutex);
}

/* ---- threads ------------------------------------------------------------ */

typedef struct {
    pthread_t thread;
    wf_osal_thread_fn fn;
    void *arg;
    wf_osal_event done;
    bool joinable;
    wf_context_sched sched;   /* only the fields the platform knows, see wf_osal_thread_sched */
} thread_impl;
_Static_assert(sizeof(thread_impl) <= sizeof(wf_osal_thread), "thread storage");
_Static_assert(_Alignof(thread_impl) <= _Alignof(wf_osal_thread), "thread alignment");

#define WF_POSIX_DEFAULT_STACK 262144u   /* sanitizer builds only, see wf_osal_thread_create */
#if defined(__SANITIZE_ADDRESS__) || defined(__SANITIZE_THREAD__)
#define WF_POSIX_SANITIZED 1
#elif defined(__has_feature)
#if __has_feature(address_sanitizer) || __has_feature(thread_sanitizer)
#define WF_POSIX_SANITIZED 1
#endif
#endif
#ifndef WF_POSIX_SANITIZED
#define WF_POSIX_SANITIZED 0
#endif

static void *thread_entry(void *arg)
{
    thread_impl *t = (thread_impl *)arg;
    t->fn(t->arg);
    wf_osal_event_signal(&t->done);
    return NULL;
}

static bool env_enabled(const char *name)
{
    const char *v = getenv(name);
    return v != NULL && v[0] != '\0' && v[0] != '0';
}

wf_status wf_osal_thread_create(wf_osal_thread *thread, const wf_osal_thread_config *cfg, wf_osal_thread_fn fn,
                                void *arg)
{
    if (thread == NULL || cfg == NULL || fn == NULL) {
        return WF_INVALID;
    }
    thread_impl *t = (thread_impl *)(void *)thread;
    memset(t, 0, sizeof(*t));
    t->fn = fn;
    t->arg = arg;
    if (wf_osal_event_init(&t->done) != WF_OK) {
        return WF_IO;
    }
    pthread_attr_t attr;
    if (pthread_attr_init(&attr) != 0) {
        return WF_IO;
    }
    long min_stack = sysconf(_SC_THREAD_STACK_MIN);
    if (min_stack < 16384) {
        min_stack = 16384;
    }
    /* Room for the dispatch loop, libc and a signal frame on top of the model's figure. */
    size_t floor_bytes = (size_t)min_stack + 49152u;
    bool own_stack = false;
    if (cfg->stack != NULL && cfg->stack_bytes >= floor_bytes) {
        /* Caller-provided static stack: page-align inside the storage. */
        long page = sysconf(_SC_PAGESIZE);
        uintptr_t mask = (uintptr_t)((page > 0) ? page : 4096) - 1u;
        uintptr_t lo = ((uintptr_t)cfg->stack + mask) & ~mask;
        uintptr_t hi = ((uintptr_t)cfg->stack + cfg->stack_bytes) & ~mask;
        if (hi > lo && (size_t)(hi - lo) >= (size_t)min_stack &&
            pthread_attr_setstack(&attr, (void *)lo, (size_t)(hi - lo)) == 0) {
            own_stack = true;
        }
    }
    if (!own_stack) {
        /* The C library maps the stack. Its size is the model's stack_bytes (R11 of review 02),
         * raised to the same floor as a static stack, so that a context that needs more than
         * the model declares fails here as it would on a target. Sanitizer builds keep the
         * generous default: their instrumentation multiplies stack use. A size the library
         * refuses falls back to its default. */
        size_t want = (cfg->stack_bytes > floor_bytes) ? (size_t)cfg->stack_bytes : floor_bytes;
#if WF_POSIX_SANITIZED
        want = (want > WF_POSIX_DEFAULT_STACK) ? want : WF_POSIX_DEFAULT_STACK;
#endif
        long page = sysconf(_SC_PAGESIZE);
        size_t page_bytes = (size_t)((page > 0) ? page : 4096);
        want = (want + page_bytes - 1u) / page_bytes * page_bytes;
        (void)pthread_attr_setstacksize(&attr, want);
    }
    int rc = pthread_create(&t->thread, &attr, thread_entry, t);
    (void)pthread_attr_destroy(&attr);
    if (rc != 0) {
        wf_osal_event_destroy(&t->done);
        return (rc == EAGAIN) ? WF_EXHAUSTED : WF_IO;
    }
    t->joinable = true;

    if (cfg->name != NULL) {
        char name[16];
        size_t n = strlen(cfg->name);
        if (n > sizeof(name) - 1u) {
            n = sizeof(name) - 1u;
        }
        memcpy(name, cfg->name, n);
        name[n] = '\0';
        (void)pthread_setname_np(t->thread, name);
    }
    /* Affinity and priority are applied when the OS allows it. A request that cannot be
     * met does not stop the thread; what happened is recorded for wf_context_get_sched. */
    cpu_set_t now_set;
    t->sched.affinity_result = WF_SCHED_APPLIED;
    if (cfg->affinity != NULL && cfg->affinity_count > 0u) {
        cpu_set_t set;
        CPU_ZERO(&set);
        for (uint32_t i = 0; i < cfg->affinity_count; i++) {
            if (cfg->affinity[i] >= 0 && cfg->affinity[i] < CPU_SETSIZE) {
                CPU_SET((size_t)cfg->affinity[i], &set);
            }
        }
        int arc = pthread_setaffinity_np(t->thread, sizeof(set), &set);
        if (arc != 0) {
            t->sched.affinity_result = (arc == EPERM) ? WF_SCHED_DENIED : WF_SCHED_UNSUPPORTED;
        } else if (pthread_getaffinity_np(t->thread, sizeof(now_set), &now_set) == 0) {
            for (uint32_t i = 0; i < cfg->affinity_count; i++) {
                if (cfg->affinity[i] < 0 || cfg->affinity[i] >= CPU_SETSIZE ||
                    !CPU_ISSET((size_t)cfg->affinity[i], &now_set)) {
                    t->sched.affinity_result = WF_SCHED_PARTIAL; /* a requested CPU does not exist here */
                }
            }
        }
    }
    if (pthread_getaffinity_np(t->thread, sizeof(now_set), &now_set) == 0) {
        int n = CPU_COUNT(&now_set);
        t->sched.effective_cpus = (n > 0) ? (uint32_t)n : 0u;
    }
    /* Real-time scheduling needs privileges, so it is opt-in: WF_RT_SCHED=1 maps
     * model priority 1..99 onto SCHED_FIFO 1..99. Priority 0 stays SCHED_OTHER. */
    t->sched.requested_policy = (cfg->priority > 0u) ? WF_SCHED_FIFO : WF_SCHED_OTHER;
    t->sched.priority_result = WF_SCHED_APPLIED;
    if (cfg->priority > 0u) {
        if (!env_enabled("WF_RT_SCHED")) {
            t->sched.priority_result = WF_SCHED_NOT_ENABLED;
        } else {
            struct sched_param sp;
            memset(&sp, 0, sizeof(sp));
            int lo = sched_get_priority_min(SCHED_FIFO);
            int hi = sched_get_priority_max(SCHED_FIFO);
            int p = (int)cfg->priority;
            sp.sched_priority = (p < lo) ? lo : (p > hi) ? hi : p;
            int src = pthread_setschedparam(t->thread, SCHED_FIFO, &sp);
            if (src != 0) {
                t->sched.priority_result = (src == EPERM) ? WF_SCHED_DENIED : WF_SCHED_UNSUPPORTED;
            }
        }
    }
    struct sched_param got;
    int policy = SCHED_OTHER;
    memset(&got, 0, sizeof(got));
    if (pthread_getschedparam(t->thread, &policy, &got) == 0) {
        t->sched.effective_policy = (policy == SCHED_FIFO) ? WF_SCHED_FIFO
                                    : (policy == SCHED_RR) ? WF_SCHED_RR : WF_SCHED_OTHER;
        t->sched.effective_priority = (got.sched_priority > 0) ? (uint32_t)got.sched_priority : 0u;
    }
    return WF_OK;
}

void wf_osal_thread_sched(const wf_osal_thread *thread, wf_context_sched *out)
{
    const thread_impl *t = (const thread_impl *)(const void *)thread;
    out->requested_policy = t->sched.requested_policy;
    out->effective_policy = t->sched.effective_policy;
    out->effective_priority = t->sched.effective_priority;
    out->priority_result = t->sched.priority_result;
    out->effective_cpus = t->sched.effective_cpus;
    out->affinity_result = t->sched.affinity_result;
}

wf_status wf_osal_thread_join(wf_osal_thread *thread, uint64_t timeout_us)
{
    thread_impl *t = (thread_impl *)(void *)thread;
    if (!t->joinable) {
        return WF_STATE;
    }
    uint64_t start = wf_osal_now_us();
    for (;;) {
        uint64_t elapsed = wf_osal_now_us() - start;
        if (wf_osal_event_wait(&t->done, (timeout_us == WF_OSAL_FOREVER) ? WF_OSAL_FOREVER
                                             : (elapsed < timeout_us) ? timeout_us - elapsed : 0u)) {
            break;
        }
        if (timeout_us != WF_OSAL_FOREVER && wf_osal_now_us() - start >= timeout_us) {
            return WF_TIMEOUT;
        }
    }
    (void)pthread_join(t->thread, NULL);
    t->joinable = false;
    wf_osal_event_destroy(&t->done);
    return WF_OK;
}

/* ---- per-thread slots ----------------------------------------------------- */

static _Thread_local void *g_tls[WF_OSAL_TLS_SLOTS];

void *wf_osal_tls_get(unsigned slot) { return (slot < WF_OSAL_TLS_SLOTS) ? g_tls[slot] : NULL; }

void wf_osal_tls_set(unsigned slot, void *value)
{
    if (slot < WF_OSAL_TLS_SLOTS) {
        g_tls[slot] = value;
    }
}

/* ---- console ------------------------------------------------------------ */

static pthread_mutex_t g_console = PTHREAD_MUTEX_INITIALIZER;

void wf_osal_console_lock(void) { (void)pthread_mutex_lock(&g_console); }
void wf_osal_console_unlock(void) { (void)pthread_mutex_unlock(&g_console); }

void wf_osal_console_write(const char *buf, size_t len)
{
    while (len > 0u) {
        ssize_t n = write(STDOUT_FILENO, buf, len);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            return;
        }
        buf += n;
        len -= (size_t)n;
    }
}

void wf_osal_hostcall_enter(void) {}
void wf_osal_hostcall_exit(void) {}
