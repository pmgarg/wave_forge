/* Status strings, time, process init, bounded logging. */
#include <stdarg.h>
#include <stdio.h>

#include "wf_internal.h"

const char *wf_status_str(wf_status status)
{
    switch (status) {
    case WF_OK: return "ok";
    case WF_FULL: return "full";
    case WF_EMPTY: return "empty";
    case WF_INVALID: return "invalid";
    case WF_UNAVAILABLE: return "unavailable";
    case WF_TIMEOUT: return "timeout";
    case WF_STATE: return "state";
    case WF_EXHAUSTED: return "exhausted";
    case WF_IO: return "io";
    case WF_TOO_SMALL: return "too_small";
    case WF_VERSION: return "version";
    case WF_DROPPED: return "dropped";
    case WF_ERR_NOT_CONNECTED: return "not_connected";
    case WF_ERR_CAPACITY: return "capacity";
    default: return "unknown";
    }
}

const char *wf_lifecycle_state_str(wf_lifecycle_state state)
{
    switch (state) {
    case WF_STATE_NEW: return "new";
    case WF_STATE_INITIALIZED: return "initialized";
    case WF_STATE_RUNNING: return "running";
    case WF_STATE_STOPPED: return "stopped";
    case WF_STATE_RELEASED: return "released";
    case WF_STATE_FAILED: return "failed";
    default: return "unknown";
    }
}

uint64_t wf_now_us(void) { return wf_osal_now_us(); }
void wf_sleep_us(uint64_t us) { wf_osal_sleep_us(us); }

static bool line_mutex_ready(void);   /* FIX-RT R15: wf_log below */

wf_status wf_runtime_init(void)
{
    wf_status st = wf_osal_init();
    if (st != WF_OK) {
        return st;
    }
    wf_app_runtime_init_();
    (void)line_mutex_ready();   /* FIX-RT R15: the wf_log mutex, while there is one thread */
    return WF_OK;
}

void wf_runtime_shutdown(void)
{
    wf_osal_shutdown();
}

bool wf_termination_requested(void) { return wf_osal_termination_requested(); }

wf_status wf_transport_wait_ready(const wf_transport_v1 *transport, void *state, uint64_t timeout_us)
{
    if (transport == NULL || state == NULL || transport->start == NULL) {
        return WF_INVALID;
    }
    uint64_t start = wf_osal_now_us();
    for (;;) {
        wf_status st = transport->start(state);
        if (st != WF_UNAVAILABLE) {
            return st;
        }
        if (wf_osal_termination_requested()) {
            return WF_UNAVAILABLE;
        }
        if (wf_osal_now_us() - start >= timeout_us) {
            return WF_TIMEOUT;
        }
        wf_osal_sleep_us(1000u);
    }
}

/* FIX-RT R15 (logging): one static line buffer (no heap, and no large stack frame in small
 * RTOS tasks; longer lines are truncated), formatted under a sleeping mutex
 * (wf_osal_mutex). Only the write is inside the console lock, which is a critical
 * section on FreeRTOS: other tasks and interrupts run while a line is formatted, and a
 * second caller waits asleep, lending its priority to the one formatting.
 * The mutex is set up by wf_runtime_init, or by the first wf_log before it. A caller that
 * finds the set-up still running in another thread (possible only before wf_runtime_init)
 * formats into a short buffer on its stack instead. */
#define WF_LOG_STACK_LINE 160u

static char g_line[WF_LOG_LINE_MAX];
static wf_osal_mutex g_line_mutex;
static _Atomic uint32_t g_line_mutex_state;   /* 0: not set up, 1: being set up, 2: ready */
static uint64_t g_log_format_ns, g_log_held_ns; /* the last line written; guarded by g_line_mutex */

static bool line_mutex_ready(void)
{
    uint32_t state = atomic_load_explicit(&g_line_mutex_state, memory_order_acquire);
    if (state == 2u) {
        return true;
    }
    uint32_t expect = 0u;
    if (state == 0u && atomic_compare_exchange_strong_explicit(&g_line_mutex_state, &expect, 1u,
                                                               memory_order_acq_rel, memory_order_acquire)) {
        state = (wf_osal_mutex_init(&g_line_mutex) == WF_OK) ? 2u : 0u;
        atomic_store_explicit(&g_line_mutex_state, state, memory_order_release);
        return state == 2u;
    }
    return atomic_load_explicit(&g_line_mutex_state, memory_order_acquire) == 2u;
}

/* Ends the line with a newline (cutting it to the buffer) and writes it under the console
 * lock. Returns how long the lock was held, in ns. */
static uint64_t write_line(char *line, size_t cap, int n)
{
    if (n <= 0) {
        return 0u;
    }
    size_t len = (size_t)n;
    if (len > cap - 2u) {
        len = cap - 2u; /* truncated */
    }
    if (line[len - 1u] != '\n') {
        line[len++] = '\n';
    }
    wf_osal_console_lock();
    const uint64_t t0 = wf_osal_now_ns();
    wf_osal_console_write(line, len);
    const uint64_t held = wf_osal_now_ns() - t0;
    wf_osal_console_unlock();
    return held;
}

void wf_log(const char *fmt, ...)
{
    if (fmt == NULL) {
        return;
    }
    va_list ap;
    if (!line_mutex_ready()) {
        char line[WF_LOG_STACK_LINE];
        va_start(ap, fmt);
        int n = vsnprintf(line, sizeof(line) - 1u, fmt, ap);
        va_end(ap);
        (void)write_line(line, sizeof(line), n);
        return;
    }
    wf_osal_mutex_acquire(&g_line_mutex);
    const uint64_t t0 = wf_osal_now_ns();
    va_start(ap, fmt);
    int n = vsnprintf(g_line, sizeof(g_line) - 1u, fmt, ap);
    va_end(ap);
    g_log_format_ns = wf_osal_now_ns() - t0;
    g_log_held_ns = write_line(g_line, sizeof(g_line), n);
    wf_osal_mutex_release(&g_line_mutex);
}

void wf_log_timing_(uint64_t *format_ns, uint64_t *held_ns)
{
    if (!line_mutex_ready()) {
        *format_ns = 0u;
        *held_ns = 0u;
        return;
    }
    wf_osal_mutex_acquire(&g_line_mutex);
    *format_ns = g_log_format_ns;
    *held_ns = g_log_held_ns;
    wf_osal_mutex_release(&g_line_mutex);
}

void wf_write_line(const char *text, size_t len)
{
    static const char newline = '\n';
    wf_osal_console_lock();
    if (text != NULL && len > 0u) {
        wf_osal_console_write(text, len);
    }
    wf_osal_console_write(&newline, 1u);
    wf_osal_console_unlock();
}
