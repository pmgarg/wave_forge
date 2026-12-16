/* wf_alloc_recorder: optional LD_PRELOAD allocation recorder (review 02, R11). Linux/glibc only.
 *
 * The heap guard (wf_heap_guard.c) sees only allocator calls made from objects linked into the
 * executable. This recorder interposes malloc, calloc, realloc and free for the whole process,
 * shared libraries included, and counts them per thread, before and after a marker:
 *
 *   gcc -shared -fPIC -O2 -o libwf_alloc_recorder.so runtime/tools/wf_alloc_recorder.c
 *   WF_ALLOC_RECORDER_OUT=alloc.txt LD_PRELOAD=$PWD/libwf_alloc_recorder.so ./wf_apu_main --duration-ms 500
 *
 * The marker is wf_heap_freeze(): the runtime calls wf_alloc_recorder_mark() through a weak
 * reference, which only resolves when this library is preloaded. A program may also call it
 * itself. Without a marker every call counts as "before".
 *
 * At exit it writes one line per thread that allocated after the marker and a total line:
 *   WF_ALLOC_RECORDER marker=wf_heap_freeze marked=1 before=<n> after=<n> threads_after=<n>
 *   WF_ALLOC_THREAD tid=<tid> malloc=<n> calloc=<n> realloc=<n> free=<n>
 * to WF_ALLOC_RECORDER_OUT (appended) or, without it, to stderr. free(NULL) is not counted.
 * mmap / brk made by libc itself (thread stacks, arenas) are still not seen; use strace for those.
 *
 * The recorder never allocates: the counters are a fixed table of WF_REC_THREADS threads
 * (threads beyond that are counted in the totals only). It forwards to glibc's __libc_* entry
 * points, so it needs no dlsym (which may itself allocate). This is a measuring tool for host
 * test runs, not part of the runtime. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

extern void *__libc_malloc(size_t size);
extern void *__libc_calloc(size_t count, size_t size);
extern void *__libc_realloc(void *ptr, size_t size);
extern void __libc_free(void *ptr);

#define WF_REC_THREADS 256
enum { K_MALLOC, K_CALLOC, K_REALLOC, K_FREE, K_KINDS };

typedef struct {
    _Atomic int32_t tid;               /* 0 = free slot */
    _Atomic uint64_t count[K_KINDS];   /* after the marker */
} rec_thread;

static rec_thread g_threads[WF_REC_THREADS];
static _Atomic bool g_marked;
static _Atomic uint64_t g_before, g_after, g_lost_threads;
static const char *_Atomic g_marker;
static __thread int g_slot __attribute__((tls_model("initial-exec"))) = -1;

void wf_alloc_recorder_mark(const char *marker);

void wf_alloc_recorder_mark(const char *marker)
{
    atomic_store(&g_marker, marker);
    atomic_store_explicit(&g_marked, true, memory_order_release);
}

static rec_thread *my_slot(void)
{
    if (g_slot >= 0) {
        return &g_threads[g_slot];
    }
    int32_t tid = (int32_t)syscall(SYS_gettid);
    for (int i = 0; i < WF_REC_THREADS; i++) {
        int32_t expected = 0;
        if (atomic_load_explicit(&g_threads[i].tid, memory_order_relaxed) == tid ||
            atomic_compare_exchange_strong(&g_threads[i].tid, &expected, tid)) {
            g_slot = i;
            return &g_threads[i];
        }
    }
    atomic_fetch_add_explicit(&g_lost_threads, 1u, memory_order_relaxed);
    return NULL;
}

static void note(int kind)
{
    if (!atomic_load_explicit(&g_marked, memory_order_acquire)) {
        atomic_fetch_add_explicit(&g_before, 1u, memory_order_relaxed);
        return;
    }
    atomic_fetch_add_explicit(&g_after, 1u, memory_order_relaxed);
    rec_thread *t = my_slot();
    if (t != NULL) {
        atomic_fetch_add_explicit(&t->count[kind], 1u, memory_order_relaxed);
    }
}

void *malloc(size_t size)
{
    note(K_MALLOC);
    return __libc_malloc(size);
}

void *calloc(size_t count, size_t size)
{
    note(K_CALLOC);
    return __libc_calloc(count, size);
}

void *realloc(void *ptr, size_t size)
{
    note(K_REALLOC);
    return __libc_realloc(ptr, size);
}

void free(void *ptr)
{
    if (ptr != NULL) {
        note(K_FREE);
    }
    __libc_free(ptr);
}

static void put(int fd, const char *text, size_t len)
{
    while (len > 0u) {
        ssize_t n = write(fd, text, len);
        if (n <= 0) {
            return;
        }
        text += n;
        len -= (size_t)n;
    }
}

__attribute__((destructor)) static void report(void)
{
    /* Writing the report must not count itself. */
    bool marked = atomic_exchange(&g_marked, false);
    static char line[256];
    const char *path = getenv("WF_ALLOC_RECORDER_OUT");
    int fd = 2;
    if (path != NULL && path[0] != '\0') {
        fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
        if (fd < 0) {
            fd = 2;
        }
    }
    unsigned threads_after = 0u;
    for (int i = 0; i < WF_REC_THREADS; i++) {
        uint64_t sum = 0u;
        for (int k = 0; k < K_KINDS; k++) {
            sum += atomic_load(&g_threads[i].count[k]);
        }
        if (sum != 0u) {
            threads_after++;
        }
    }
    const char *marker = atomic_load(&g_marker);
    int n = snprintf(line, sizeof line,
                     "WF_ALLOC_RECORDER pid=%ld marker=%s marked=%d before=%llu after=%llu threads_after=%u "
                     "untracked_threads=%llu\n",
                     (long)getpid(), (marker != NULL) ? marker : "none", marked ? 1 : 0,
                     (unsigned long long)atomic_load(&g_before), (unsigned long long)atomic_load(&g_after),
                     threads_after, (unsigned long long)atomic_load(&g_lost_threads));
    if (n > 0) {
        put(fd, line, (size_t)n);
    }
    for (int i = 0; i < WF_REC_THREADS; i++) {
        uint64_t c[K_KINDS];
        uint64_t sum = 0u;
        for (int k = 0; k < K_KINDS; k++) {
            c[k] = atomic_load(&g_threads[i].count[k]);
            sum += c[k];
        }
        if (sum == 0u) {
            continue;
        }
        n = snprintf(line, sizeof line, "WF_ALLOC_THREAD tid=%ld malloc=%llu calloc=%llu realloc=%llu free=%llu\n",
                     (long)atomic_load(&g_threads[i].tid), (unsigned long long)c[K_MALLOC],
                     (unsigned long long)c[K_CALLOC], (unsigned long long)c[K_REALLOC],
                     (unsigned long long)c[K_FREE]);
        if (n > 0) {
            put(fd, line, (size_t)n);
        }
    }
    if (fd != 2) {
        (void)close(fd);
    }
}
