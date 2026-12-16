/* OSAL for FreeRTOS.
 *
 * Tasks are created with xTaskCreateStatic in the stack storage that comes with
 * wf_context_config; events are static binary semaphores; the short lock is a
 * critical section. Nothing here allocates.
 *
 * WF_FREERTOS_POSIX_SIM selects the pieces that only make sense on the POSIX
 * simulator port: the host monotonic clock (shared with Linux processes on the
 * same machine, which the frame timestamps rely on), host console output and
 * termination signals. A target port replaces those three and keeps the rest.
 *
 * Rules the simulator port imposes, and how this file follows them:
 * - a task must not sit in a blocking host call: waits are xSemaphoreTake and
 *   vTaskDelay, never nanosleep or a pthread primitive;
 * - the tick is a signal that can switch tasks at any instruction, so host
 *   calls that take libc locks (console write, shm attach, the port's own
 *   malloc inside task creation) run inside a critical section, which masks it.
 */
#define _GNU_SOURCE
#include <string.h>

#include "FreeRTOS.h"
#include "semphr.h"
#include "task.h"

#include "wf/wf_osal.h"

#ifdef WF_FREERTOS_POSIX_SIM
#include <errno.h>
#include <signal.h>
#include <time.h>
#include <unistd.h>
#endif

#define TICK_US ((uint64_t)1000000u / (uint64_t)configTICK_RATE_HZ)

static bool scheduler_running(void)
{
    return xTaskGetSchedulerState() == taskSCHEDULER_RUNNING;
}

/* ---- process ------------------------------------------------------------ */

#ifdef WF_FREERTOS_POSIX_SIM
static volatile sig_atomic_t g_terminate;
static volatile sig_atomic_t g_first_ds; /* time of the first signal, tenths of a second */

static sig_atomic_t signal_time_ds(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (sig_atomic_t)(unsigned)(((uint64_t)ts.tv_sec * 10u) + ((uint64_t)ts.tv_nsec / 100000000u));
}

/* Same rule as the POSIX layer: the first signal sets the flag; one that arrives a second or
 * more later restores the default action and ends the process. */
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

/* Called from main() before the scheduler starts, and again (harmlessly) from wf_runtime_init. */
wf_status wf_osal_init(void)
{
    static bool installed;
    if (installed) {
        return WF_OK;
    }
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_terminate;
    sigfillset(&sa.sa_mask); /* the tick must not switch tasks inside this handler */
    sa.sa_flags = SA_RESTART;
    if (sigaction(SIGINT, &sa, NULL) != 0 || sigaction(SIGTERM, &sa, NULL) != 0 ||
        sigaction(SIGQUIT, &sa, NULL) != 0) {   /* WP-B: SIGQUIT (SCA167, SCA314) */
        return WF_IO;
    }
    installed = true;
    return WF_OK;
}

bool wf_osal_termination_requested(void) { return g_terminate != 0; }
#else
wf_status wf_osal_init(void) { return WF_OK; }
bool wf_osal_termination_requested(void) { return false; }
#endif

void wf_osal_shutdown(void) {}

/* ---- time --------------------------------------------------------------- */

uint64_t wf_osal_now_us(void)
{
#ifdef WF_FREERTOS_POSIX_SIM
    struct timespec ts;
    (void)clock_gettime(CLOCK_MONOTONIC, &ts); /* vDSO: no system call, no lock */
    return (uint64_t)ts.tv_sec * 1000000u + (uint64_t)ts.tv_nsec / 1000u;
#else
    return (uint64_t)xTaskGetTickCount() * TICK_US;
#endif
}

/* WINNF-TIME: terminal time in ns. The simulator reads the host clock like
 * wf_osal_now_us(); a target counts ticks, so the resolution is one tick. */
uint64_t wf_osal_now_ns(void)
{
#ifdef WF_FREERTOS_POSIX_SIM
    struct timespec ts;
    (void)clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000u + (uint64_t)ts.tv_nsec;
#else
    return (uint64_t)xTaskGetTickCount() * TICK_US * 1000u;
#endif
}

