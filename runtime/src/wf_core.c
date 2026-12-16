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

wf_status wf_runtime_init(void)
{
    wf_status st = wf_osal_init();
    if (st != WF_OK) {
        return st;
    }
    wf_app_runtime_init_();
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

/* One static line buffer under the console lock: no heap, and no large stack
 * frame in small RTOS tasks. Longer lines are truncated. */
static char g_line[WF_LOG_LINE_MAX];

void wf_log(const char *fmt, ...)
{
    if (fmt == NULL) {
        return;
    }
    va_list ap;
    wf_osal_console_lock();
    va_start(ap, fmt);
    int n = vsnprintf(g_line, sizeof(g_line) - 1u, fmt, ap);
    va_end(ap);
    if (n > 0) {
        size_t len = (size_t)n;
        if (len > sizeof(g_line) - 2u) {
            len = sizeof(g_line) - 2u; /* truncated */
        }
        if (g_line[len - 1u] != '\n') {
            g_line[len++] = '\n';
        }
        wf_osal_console_write(g_line, len);
    }
    wf_osal_console_unlock();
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
