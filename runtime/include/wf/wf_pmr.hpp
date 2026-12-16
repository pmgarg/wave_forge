/* WaveForge C++ component memory (REQ-07, WF-MEM-06): std::pmr resources over static arenas.
 *
 * Every C++ component instance generated with the class API (implementation field
 * "cpp_api": "class") owns one wf::pmr::arena_resource over a static buffer of
 * memory.pmr_bytes bytes. User code hands `mr()` to std::pmr containers:
 *
 *     std::pmr::vector<int32_t> values{mr()};
 *     std::pmr::string text{"hello", mr()};
 *
 * The buffer is the only memory behind the resource. When it is exhausted the
 * terminal (upstream) resource never calls the global heap: with exceptions enabled it
 * throws std::bad_alloc (like std::pmr::null_memory_resource); with -fno-exceptions (the
 * default for WaveForge C++ components, as for the SCA adapters) it calls the exhaustion
 * handler, which logs a line with wf_log(), and then aborts the process. The handler can be
 * replaced with wf::pmr::set_exhausted_handler() (to record the event, flush a log, reset a
 * board); abort() follows when it returns.
 *
 * Header-only, C++17. Needs <memory_resource> (libstdc++ 9+, also newlib-based
 * arm-none-eabi toolchains). Nothing here allocates from the global heap. */
#ifndef WF_PMR_HPP
#define WF_PMR_HPP

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <memory_resource>
#include <new>

#include "wf/wf.h"
#include "wf/wf_osal.h"

namespace wf {
namespace pmr {

/* Called when a request cannot be served. owner: the instance id (or resource name); reason:
 * what to do about it. With exceptions off the process aborts when the handler returns. */
using exhausted_handler = void (*)(const char *owner, const char *reason, std::size_t bytes, std::size_t align);

namespace detail {

/* wf_log: one static line, no allocation (stdio may allocate its buffers on a target). */
inline void default_exhausted(const char *owner, const char *reason, std::size_t bytes, std::size_t align)
{
    wf_log("wf: pmr: %s refused a request of %lu bytes (alignment %lu): %s",
           owner != nullptr ? owner : "?", static_cast<unsigned long>(bytes), static_cast<unsigned long>(align),
           reason != nullptr ? reason : "no memory");
}

inline std::atomic<exhausted_handler> &handler_slot()
{
    static std::atomic<exhausted_handler> slot{&default_exhausted};
    return slot;
}

inline std::atomic<std::uint32_t> &exhaustion_counter()
{
    static std::atomic<std::uint32_t> count{0};
    return count;
}

}  // namespace detail

/* Replace the exhaustion handler (process-wide); returns the previous one. nullptr restores the default. */
inline exhausted_handler set_exhausted_handler(exhausted_handler h) noexcept
{
    return detail::handler_slot().exchange(h != nullptr ? h : &detail::default_exhausted);
}

/* How many requests were refused (an exhausted arena or the forbidden default resource). */
inline std::uint32_t exhaustion_count() noexcept { return detail::exhaustion_counter().load(); }

/* Upstream of every arena: refuses every request and never touches the global heap. */
class exhausted_resource final : public std::pmr::memory_resource {
public:
    explicit exhausted_resource(const char *owner = nullptr, const char *reason = nullptr) noexcept
        : owner_(owner), reason_(reason)
    {
    }

private:
    void *do_allocate(std::size_t bytes, std::size_t align) override
    {
        detail::exhaustion_counter().fetch_add(1u);
#if defined(__cpp_exceptions) || defined(__EXCEPTIONS)
        (void)bytes;
        (void)align;
        throw std::bad_alloc();
#else
        detail::handler_slot().load()(owner_, reason_, bytes, align);
        std::abort();
#endif
    }
    void do_deallocate(void *, std::size_t, std::size_t) override {}
    bool do_is_equal(const std::pmr::memory_resource &other) const noexcept override { return this == &other; }