uint32_t wf_osal_time_resolution_ns(void)
{
#ifdef WF_FREERTOS_POSIX_SIM
    struct timespec res;
    if (clock_getres(CLOCK_MONOTONIC, &res) != 0 || res.tv_sec != 0 || res.tv_nsec <= 0) {
        return 1000u;
    }
    return (uint32_t)res.tv_nsec;
#else
    return (uint32_t)(TICK_US * 1000u);
#endif
}

/* Ticks to block for when `us` remain. Half the nominal count, at least one: real
 * ticks may be longer than nominal (simulator), and callers re-read the clock. */
static TickType_t ticks_for(uint64_t us)
{
    uint64_t ticks = us / (2u * TICK_US);
    if (ticks == 0u) {
        ticks = 1u;
    }
    if (ticks >= (uint64_t)portMAX_DELAY) {
        ticks = (uint64_t)portMAX_DELAY - 1u;
    }
    return (TickType_t)ticks;
}

void wf_osal_sleep_us(uint64_t us)
{
    if (!scheduler_running()) {
#ifdef WF_FREERTOS_POSIX_SIM
        struct timespec ts = { .tv_sec = (time_t)(us / 1000000u), .tv_nsec = (long)(us % 1000000u) * 1000L };
        while (nanosleep(&ts, &ts) != 0 && errno == EINTR) {
        }
#endif
        return;
    }
    uint64_t start = wf_osal_now_us();
    for (;;) {
        uint64_t elapsed = wf_osal_now_us() - start;
        if (elapsed >= us) {
            return;
        }
        vTaskDelay(ticks_for(us - elapsed));
    }
}

/* ---- lock: a critical section --------------------------------------------- */

wf_status wf_osal_lock_init(wf_osal_lock *lock)
{
    (void)lock;
    return WF_OK;
}

void wf_osal_lock_acquire(wf_osal_lock *lock)
{
    (void)lock;
    taskENTER_CRITICAL();
}

void wf_osal_lock_release(wf_osal_lock *lock)
{
    (void)lock;
    taskEXIT_CRITICAL();
}

void wf_osal_lock_destroy(wf_osal_lock *lock) { (void)lock; }

/* ---- FIX-RT R15: sleeping mutex: a static mutex semaphore -------------------
 * A FreeRTOS mutex has priority inheritance: a high-priority task that waits lends its
 * priority to the holder. Interrupts and the tick stay enabled while it is held. Before
 * the scheduler runs there is one thread, so the mutex is free and taken without waiting. */

typedef struct {
    StaticSemaphore_t storage;
    SemaphoreHandle_t handle;
} mutex_impl;
_Static_assert(sizeof(mutex_impl) <= sizeof(wf_osal_mutex), "mutex storage");
_Static_assert(_Alignof(mutex_impl) <= _Alignof(wf_osal_mutex), "mutex alignment");

wf_status wf_osal_mutex_init(wf_osal_mutex *mutex)
{
    mutex_impl *m = (mutex_impl *)(void *)mutex;
    m->handle = xSemaphoreCreateMutexStatic(&m->storage);
    return (m->handle != NULL) ? WF_OK : WF_INVALID;
}

void wf_osal_mutex_acquire(wf_osal_mutex *mutex)
{
    mutex_impl *m = (mutex_impl *)(void *)mutex;
    if (!scheduler_running()) {
        (void)xSemaphoreTake(m->handle, 0);
        return;
    }
    while (xSemaphoreTake(m->handle, portMAX_DELAY) != pdTRUE) {
    }
}

void wf_osal_mutex_release(wf_osal_mutex *mutex)
{
    mutex_impl *m = (mutex_impl *)(void *)mutex;
    (void)xSemaphoreGive(m->handle);
}

void wf_osal_mutex_destroy(wf_osal_mutex *mutex)
{
    mutex_impl *m = (mutex_impl *)(void *)mutex;
    if (m->handle != NULL) {
        vSemaphoreDelete(m->handle);
        m->handle = NULL;
    }
}

/* ---- event: a static binary semaphore -------------------------------------- */

