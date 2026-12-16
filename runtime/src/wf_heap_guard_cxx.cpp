/* Heap guard for C++ (REQ-07, WF-MEM-06): replacement global operator new / delete.
 *
 * The --wrap options of the `wf_heap_guard` target only see allocator calls made from the
 * program's own object files. C++ code allocates through ::operator new, which lives in
 * libstdc++ and calls malloc from inside that library, out of sight of --wrap. This file
 * replaces every global operator new and delete (the standard lets a program do so; the
 * replacement is used by libstdc++ itself too, for example by std::string members compiled
 * into the library). Each one calls malloc / free / aligned_alloc from this object file,
 * so with `wf_heap_guard` linked the call is counted, and counted as a violation when made
 * by a strict thread after wf_heap_freeze(). std::pmr containers on a WaveForge arena never
 * get here. Linked by the `wf_heap_guard_cxx` CMake target (generated projects with C++
 * components link it in strict builds). Compiled with exceptions so that the throwing forms
 * keep their standard behaviour. */
#include <cstddef>
#include <cstdlib>
#include <new>

namespace {

void *wf_alloc(std::size_t size)
{
    return std::malloc(size == 0u ? 1u : size);
}

void *wf_alloc_aligned(std::size_t size, std::align_val_t al)
{
    std::size_t align = static_cast<std::size_t>(al);
    if (align < sizeof(void *)) {
        align = sizeof(void *);
    }
    if (size == 0u) {
        size = 1u;
    }
    size = (size + align - 1u) / align * align;   // aligned_alloc wants a multiple of the alignment
    return std::aligned_alloc(align, size);
}

[[noreturn]] void wf_out_of_memory()
{
#if defined(__cpp_exceptions) || defined(__EXCEPTIONS)
    throw std::bad_alloc();
#else
    std::abort();
#endif
}

}  // namespace

extern "C" {
extern const int wf_heap_guard_cxx_linked_;
const int wf_heap_guard_cxx_linked_ = 1;
}

void *operator new(std::size_t size)
{
    void *p = wf_alloc(size);
    if (p == nullptr) {
        wf_out_of_memory();
    }
    return p;
}

void *operator new[](std::size_t size)
{
    return ::operator new(size);
}

void *operator new(std::size_t size, const std::nothrow_t &) noexcept
{
    return wf_alloc(size);
}

void *operator new[](std::size_t size, const std::nothrow_t &) noexcept
{
    return wf_alloc(size);
}

void *operator new(std::size_t size, std::align_val_t al)
{
    void *p = wf_alloc_aligned(size, al);
    if (p == nullptr) {
        wf_out_of_memory();
    }
    return p;
}

void *operator new[](std::size_t size, std::align_val_t al)
{
    return ::operator new(size, al);
}

void *operator new(std::size_t size, std::align_val_t al, const std::nothrow_t &) noexcept
{
    return wf_alloc_aligned(size, al);
}

void *operator new[](std::size_t size, std::align_val_t al, const std::nothrow_t &) noexcept
{
    return wf_alloc_aligned(size, al);
}

void operator delete(void *p) noexcept { std::free(p); }
void operator delete[](void *p) noexcept { std::free(p); }
void operator delete(void *p, const std::nothrow_t &) noexcept { std::free(p); }
void operator delete[](void *p, const std::nothrow_t &) noexcept { std::free(p); }
void operator delete(void *p, std::size_t) noexcept { std::free(p); }
void operator delete[](void *p, std::size_t) noexcept { std::free(p); }
void operator delete(void *p, std::align_val_t) noexcept { std::free(p); }
void operator delete[](void *p, std::align_val_t) noexcept { std::free(p); }
void operator delete(void *p, std::size_t, std::align_val_t) noexcept { std::free(p); }
void operator delete[](void *p, std::size_t, std::align_val_t) noexcept { std::free(p); }
void operator delete(void *p, std::align_val_t, const std::nothrow_t &) noexcept { std::free(p); }
void operator delete[](void *p, std::align_val_t, const std::nothrow_t &) noexcept { std::free(p); }