    const char *owner_;
    const char *reason_;
};

/* Make std::pmr::get_default_resource() refuse every request, so that a std::pmr container
 * built without a resource (std::pmr::vector<int> v;) fails at once, like an exhausted arena,
 * instead of quietly using the global heap through new_delete_resource(). Process-wide; called
 * by the generated glue when the first C++ (class API) component initializes. Idempotent. */
inline void forbid_default_resource() noexcept
{
    /* placement new into static storage: never destroyed, so no exit-time registration */
    alignas(exhausted_resource) static unsigned char storage[sizeof(exhausted_resource)];
    static exhausted_resource *const refuse =
        new (storage) exhausted_resource("std::pmr default resource",
                                         "a std::pmr container was built without a resource: give it mr()");
    std::pmr::set_default_resource(refuse);
}

/* Which resource serves the containers of a component. */
enum class arena_kind {
    monotonic,   // monotonic_buffer_resource: fastest; freed memory is reused only after release()
    pool         // unsynchronized_pool_resource over the monotonic arena: freed blocks are reused
};

/* Pool options that fit an arena of `bytes`: the pool resource asks its upstream for chunks of
 * up to largest_required_pool_block * max_blocks_per_chunk bytes, and the library defaults
 * (tens of KiB for the first chunk) would not fit a small static arena. Blocks larger than
 * largest_required_pool_block bypass the pools and come from the monotonic arena directly, so
 * memory of such large blocks is not reused after deallocation: reserve big containers once. */
inline std::pmr::pool_options pool_options_for(std::size_t bytes) noexcept
{
    std::size_t largest = 256u;
    while (largest < 4096u && largest * 32u <= bytes) {
        largest *= 2u;
    }
    std::size_t blocks = bytes / (8u * largest);
    blocks = blocks < 1u ? 1u : (blocks > 16u ? 16u : blocks);
    std::pmr::pool_options opts;
    opts.max_blocks_per_chunk = blocks;
    opts.largest_required_pool_block = largest;
    return opts;
}

/* The memory of one component instance: a static buffer, a monotonic resource over it and,
 * optionally, a pool resource on top. Counts what the component asked for.
 * shared = false: no locking; for a component whose hooks all run in one execution context.
 * shared = true: every request runs under a wf_osal_lock (a priority-inheritance mutex on Linux, a
 * short critical section on an RTOS), so containers of different contexts may use one arena. The
 * generated glue passes true when the implementation has more than one context. A single
 * container used from two contexts at once still needs your own synchronisation. */
class arena_resource final : public std::pmr::memory_resource {
public:
    arena_resource(void *buffer, std::size_t bytes, arena_kind kind, const char *owner, bool shared = false) noexcept
        : terminal_(owner, "the arena of this instance is exhausted: raise memory.pmr_bytes in the model"),
          mono_(buffer, bytes, &terminal_), kind_(kind), capacity_(bytes)
    {
        if (kind_ == arena_kind::pool) {
            pool_ = new (pool_storage_) std::pmr::unsynchronized_pool_resource(pool_options_for(bytes), &mono_);
        }
        shared_ = shared && wf_osal_lock_init(&lock_) == WF_OK;
    }
    ~arena_resource() override
    {
        if (pool_ != nullptr) {
            pool_->~unsynchronized_pool_resource();
        }
        if (shared_) {
            wf_osal_lock_destroy(&lock_);
        }
    }
    arena_resource(const arena_resource &) = delete;
    arena_resource &operator=(const arena_resource &) = delete;

    std::size_t capacity() const noexcept { return capacity_; }
    std::size_t in_use() const noexcept { const guard locked(*this); return in_use_; }   // bytes held by containers now
    std::size_t peak() const noexcept { const guard locked(*this); return peak_; }       // most bytes held at once
    std::uint64_t allocations() const noexcept { const guard locked(*this); return allocations_; }
    arena_kind kind() const noexcept { return kind_; }
    bool shared() const noexcept { return shared_; }

private:
    std::pmr::memory_resource &inner() noexcept
    {
        return pool_ != nullptr ? static_cast<std::pmr::memory_resource &>(*pool_) : mono_;
    }
    struct guard {
        explicit guard(const arena_resource &a) noexcept : a_(a)
        {
            if (a_.shared_) {
                wf_osal_lock_acquire(&a_.lock_);
            }
        }
        ~guard()
        {
            if (a_.shared_) {
                wf_osal_lock_release(&a_.lock_);
            }
        }
        guard(const guard &) = delete;
        guard &operator=(const guard &) = delete;
        const arena_resource &a_;
    };
    void *do_allocate(std::size_t bytes, std::size_t align) override
    {
        const guard locked(*this);
        void *p = inner().allocate(bytes, align);
        allocations_++;
        in_use_ += bytes;
        if (in_use_ > peak_) {
            peak_ = in_use_;
        }
        return p;
    }
    void do_deallocate(void *p, std::size_t bytes, std::size_t align) override
    {
        const guard locked(*this);
        inner().deallocate(p, bytes, align);
        in_use_ -= (bytes <= in_use_) ? bytes : in_use_;
    }
    bool do_is_equal(const std::pmr::memory_resource &other) const noexcept override { return this == &other; }

    exhausted_resource terminal_;
    std::pmr::monotonic_buffer_resource mono_;
    alignas(std::pmr::unsynchronized_pool_resource) unsigned char pool_storage_[sizeof(std::pmr::unsynchronized_pool_resource)];
    std::pmr::unsynchronized_pool_resource *pool_ = nullptr;
    arena_kind kind_;
    std::size_t capacity_;
    std::size_t in_use_ = 0;
    std::size_t peak_ = 0;
    std::uint64_t allocations_ = 0;
    bool shared_ = false;
    mutable wf_osal_lock lock_{};
};

}  // namespace pmr
}  // namespace wf

#endif /* WF_PMR_HPP */