typedef struct {
    StaticSemaphore_t storage;
    SemaphoreHandle_t handle;
} event_impl;
_Static_assert(sizeof(event_impl) <= sizeof(wf_osal_event), "event storage");
_Static_assert(_Alignof(event_impl) <= _Alignof(wf_osal_event), "event alignment");

wf_status wf_osal_event_init(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    e->handle = xSemaphoreCreateBinaryStatic(&e->storage);
    return (e->handle != NULL) ? WF_OK : WF_INVALID;
}

void wf_osal_event_signal(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    (void)xSemaphoreGive(e->handle); /* already given: nothing to do, signals do not accumulate */
}

bool wf_osal_event_wait(wf_osal_event *event, uint64_t timeout_us)
{
    event_impl *e = (event_impl *)(void *)event;
    if (!scheduler_running()) {
        return xSemaphoreTake(e->handle, 0) == pdTRUE; /* nothing to block on yet */
    }
    TickType_t ticks = (timeout_us == WF_OSAL_FOREVER) ? portMAX_DELAY : (timeout_us == 0u) ? 0 : ticks_for(timeout_us);
    return xSemaphoreTake(e->handle, ticks) == pdTRUE;
}

void wf_osal_event_destroy(wf_osal_event *event)
{
    event_impl *e = (event_impl *)(void *)event;
    if (e->handle != NULL) {
        vSemaphoreDelete(e->handle);
        e->handle = NULL;
    }
}

/* ---- tasks ------------------------------------------------------------------ */

typedef struct {
    StaticTask_t tcb;
    TaskHandle_t handle;
    wf_osal_thread_fn fn;
    void *arg;
    wf_osal_event done;
    uint32_t task_priority;
    bool affinity_asked;
} thread_impl;
_Static_assert(sizeof(thread_impl) <= sizeof(wf_osal_thread), "thread storage");
_Static_assert(_Alignof(thread_impl) <= _Alignof(wf_osal_thread), "thread alignment");

static void task_entry(void *arg)
{
    thread_impl *t = (thread_impl *)arg;
    t->fn(t->arg);
    wf_osal_event_signal(&t->done);
    for (;;) {
        vTaskSuspend(NULL); /* parked until the joiner deletes this task */
    }
}

/* Model priority 0..99 onto 1..configMAX_PRIORITIES-2: 0 is the idle task's level and
 * the top level is kept for the start-up task that runs wf_main. */
static UBaseType_t map_priority(uint8_t priority)
{
    uint32_t p = (priority > 99u) ? 99u : priority;
    return (UBaseType_t)(1u + (p * (uint32_t)(configMAX_PRIORITIES - 3)) / 99u);
}

wf_status wf_osal_thread_create(wf_osal_thread *thread, const wf_osal_thread_config *cfg, wf_osal_thread_fn fn,
                                void *arg)
{
    if (thread == NULL || cfg == NULL || fn == NULL || cfg->stack == NULL) {
        return WF_INVALID; /* an RTOS task needs its static stack */
    }
    /* align the stack storage for StackType_t */
    uintptr_t lo = ((uintptr_t)cfg->stack + sizeof(StackType_t) - 1u) & ~(uintptr_t)(sizeof(StackType_t) - 1u);
    uintptr_t hi = ((uintptr_t)cfg->stack + cfg->stack_bytes) & ~(uintptr_t)(sizeof(StackType_t) - 1u);
    if (hi <= lo || (hi - lo) / sizeof(StackType_t) < 64u) {
        return WF_TOO_SMALL;
    }
    thread_impl *t = (thread_impl *)(void *)thread;
    memset(t, 0, sizeof(*t));
    t->fn = fn;
    t->arg = arg;
    if (wf_osal_event_init(&t->done) != WF_OK) {
        return WF_INVALID;
    }
    /* Critical: on the simulator the port allocates its thread record in here. */
    taskENTER_CRITICAL();
    t->handle = xTaskCreateStatic(task_entry, (cfg->name != NULL) ? cfg->name : "wf",
                                  (configSTACK_DEPTH_TYPE)((hi - lo) / sizeof(StackType_t)), t,
                                  map_priority(cfg->priority), (StackType_t *)lo, &t->tcb);
    taskEXIT_CRITICAL();
    if (t->handle == NULL) {
        wf_osal_event_destroy(&t->done);
        return WF_INVALID;
    }
    t->task_priority = (uint32_t)map_priority(cfg->priority);
    t->affinity_asked = (cfg->affinity != NULL && cfg->affinity_count > 0u);
    return WF_OK; /* affinity: single-core kernel configuration, nothing to do */
}

