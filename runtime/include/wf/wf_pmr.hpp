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
 * handler and then aborts the process. The handler can be replaced with
 * wf::pmr::set_exhausted_handler(); it must not return normally (if it does, abort()).
 *
 * Header-only, C++17. Needs <memory_resource> (libstdc++ 9+, also newlib-based
 * arm-none-eabi toolchains). Nothing here allocates from the global heap. */
#ifndef WF_PMR_HPP
#define WF_PMR_HPP

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <memory_resource>
#include <new>

namespace wf {
namespace pmr {

/* Called when an arena cannot serve a request. owner: the instance (or arena) name. */
using exhausted_handler = void (*)(const char *owner, std::size_t bytes, std::size_t align);

namespace detail {

inline void default_exhausted(const char *owner, std::size_t bytes, std::size_t align)
{
    std::fprintf(stderr, "wf: pmr arena of %s exhausted (request of %zu bytes, alignment %zu); "
                         "raise memory.pmr_bytes in the model\n",
                 owner != nullptr ? owner : "?", bytes, align);
    std::fflush(stderr);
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

/* How many times any arena of this process was exhausted. */
inline std::uint32_t exhaustion_count() noexcept { return detail::exhaustion_counter().load(); }

/* Upstream of every arena: refuses every request and never touches the global heap. */
class exhausted_resource final : public std::pmr::memory_resource {
public:
    explicit exhausted_resource(const char *owner = nullptr) noexcept : owner_(owner) {}
    void set_owner(const char *owner) noexcept { owner_ = owner; }

private:
    void *do_allocate(std::size_t bytes, std::size_t align) override
    {
        detail::exhaustion_counter().fetch_add(1u);
#if defined(__cpp_exceptions) || defined(__EXCEPTIONS)
        (void)bytes;
        (void)align;
        throw std::bad_alloc();
#else
        detail::handler_slot().load()(owner_, bytes, align);
        std::abort();
#endif
    }
    void do_deallocate(void *, std::size_t, std::size_t) override {}
    bool do_is_equal(const std::pmr::memory_resource &other) const noexcept override { return this == &other; }

    const char *owner_;
};

/* Which resource serves the containers of a component. */
enum class arena_kind {
    monotonic,   // monotonic_buffer_resource: fastest; freed memory is reused only after release()
    pool         // unsynchronized_pool_resource over the monotonic arena: freed blocks are reused
};

/* The memory of one component instance: a static buffer, a monotonic resource over it and,
 * optionally, a pool resource on top. Counts what the component asked for. Not thread-safe:
 * use it from the contexts of its own component (one handler runs at a time per context;
 * give each context its own containers or use one context). */
class arena_resource final : public std::pmr::memory_resource {
public:
    arena_resource(void *buffer, std::size_t bytes, arena_kind kind, const char *owner) noexcept
        : terminal_(owner), mono_(buffer, bytes, &terminal_), kind_(kind), capacity_(bytes)
    {
        if (kind_ == arena_kind::pool) {
            pool_ = new (pool_storage_) std::pmr::unsynchronized_pool_resource(&mono_);
        }
    }
    ~arena_resource() override
    {
        if (pool_ != nullptr) {
            pool_->~unsynchronized_pool_resource();
        }
    }
    arena_resource(const arena_resource &) = delete;
    arena_resource &operator=(const arena_resource &) = delete;

    std::size_t capacity() const noexcept { return capacity_; }
    std::size_t in_use() const noexcept { return in_use_; }      // bytes held by containers now
    std::size_t peak() const noexcept { return peak_; }          // most bytes held at once
    std::uint64_t allocations() const noexcept { return allocations_; }
    arena_kind kind() const noexcept { return kind_; }

private:
    std::pmr::memory_resource &inner() noexcept
    {
        return pool_ != nullptr ? static_cast<std::pmr::memory_resource &>(*pool_) : mono_;
    }
    void *do_allocate(std::size_t bytes, std::size_t align) override
    {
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
};

}  // namespace pmr
}  // namespace wf

#endif /* WF_PMR_HPP */
