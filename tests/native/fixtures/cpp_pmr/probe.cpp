// Test probe for wf/wf_pmr.hpp and the C++ heap guard (REQ-07, WF-MEM-06).
//
// Usage: probe <mode>. Prints key=value lines; tests/native/test_cpp_pmr.py reads them.
// Built several times by CMakeLists.txt next to this file: with and without exceptions, with
// the full C++ heap guard, and with the malloc wrappers only.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <map>
#include <memory>
#include <memory_resource>
#include <new>
#include <string>
#include <thread>
#include <vector>

#include "wf/wf.h"
#include "wf/wf_pmr.hpp"

namespace {

alignas(std::max_align_t) unsigned char g_buffer[16384];
const void *volatile g_sink = nullptr;   // keeps the compiler from eliding allocations
thread_local const void *volatile g_thread_sink = nullptr;   // the same, per thread

void report(const char *key, unsigned long long value)
{
    std::printf("%s=%llu\n", key, value);
    std::fflush(stdout);
}

// Heap guard: run `body` on a strict thread after the freeze; print the violations it caused.
template <class F>
int guarded(F body)
{
    wf_heap_thread_strict(true);
    wf_heap_freeze();
    const uint64_t before = wf_heap_guard_violations();
    const uint64_t calls_before = wf_heap_guard_calls();
    body();
    report("violations", wf_heap_guard_violations() - before);
    report("calls", wf_heap_guard_calls() - calls_before);
    report("guard_active", wf_heap_guard_active() ? 1u : 0u);
    return 0;
}

void custom_handler(const char *owner, const char *reason, std::size_t bytes, std::size_t align)
{
    std::printf("handler owner=%s bytes=%zu align=%zu reason=%s\n", owner, bytes, align, reason);
    std::fflush(stdout);
}

int run(const char *mode)
{
    using wf::pmr::arena_kind;
    using wf::pmr::arena_resource;

    // ---- heap guard: plain C++ heap use after the freeze is a violation -----------------
    if (std::strcmp(mode, "guard_vector") == 0) {
        return guarded([] { std::vector<int> v(100); g_sink = v.data(); });
    }
    if (std::strcmp(mode, "guard_string") == 0) {   // allocated inside libstdc++ (extern template)
        return guarded([] { std::string s(200, 'x'); g_sink = s.data(); });
    }
    if (std::strcmp(mode, "guard_new_delete") == 0) {
        return guarded([] {
            int *one = new int(7);
            g_sink = one;
            delete one;
            int *many = new int[64];
            g_sink = many;
            delete[] many;
        });
    }
    if (std::strcmp(mode, "guard_aligned") == 0) {
        return guarded([] {
            struct alignas(128) wide { unsigned char b[256]; };
            wide *w = new wide;
            g_sink = w;
            report("aligned_ok", (reinterpret_cast<std::uintptr_t>(w) % 128u) == 0u ? 1u : 0u);
            delete w;
        });
    }
    if (std::strcmp(mode, "guard_nothrow") == 0) {
        return guarded([] {
            int *p = new (std::nothrow) int[16];
            g_sink = p;
            delete[] p;
        });
    }
    if (std::strcmp(mode, "guard_map") == 0) {   // node-based container: one allocation per node
        return guarded([] {
            std::map<int, int> m;
            for (int i = 0; i < 10; i++) {
                m[i] = i;
            }
            g_sink = &m;
        });
    }
    if (std::strcmp(mode, "guard_pmr") == 0) {   // the same work on an arena: nothing reaches the heap
        static arena_resource arena(g_buffer, sizeof g_buffer, arena_kind::pool, "probe");
        return guarded([] {
            std::pmr::vector<int> v(100, &arena);
            std::pmr::string s(200, 'x', &arena);
            std::pmr::map<int, int> m(&arena);
            for (int i = 0; i < 10; i++) {
                m[i] = i;
            }
            g_sink = v.data();
            g_sink = s.data();
            g_sink = &m;
        });
    }
    if (std::strcmp(mode, "guard_pmr_nested") == 0) {   // uses-allocator construction: inner strings on the arena too
        static arena_resource arena(g_buffer, sizeof g_buffer, arena_kind::pool, "probe");
        return guarded([] {
            std::pmr::vector<std::pmr::string> names(&arena);
            for (int i = 0; i < 8; i++) {
                names.emplace_back(64, static_cast<char>('a' + i));   // longer than the SSO buffer
            }
            std::pmr::map<std::pmr::string, std::pmr::vector<int>> index(&arena);
            index[std::pmr::string(40, 'k', &arena)].assign(32, 5);
            report("inner_on_arena", names[3].get_allocator().resource() == &arena
                                         && index.begin()->second.get_allocator().resource() == &arena ? 1u : 0u);
            g_sink = &names;
            g_sink = &index;
        });
    }

    if (std::strcmp(mode, "guard_pmr_default") == 0) {   // a pmr container without a resource: the default is the heap
        return guarded([] {
            std::pmr::vector<int> v;
            v.resize(100);
            g_sink = v.data();
        });
    }

    // ---- exhaustion ---------------------------------------------------------------------
    if (std::strcmp(mode, "exhaust_monotonic") == 0 || std::strcmp(mode, "exhaust_pool") == 0) {
        const bool pool = std::strcmp(mode, "exhaust_pool") == 0;
        alignas(std::max_align_t) static unsigned char small[4096];
        arena_resource arena(small, sizeof small, pool ? arena_kind::pool : arena_kind::monotonic, "small_arena");
        std::pmr::vector<char> v(&arena);
        v.reserve(512);
        report("reserved", 1u);
#if defined(__cpp_exceptions) || defined(__EXCEPTIONS)
        try {
            v.reserve(8192);
            report("served", 1u);
        } catch (const std::bad_alloc &) {
            report("bad_alloc", 1u);
            report("exhaustions", wf::pmr::exhaustion_count());
            report("still_usable", v.capacity() >= 512u ? 1u : 0u);
        }
        return 0;
#else
        v.reserve(8192);   // aborts after the handler
        report("served", 1u);
        return 0;
#endif
    }
    if (std::strcmp(mode, "exhaust_handler") == 0) {
        alignas(std::max_align_t) static unsigned char small[1024];
        (void)wf::pmr::set_exhausted_handler(&custom_handler);
        arena_resource arena(small, sizeof small, arena_kind::monotonic, "handled_arena");
        std::pmr::vector<char> v(&arena);
        v.reserve(4096);
        report("served", 1u);
        return 0;
    }
    if (std::strcmp(mode, "default_resource") == 0) {   // a pmr container without a resource
        wf::pmr::forbid_default_resource();
        report("forbidden", 1u);
        std::pmr::vector<int> v;
        v.resize(10);
        report("served", 1u);
        return 0;
    }

    // ---- reuse and statistics -------------------------------------------------------------
    if (std::strcmp(mode, "reuse_pool") == 0 || std::strcmp(mode, "reuse_monotonic") == 0) {
        // Allocate and free 512 bytes 1000 times in a 16 KiB arena: the pool reuses the
        // block, the monotonic resource does not and runs out (abort or bad_alloc).
        const bool pool = std::strcmp(mode, "reuse_pool") == 0;
        arena_resource arena(g_buffer, sizeof g_buffer, pool ? arena_kind::pool : arena_kind::monotonic, "reuse");
        for (int i = 0; i < 1000; i++) {
            std::pmr::vector<char> v(&arena);
            v.reserve(512);
            g_sink = v.data();
        }
        report("rounds", 1000u);
        report("in_use", arena.in_use());
        report("allocations", arena.allocations());
        return 0;
    }
    if (std::strcmp(mode, "stats") == 0) {
        arena_resource arena(g_buffer, sizeof g_buffer, arena_kind::pool, "stats");
        report("capacity", arena.capacity());
        {
            std::pmr::vector<std::uint32_t> a(&arena);
            a.reserve(100);   // 400 bytes
            std::pmr::vector<std::uint32_t> b(&arena);
            b.reserve(50);    // 200 bytes
            report("in_use_two", arena.in_use());
        }
        report("in_use_after", arena.in_use());
        report("peak", arena.peak());
        report("allocations", arena.allocations());
        report("is_pool", arena.kind() == arena_kind::pool ? 1u : 0u);
        auto opts = wf::pmr::pool_options_for(sizeof g_buffer);
        report("largest_block", opts.largest_required_pool_block);
        report("blocks_per_chunk", opts.max_blocks_per_chunk);
        return 0;
    }
    if (std::strcmp(mode, "shared_threads") == 0 || std::strcmp(mode, "unshared_threads") == 0) {
        // two contexts, one arena: with shared = true the arena locks; without, TSan sees the race
        static arena_resource arena(g_buffer, sizeof g_buffer, arena_kind::pool, "shared",
                                    std::strcmp(mode, "shared_threads") == 0);
        auto work = [] {
            for (int i = 0; i < 20000; i++) {
                std::pmr::vector<int> v(&arena);
                v.reserve(static_cast<std::size_t>(1 + i % 40));
                g_thread_sink = v.data();
            }
        };
        std::thread a(work);
        std::thread b(work);
        a.join();
        b.join();
        report("shared", arena.shared() ? 1u : 0u);
        report("in_use", arena.in_use());
        report("allocations", arena.allocations());
        return 0;
    }
    std::printf("unknown mode %s\n", mode);
    return 2;
}

}  // namespace

int main(int argc, char **argv)
{
    if (argc != 2) {
        std::printf("usage: probe <mode>\n");
        return 2;
    }
    return run(argv[1]);
}
