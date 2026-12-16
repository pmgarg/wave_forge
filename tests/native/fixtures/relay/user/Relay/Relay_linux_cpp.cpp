// Test fixture: the Relay component in C++. Standard containers draw from a static
// arena through std::pmr and can never reach the global heap: when the arena is
// exhausted the null upstream resource fails instead of calling operator new.
#include <cstddef>
#include <cstdint>
#include <memory_resource>
#include <new>
#include <vector>

extern "C" {
#include "Relay.h"
}

namespace {

constexpr std::size_t kHistory = 32;

struct Scratch {
    std::byte arena[1024];
    std::pmr::monotonic_buffer_resource pool{arena, sizeof arena, std::pmr::null_memory_resource()};
    std::pmr::vector<std::uint32_t> history{&pool};   // last sequence numbers, a ring of kHistory
};

// One static scratch area for the single C++ relay instance of the test model.
alignas(Scratch) unsigned char g_storage[sizeof(Scratch)];
Scratch *g_scratch = nullptr;

}  // namespace

extern "C" {

wf_status Relay_on_initialize(Relay *self)
{
    Relay_state *s = Relay_state_of(self);

    s->forwarded = 0;
    s->dropped = 0;
    g_scratch = new (g_storage) Scratch();      // placement new: no heap
    g_scratch->history.reserve(kHistory);       // the only allocation, served by the arena
    return WF_OK;
}

wf_status Relay_on_start(Relay *)
{
    return WF_OK;
}

wf_status Relay_on_stop(Relay *self)
{
    return (Relay_state_of(self)->dropped == 0u) ? WF_OK : WF_IO;
}

wf_status Relay_on_release(Relay *)
{
    if (g_scratch != nullptr) {
        g_scratch->~Scratch();
        g_scratch = nullptr;
    }
    return WF_OK;
}

wf_status Relay_on_configure(Relay *, uint32_t)
{
    return WF_OK;
}

void Relay_on_in(Relay *self, const Sample *msg)
{
    Relay_state *s = Relay_state_of(self);
    Sample *out = nullptr;

    if (Relay_out_loan(self, &out) != WF_OK) {
        s->dropped++;
        return;
    }
    *out = *msg;
    out->hops = static_cast<std::uint8_t>(msg->hops + 1u);
    out->value = msg->value + Relay_get_delta(self);
    if (Relay_out_commit(self, out) != WF_OK) {
        s->dropped++;
        return;
    }
    if (g_scratch != nullptr) {
        auto &history = g_scratch->history;
        if (history.size() < kHistory) {
            history.push_back(msg->seq);        // capacity was reserved: no allocation here
        } else {
            history[s->forwarded % kHistory] = msg->seq;
        }
    }
    s->forwarded++;
    Relay_set_forwarded(self, s->forwarded);
}

}  // extern "C"
