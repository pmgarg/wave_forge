/* WaveForge runtime, internal OS abstraction layer.
 *
 * This header is NOT part of the generated-code contract. The OS-neutral core
 * (runtime/src) is written against it; one implementation exists per platform
 * (runtime/platform/posix, runtime/platform/freertos). All objects live in
 * caller-provided storage: no implementation may allocate.
 *
 * The storage sizes below are the maximum over the supported platforms so the
 * same compiled core library links against either platform library. Each
 * implementation checks its private structs against them with _Static_assert.
 */
#ifndef WF_OSAL_H
#define WF_OSAL_H

#include "wf/wf.h"

#ifdef __cplusplus
extern "C" {
#endif

#define WF_OSAL_FOREVER UINT64_MAX

#define WF_OSAL_LOCK_BYTES 64u
#define WF_OSAL_EVENT_BYTES 224u
#define WF_OSAL_THREAD_BYTES 512u

typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_OSAL_LOCK_BYTES]; } wf_osal_lock;
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_OSAL_EVENT_BYTES]; } wf_osal_event;
typedef struct { WF_ALIGNAS(16) unsigned char opaque[WF_OSAL_THREAD_BYTES]; } wf_osal_thread;

/* ---- process ---------------------------------------------------------- */
wf_status wf_osal_init(void);      /* idempotent; installs termination-signal handling where it exists */
void wf_osal_shutdown(void);
bool wf_osal_termination_requested(void);   /* SIGINT/SIGTERM seen (hosted targets); false elsewhere */

/* ---- time ------------------------------------------------------------- */
uint64_t wf_osal_now_us(void);     /* monotonic; shared by all processes on one host */
void wf_osal_sleep_us(uint64_t us);
/* WINNF-TIME: the same monotonic clock in ns, and its resolution in ns (the tick period on
 * an RTOS that counts ticks). wf_osal_now_us() == wf_osal_now_ns() / 1000 for one clock. */
uint64_t wf_osal_now_ns(void);
uint32_t wf_osal_time_resolution_ns(void);

/* ---- short critical section ------------------------------------------- */
/* Guards a few instructions (queue push/pop, list edit). POSIX: a
 * priority-inheritance mutex. RTOS: an interrupt-masking critical section.
 * Never held across a handler call or a blocking operation. Recursive use is
 * allowed for *different* locks (nesting), not for the same lock.
 * Known exceptions to "a few instructions", to be removed before a port to a
 * real RTOS target (README, "FreeRTOS simulator"): the lock of a REMOTE
 * connection is held across the user encoder and the transport's try_send
 * (wf_conn.c), and wf_log formats a line while it holds its lock. */
wf_status wf_osal_lock_init(wf_osal_lock *lock);
void wf_osal_lock_acquire(wf_osal_lock *lock);
void wf_osal_lock_release(wf_osal_lock *lock);
void wf_osal_lock_destroy(wf_osal_lock *lock);

/* ---- binary event (wake-up) ------------------------------------------- */
/* signal() may be called from any thread, before or after the waiter waits;
 * signals do not accumulate. wait() returns true when it consumed a signal.
 * It may return false *before* timeout_us has fully elapsed (coarse RTOS
 * ticks), so callers always re-read the clock. */
wf_status wf_osal_event_init(wf_osal_event *event);
void wf_osal_event_signal(wf_osal_event *event);
bool wf_osal_event_wait(wf_osal_event *event, uint64_t timeout_us);
void wf_osal_event_destroy(wf_osal_event *event);

/* ---- threads / tasks -------------------------------------------------- */
typedef void (*wf_osal_thread_fn)(void *arg);

typedef struct {
    const char *name;
    uint8_t priority;          /* 0..99 model priority, mapped per OS */
    void *stack;               /* static stack storage or NULL (hosted targets only) */
    uint32_t stack_bytes;
    const int *affinity;
    uint32_t affinity_count;
} wf_osal_thread_config;

wf_status wf_osal_thread_create(wf_osal_thread *thread, const wf_osal_thread_config *cfg,
                                wf_osal_thread_fn fn, void *arg);
/* Waits for fn to return. WF_TIMEOUT leaves the thread running (it is stuck in user code). */
wf_status wf_osal_thread_join(wf_osal_thread *thread, uint64_t timeout_us);
/* What wf_osal_thread_create asked the OS for and what it got: fills requested_policy,
 * effective_policy, effective_priority, priority_result, effective_cpus, affinity_result.
 * Valid after a successful create, also after the join. */
void wf_osal_thread_sched(const wf_osal_thread *thread, wf_context_sched *out);

/* ---- per-thread slots -------------------------------------------------- */
#define WF_OSAL_TLS_CONTEXT 0u     /* the wf_context the thread runs, or NULL */
#define WF_OSAL_TLS_STRICT 1u      /* non-NULL when the thread is heap-strict */
#define WF_OSAL_TLS_SLOTS 2u
void *wf_osal_tls_get(unsigned slot);
void wf_osal_tls_set(unsigned slot, void *value);

/* ---- console ---------------------------------------------------------- */
/* wf_log formats into one static line buffer under this lock and then writes it. */
void wf_osal_console_lock(void);
void wf_osal_console_unlock(void);
void wf_osal_console_write(const char *buf, size_t len);

/* ---- host system calls from RTOS simulator tasks ---------------------- */
/* Brackets non-blocking host system calls made by code that also runs inside
 * the FreeRTOS POSIX simulator (the shared-memory transport attach path). The
 * simulator masks its tick signal in between; elsewhere these are no-ops. */
void wf_osal_hostcall_enter(void);
void wf_osal_hostcall_exit(void);

#ifdef __cplusplus
}
#endif
#endif /* WF_OSAL_H */
