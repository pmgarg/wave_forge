/* Heap guard state. The allocator wrappers live in wf_heap_guard.c, which is
 * only linked into programs that use the `wf_heap_guard` CMake target; without
 * it nothing calls wf_heap_note_call_() and every counter stays 0. */
#include "wf_internal.h"

/* Defined by wf_heap_guard.c when the wrappers are linked. */
extern const int wf_heap_guard_linked_ __attribute__((weak));

static _Atomic bool g_frozen;
static _Atomic uint64_t g_calls;
static _Atomic uint64_t g_violations;

/* R11: defined by the optional LD_PRELOAD allocation recorder (runtime/tools/wf_alloc_recorder.c),
 * which counts from this marker on. Without it the weak reference is NULL and nothing happens. */
extern void wf_alloc_recorder_mark(const char *marker) __attribute__((weak));

void wf_heap_freeze(void)
{
    atomic_store_explicit(&g_frozen, true, memory_order_release);
    if (wf_alloc_recorder_mark != NULL) {
        wf_alloc_recorder_mark("wf_heap_freeze");
    }
}
void wf_heap_thaw(void) { atomic_store_explicit(&g_frozen, false, memory_order_release); }
bool wf_heap_frozen(void) { return atomic_load_explicit(&g_frozen, memory_order_acquire); }

void wf_heap_thread_strict(bool strict)
{
    wf_osal_tls_set(WF_OSAL_TLS_STRICT, strict ? (void *)&g_frozen : NULL);
}

/* What these count is defined in wf.h: calls made by code linked into the executable. */
uint64_t wf_heap_guard_calls(void) { return atomic_load_explicit(&g_calls, memory_order_relaxed); }
uint64_t wf_heap_guard_violations(void) { return atomic_load_explicit(&g_violations, memory_order_relaxed); }
uint64_t wf_heap_alloc_count(void) { return wf_heap_guard_calls(); }
uint64_t wf_heap_violations(void) { return wf_heap_guard_violations(); }

bool wf_heap_guard_active(void)
{
    const int *linked = &wf_heap_guard_linked_;
    return linked != NULL;
}

void wf_heap_note_call_(void)
{
    atomic_fetch_add_explicit(&g_calls, 1u, memory_order_relaxed);
    if (atomic_load_explicit(&g_frozen, memory_order_acquire) && wf_osal_tls_get(WF_OSAL_TLS_STRICT) != NULL) {
        atomic_fetch_add_explicit(&g_violations, 1u, memory_order_relaxed);
    }
}
