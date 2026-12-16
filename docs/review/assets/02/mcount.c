/* LD_PRELOAD allocation recorder: sees every allocator call in the process, including the ones made inside
 * libc/libpthread that the --wrap heap guard cannot see.
 *
 *   gcc -shared -fPIC -O1 -g mcount.c -o libmcount.so -ldl
 *   LD_PRELOAD=./libmcount.so MCOUNT_OUT=/tmp/x.txt ./wf_apu_main     (executable linked with -rdynamic so that
 *                                                                      wf_heap_frozen() can be found; else phase = "?")
 * Report: one line per (phase, thread name, function, call site) with a count; phase is "before_freeze" or
 * "AFTER_FREEZE" according to wf_heap_frozen() at the time of the call. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <execinfo.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <unistd.h>

static void *(*real_malloc)(size_t); static void *(*real_calloc)(size_t, size_t); static void *(*real_realloc)(void *, size_t);
static void (*real_free)(void *); static int (*real_posix_memalign)(void **, size_t, size_t); static void *(*real_aligned_alloc)(size_t, size_t);
static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
static bool (*frozen_fn)(void);
static char boot[65536]; static size_t boot_used;
static __thread int busy;
static int ready;

#define MAXE 512
#define DEPTH 5
typedef struct { int used; int phase; char thread[17]; const char *fn; void *site[DEPTH]; unsigned long count; unsigned long bytes; } entry;
static entry table[MAXE];
static volatile int lock;
static void lk(void) { while (__sync_lock_test_and_set(&lock, 1)) {} }
static void ul(void) { __sync_lock_release(&lock); }

static void init(void)
{
    if (ready) return;
    busy++;
    real_malloc = dlsym(RTLD_NEXT, "malloc"); real_calloc = dlsym(RTLD_NEXT, "calloc"); real_realloc = dlsym(RTLD_NEXT, "realloc");
    real_free = dlsym(RTLD_NEXT, "free"); real_posix_memalign = dlsym(RTLD_NEXT, "posix_memalign"); real_aligned_alloc = dlsym(RTLD_NEXT, "aligned_alloc");
    real_mmap = dlsym(RTLD_NEXT, "mmap");
    frozen_fn = (bool (*)(void))dlsym(RTLD_DEFAULT, "wf_heap_frozen");
    ready = 1;
    busy--;
}
static void note(const char *fn, size_t bytes)
{
    if (busy || !ready) return;
    busy++;
    void *bt[DEPTH + 2]; int n = backtrace(bt, DEPTH + 2);
    int phase = frozen_fn ? (frozen_fn() ? 1 : 0) : 2;
    char name[17] = ""; prctl(PR_GET_NAME, name, 0, 0, 0);
    lk();
    for (int i = 0; i < MAXE; i++) {
        entry *e = &table[i];
        if (!e->used) { e->used = 1; e->phase = phase; strcpy(e->thread, name); e->fn = fn; for (int k = 0; k < DEPTH; k++) e->site[k] = (k + 2 < n) ? bt[k + 2] : NULL; e->count = 1; e->bytes = bytes; break; }
        if (e->phase == phase && e->fn == fn && e->site[0] == ((2 < n) ? bt[2] : NULL) && e->site[1] == ((3 < n) ? bt[3] : NULL) && !strcmp(e->thread, name)) { e->count++; e->bytes += bytes; break; }
    }
    ul();
    busy--;
}
void *malloc(size_t n) { init(); if (!real_malloc) { void *p = boot + boot_used; boot_used += (n + 15) & ~(size_t)15; return p; } note("malloc", n); return real_malloc(n); }
void *calloc(size_t a, size_t b) { if (!real_calloc) { void *p = boot + boot_used; boot_used += (a * b + 15) & ~(size_t)15; return p; } init(); note("calloc", a * b); return real_calloc(a, b); }
void *realloc(void *p, size_t n) { init(); note("realloc", n); if ((char *)p >= boot && (char *)p < boot + sizeof boot) { void *q = real_malloc(n); memcpy(q, p, n); return q; } return real_realloc(p, n); }
void free(void *p) { if ((char *)p >= boot && (char *)p < boot + sizeof boot) return; init(); if (p) note("free", 0); if (real_free) real_free(p); }
int posix_memalign(void **o, size_t a, size_t n) { init(); note("posix_memalign", n); return real_posix_memalign(o, a, n); }
void *aligned_alloc(size_t a, size_t n) { init(); note("aligned_alloc", n); return real_aligned_alloc(a, n); }
void *mmap(void *addr, size_t len, int prot, int flags, int fd, off_t off) { init(); note((flags & MAP_ANONYMOUS) ? "mmap(anonymous)" : "mmap(file/shm)", len); return real_mmap(addr, len, prot, flags, fd, off); }

__attribute__((constructor)) static void boot_init(void) { init(); }

__attribute__((destructor)) static void dump(void)
{
    busy++;
    if (!frozen_fn) frozen_fn = (bool (*)(void))dlsym(RTLD_DEFAULT, "wf_heap_frozen");
    const char *path = getenv("MCOUNT_OUT");
    FILE *f = path ? fopen(path, "a") : stderr;
    static const char *ph[] = {"before_freeze", "AFTER_FREEZE ", "?            "};
    char exe[64] = ""; prctl(PR_GET_NAME, exe, 0, 0, 0);
    fprintf(f, "# mcount pid %d (wf_heap_frozen %s)\n", (int)getpid(), frozen_fn ? "found" : "NOT found");
    for (int i = 0; i < MAXE && table[i].used; i++) {
        entry *e = &table[i];
        fprintf(f, "%s thread=%-10s %-16s x%-6lu bytes=%-8lu via", ph[e->phase], e->thread, e->fn, e->count, e->bytes);
        for (int k = 0; k < DEPTH && e->site[k]; k++) {
            Dl_info di; const char *obj = "?", *sym = "?";
            if (dladdr(e->site[k], &di)) { obj = di.dli_fname ? strrchr(di.dli_fname, '/') ? strrchr(di.dli_fname, '/') + 1 : di.dli_fname : "?"; sym = di.dli_sname ? di.dli_sname : "?"; }
            fprintf(f, " <- %s:%s", obj, sym);
        }
        fprintf(f, "\n");
    }
    if (path) fclose(f);
}
