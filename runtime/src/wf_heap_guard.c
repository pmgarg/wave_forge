/* Allocator wrappers for the heap guard.
 *
 * Link with -Wl,--wrap=malloc,--wrap=calloc,--wrap=realloc,--wrap=free,
 * --wrap=aligned_alloc,--wrap=posix_memalign (the `wf_heap_guard` CMake target
 * does this). Every allocator call made from an object file of the program is
 * then counted, and calls made by a strict thread after wf_heap_freeze() are
 * counted as violations. The wrappers forward to the real allocator and never
 * allocate themselves. Calls made inside shared libraries (libc, libpthread)
 * do not pass through --wrap and are not seen. */
#include <stddef.h>

void wf_heap_note_call_(void);

const int wf_heap_guard_linked_ = 1;

void *__real_malloc(size_t size);
void *__real_calloc(size_t count, size_t size);
void *__real_realloc(void *ptr, size_t size);
void __real_free(void *ptr);
void *__real_aligned_alloc(size_t alignment, size_t size);
int __real_posix_memalign(void **out, size_t alignment, size_t size);

void *__wrap_malloc(size_t size);
void *__wrap_calloc(size_t count, size_t size);
void *__wrap_realloc(void *ptr, size_t size);
void __wrap_free(void *ptr);
void *__wrap_aligned_alloc(size_t alignment, size_t size);
int __wrap_posix_memalign(void **out, size_t alignment, size_t size);

void *__wrap_malloc(size_t size)
{
    wf_heap_note_call_();
    return __real_malloc(size);
}

void *__wrap_calloc(size_t count, size_t size)
{
    wf_heap_note_call_();
    return __real_calloc(count, size);
}

void *__wrap_realloc(void *ptr, size_t size)
{
    wf_heap_note_call_();
    return __real_realloc(ptr, size);
}

void __wrap_free(void *ptr)
{
    if (ptr != NULL) {
        wf_heap_note_call_();
    }
    __real_free(ptr);
}

void *__wrap_aligned_alloc(size_t alignment, size_t size)
{
    wf_heap_note_call_();
    return __real_aligned_alloc(alignment, size);
}

int __wrap_posix_memalign(void **out, size_t alignment, size_t size)
{
    wf_heap_note_call_();
    return __real_posix_memalign(out, alignment, size);
}