void wf_osal_thread_sched(const wf_osal_thread *thread, wf_context_sched *out)
{
    const thread_impl *t = (const thread_impl *)(const void *)thread;
    out->requested_policy = WF_SCHED_RTOS;
    out->effective_policy = WF_SCHED_RTOS;
    out->effective_priority = t->task_priority;
    out->priority_result = WF_SCHED_APPLIED;
    out->effective_cpus = 1u;
    out->affinity_result = t->affinity_asked ? WF_SCHED_UNSUPPORTED : WF_SCHED_APPLIED;
}

wf_status wf_osal_thread_join(wf_osal_thread *thread, uint64_t timeout_us)
{
    thread_impl *t = (thread_impl *)(void *)thread;
    if (t->handle == NULL) {
        return WF_STATE;
    }
    uint64_t start = wf_osal_now_us();
    for (;;) {
        uint64_t elapsed = wf_osal_now_us() - start;
        uint64_t left = (timeout_us == WF_OSAL_FOREVER) ? WF_OSAL_FOREVER : (elapsed < timeout_us) ? timeout_us - elapsed : 0u;
        if (wf_osal_event_wait(&t->done, left)) {
            break;
        }
        if (timeout_us != WF_OSAL_FOREVER && wf_osal_now_us() - start >= timeout_us) {
            return WF_TIMEOUT;
        }
    }
    /* The task is parked (or about to park) in vTaskSuspend. Deleting another task
     * releases its resources right here, so the storage can be reused afterwards. */
    taskENTER_CRITICAL();
    vTaskDelete(t->handle);
    taskEXIT_CRITICAL();
    t->handle = NULL;
    wf_osal_event_destroy(&t->done);
    return WF_OK;
}

/* ---- per-thread slots --------------------------------------------------------- */

#ifdef WF_FREERTOS_POSIX_SIM
/* Each simulator task is a host thread, and the heap guard also has to give the right
 * answer on the port's helper threads, so host thread-local storage is the truthful one. */
static _Thread_local void *g_tls[WF_OSAL_TLS_SLOTS];

void *wf_osal_tls_get(unsigned slot) { return (slot < WF_OSAL_TLS_SLOTS) ? g_tls[slot] : NULL; }

void wf_osal_tls_set(unsigned slot, void *value)
{
    if (slot < WF_OSAL_TLS_SLOTS) {
        g_tls[slot] = value;
    }
}
#else
_Static_assert(configNUM_THREAD_LOCAL_STORAGE_POINTERS >= WF_OSAL_TLS_SLOTS, "TLS pointers");

void *wf_osal_tls_get(unsigned slot)
{
    if (slot >= WF_OSAL_TLS_SLOTS || !scheduler_running()) {
        return NULL;
    }
    return pvTaskGetThreadLocalStoragePointer(NULL, (BaseType_t)slot);
}

void wf_osal_tls_set(unsigned slot, void *value)
{
    if (slot < WF_OSAL_TLS_SLOTS && scheduler_running()) {
        vTaskSetThreadLocalStoragePointer(NULL, (BaseType_t)slot, value);
    }
}
#endif

/* ---- console and host calls ------------------------------------------------------ */

void wf_osal_console_lock(void) { taskENTER_CRITICAL(); }
void wf_osal_console_unlock(void) { taskEXIT_CRITICAL(); }

void wf_osal_console_write(const char *buf, size_t len)
{
#ifdef WF_FREERTOS_POSIX_SIM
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
#else
    (void)buf;
    (void)len; /* a target port sends this to its UART or trace channel */
#endif
}

void wf_osal_hostcall_enter(void) { taskENTER_CRITICAL(); }
void wf_osal_hostcall_exit(void) { taskEXIT_CRITICAL(); }
