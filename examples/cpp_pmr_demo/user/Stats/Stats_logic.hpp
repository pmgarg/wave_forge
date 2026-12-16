/* Component Stats: C++ logic shared by the Linux and the RTOS implementation.
 *
 * Every container is a std::pmr container on mr(), the static arena of the instance
 * (memory.pmr_bytes in the model). Capacity is reserved once, in on_initialize (before
 * the heap guard is armed, but from the arena anyway); the handler then only reuses it, so
 * it also works on the RTOS variant, whose arena is a monotonic_buffer_resource that never
 * reuses freed memory. */
#ifndef STATS_LOGIC_HPP
#define STATS_LOGIC_HPP

#include <algorithm>
#include <charconv>
#include <cstdint>
#include <cstring>
#include <memory_resource>
#include <string>
#include <vector>

#include "Stats.hpp"

class StatsLogic : public wf_gen::Stats_base {
public:
    static constexpr std::size_t kWindowMax = 256u;
    static constexpr std::size_t kLabelMax = sizeof(Summary::label);

    StatsLogic(::Stats *self, wf::pmr::arena_resource *arena) noexcept
        : Stats_base(self, arena), window_(mr()), scratch_(mr()), label_(mr())
    {
    }

    wf_status on_initialize() noexcept
    {
        state().dropped = 0u;
        processed_ = 0u;
        window_.reserve(kWindowMax);
        scratch_.reserve(kWindowMax);
        label_.reserve(kLabelMax);
        return WF_OK;
    }

    /* next.get_window() is the value asked for; get_window() is still the current one. */
    wf_status on_configure(uint32_t prop_index, const wf_gen::Stats_view &next) noexcept
    {
        if (prop_index == STATS_PROP_WINDOW) {
            const uint16_t w = next.get_window();
            return (w >= 1u && w <= kWindowMax) ? WF_OK : WF_INVALID;
        }
        return WF_OK;
    }

    void on_in(const Reading &msg) noexcept
    {
        const std::size_t window = get_window();

        if (window_.size() >= window) {   // make room first: the size never exceeds the reserved capacity
            window_.erase(window_.begin(), window_.begin() + static_cast<std::ptrdiff_t>(window_.size() - window + 1u));
        }
        window_.push_back(msg.value);   // no allocation: capacity kWindowMax was reserved
        scratch_.assign(window_.begin(), window_.end());
        const std::size_t mid = scratch_.size() / 2u;
        std::nth_element(scratch_.begin(), scratch_.begin() + static_cast<std::ptrdiff_t>(mid), scratch_.end());
        int64_t sum = 0;
        for (const int32_t v : window_) {
            sum += v;
        }
        const auto count = static_cast<uint32_t>(window_.size());
        const int32_t median = scratch_[mid];
        const auto mean = static_cast<int32_t>(sum / static_cast<int64_t>(count));

        label_.assign("n=");
        append_number(count);
        label_.append(" median=");
        append_number(median);
        label_.append(" mean=");
        append_number(mean);

        if (get_heap_probe()) {
            heap_probe();
        }

        Summary *out = nullptr;
        if (out_loan(&out) == WF_OK) {
            std::memset(out, 0, sizeof *out);
            out->seq = msg.seq;
            out->count = count;
            out->median = median;
            out->mean = mean;
            const std::size_t len = std::min(label_.size(), kLabelMax - 1u);
            std::memcpy(out->label, label_.data(), len);
            out->label_len = static_cast<uint16_t>(len);
            if (out_commit(out) != WF_OK) {
                state().dropped++;
            }
        } else {
            state().dropped++;
        }
        processed_++;
        publish();
    }

private:
    template <class T>
    void append_number(T value) noexcept
    {
        char digits[16];
        const auto res = std::to_chars(digits, digits + sizeof digits, value);
        label_.append(digits, static_cast<std::size_t>(res.ptr - digits));
    }

    void publish() noexcept
    {
        set_processed(processed_);
        set_arena_peak(static_cast<uint32_t>(arena().peak()));
    }

    /* The deliberate mistake that property heap_probe switches on: a plain std::vector takes
     * its memory from the global heap (operator new), which the heap guard of `wf test
     * --strict` reports as a violation. The volatile store keeps the compiler from
     * eliding the allocation. */
    void heap_probe() noexcept
    {
        std::vector<int32_t> plain(window_.begin(), window_.end());
        heap_probe_sink = plain.data();
    }

    static inline const void *volatile heap_probe_sink = nullptr;

    std::pmr::vector<int32_t> window_;    // the last `window` readings, oldest first
    std::pmr::vector<int32_t> scratch_;   // copy of the window for nth_element
    std::pmr::string label_;              // "n=<count> median=<m> mean=<m>"
    uint32_t processed_ = 0u;
};

#endif /* STATS_LOGIC_HPP */
