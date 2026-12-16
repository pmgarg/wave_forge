// Checks of the generated EventConnections.cpp (SCA-REST, SCA88, SCA89), compiled by
// tests/sca_framework/test_fw_event_connections.py with the EventConnections.cpp of a model whose
// event connections go through event channels, and linked with the runtime built for it.
//
// Expected table (generated): at least one local supplier half and one local consumer half; at
// least one half on a channel that does not exist at start-up.
//
// Prints "CHECK <text> OK|FAILED" lines and one "EVENT_CHECK_RESULT {json}" line.
#include <cstdio>
#include <cstring>

#include "wf_sca/EventConnections.hpp"

namespace ec = wf_sca::framework::eventconn;

namespace {

unsigned g_checks = 0, g_failed = 0;

void check(bool ok, const char *text) {
    g_checks++;
    g_failed += ok ? 0u : 1u;
    std::printf("CHECK %s %s\n", text, ok ? "OK" : "FAILED");
}

std::size_t localCount() {
    std::size_t n = 0;
    for (std::size_t i = 0; i < ec::tables().count; i++) {
        n += ec::tables().entries[i].local ? 1u : 0u;
    }
    return n;
}

bool allConnected() {
    for (std::size_t i = 0; i < ec::tables().count; i++) {
        const ec::Entry &e = ec::tables().entries[i];
        if (e.local != ec::isConnected(i)) {
            return false;
        }
        if (e.local && e.role == ec::Role::CONSUMER && !wf_event_consumer_connected(e.channel, e.id)) {
            return false;
        }
    }
    return true;
}

bool noneConnected() {
    for (std::size_t i = 0; i < ec::tables().count; i++) {
        const ec::Entry &e = ec::tables().entries[i];
        if (ec::isConnected(i)) {
            return false;
        }
        if (e.role == ec::Role::CONSUMER && wf_event_channel_exists(e.channel)
            && wf_event_consumer_connected(e.channel, e.id)) {
            return false;
        }
    }
    return true;
}

// The first table entry whose channel does not exist yet, or count.
std::size_t firstMissingChannel() {
    for (std::size_t i = 0; i < ec::tables().count; i++) {
        if (ec::tables().entries[i].local && !wf_event_channel_exists(ec::tables().entries[i].channel)) {
            return i;
        }
    }
    return ec::tables().count;
}

}  // namespace

int main() {
    const ec::Tables &t = ec::tables();
    check(t.count >= 2 && localCount() >= 2, "the table has local halves");
    bool supplier = false, consumer = false;
    for (std::size_t i = 0; i < t.count; i++) {
        supplier = supplier || t.entries[i].role == ec::Role::SUPPLIER;
        consumer = consumer || t.entries[i].role == ec::Role::CONSUMER;
    }
    check(supplier && consumer, "the table has a supplier half and a consumer half");
    check(ec::connectedCount() == 0 && noneConnected(), "nothing connected before connectAll");
    check(ec::disconnectAll() == 0, "disconnectAll before connectAll disconnects nothing");
    check(!ec::isConnected(t.count) && ec::delivered(t.count) == 0 && !ec::channelCreated(t.count),
          "an index past the table is not connected");

    // 1. The channel table of the runtime is full: the first half on a missing channel fails with
    //    WF_EXHAUSTED; the halves before it stay connected until disconnectAll().
    const std::size_t missing = firstMissingChannel();
    check(missing < t.count, "a half names a channel that does not exist yet");
    char names[WF_EVENT_CHANNEL_MAX][32];
    unsigned filled = 0;
    for (unsigned k = 0; k < WF_EVENT_CHANNEL_MAX; k++) {
        std::snprintf(names[k], sizeof names[k], "check_fill_%u", k);
        if (wf_event_channel_create(names[k]) == WF_OK) {
            filled++;
        }
    }
    check(filled > 0 && wf_event_channel_create("check_one_more") == WF_EXHAUSTED, "the runtime's channel table is full");
    const char *failed = nullptr;
    wf_status st = ec::connectAll(failed);
    check(st == WF_EXHAUSTED && failed != nullptr && std::strcmp(failed, t.entries[missing].id) == 0,
          "connectAll with a full channel table -> WF_EXHAUSTED, naming the half");
    check(ec::connectedCount() <= missing, "halves after the failing one are not connected");
    (void)ec::disconnectAll();
    check(ec::connectedCount() == 0 && noneConnected(), "disconnectAll after the failure disconnects everything");
    wf_event_reset();   // removes the extra channels again

    // 2. Normal case: every local half connected, the missing channel created (SCA89).
    st = ec::connectAll(failed);
    check(st == WF_OK && failed == nullptr, "connectAll -> WF_OK");
    check(ec::connectedCount() == localCount() && allConnected(), "every local half is connected");
    check(ec::channelCreated(missing) && wf_event_channel_exists(t.entries[missing].channel),
          "the channel that did not exist was created (SCA89)");
    st = ec::connectAll(failed);
    check(st == WF_OK && ec::connectedCount() == localCount(), "a second connectAll changes nothing");

    // 3. An event pushed on a channel reaches the consumer halves of that channel, and only them.
    for (std::size_t i = 0; i < t.count; i++) {
        const ec::Entry &e = t.entries[i];
        if (!e.local || e.role != ec::Role::CONSUMER) {
            continue;
        }
        std::uint64_t before[64] = {};
        for (std::size_t k = 0; k < t.count && k < 64; k++) {
            before[k] = ec::delivered(k);
        }
        wf_std_event ev = {};
        ev.kind = WF_EVENT_USER;
        ev.user_code = 7;
        check(wf_event_push(e.channel, &ev) == WF_OK, "push on a consumer's channel");
        bool right = true;
        for (std::size_t k = 0; k < t.count && k < 64; k++) {
            const bool same = t.entries[k].role == ec::Role::CONSUMER && t.entries[k].local
                && std::strcmp(t.entries[k].channel, e.channel) == 0;
            right = right && (ec::delivered(k) == before[k] + (same ? 1u : 0u));
        }
        check(right, "the push reached exactly the consumer halves of its channel");
    }

    // 4. disconnectAll breaks everything, in reverse order; a push then reaches no half.
    const std::size_t connected = ec::connectedCount();
    check(ec::disconnectAll() == connected && ec::connectedCount() == 0 && noneConnected(),
          "disconnectAll disconnects every half it connected");
    {
        std::uint64_t total = 0;
        for (std::size_t k = 0; k < t.count; k++) {
            total += ec::delivered(k);
        }
        wf_std_event ev = {};
        ev.kind = WF_EVENT_USER;
        (void)wf_event_push(t.entries[missing].channel, &ev);
        std::uint64_t after = 0;
        for (std::size_t k = 0; k < t.count; k++) {
            after += ec::delivered(k);
        }
        check(after == total, "after disconnectAll a push reaches no half");
    }

    // 5. A consumer id already connected by someone else: WF_STATE, the half is named, and
    //    disconnectAll leaves the foreign registration alone.
    std::size_t consumer_index = t.count;
    for (std::size_t i = 0; i < t.count; i++) {
        if (t.entries[i].local && t.entries[i].role == ec::Role::CONSUMER) {
            consumer_index = i;
            break;
        }
    }
    if (consumer_index < t.count) {
        const ec::Entry &e = t.entries[consumer_index];
        (void)wf_event_channel_create(e.channel);
        check(wf_event_connect_consumer(e.channel, e.id, [](void *, const char *, const wf_std_event *) {}, nullptr) == WF_OK,
              "a foreign consumer with the same id");
        st = ec::connectAll(failed);
        check(st == WF_STATE && failed != nullptr && std::strcmp(failed, e.id) == 0,
              "connectAll with the consumer id taken -> WF_STATE, naming the half");
        (void)ec::disconnectAll();
        check(ec::connectedCount() == 0 && wf_event_consumer_connected(e.channel, e.id),
              "disconnectAll keeps the foreign consumer");
        (void)wf_event_disconnect_consumer(e.channel, e.id);
    }

    // 6. Connect again after a release (a second create()).
    st = ec::connectAll(failed);
    check(st == WF_OK && ec::connectedCount() == localCount() && allConnected(), "connectAll again after disconnectAll");
    (void)ec::disconnectAll();
    check(noneConnected(), "and disconnectAll again");

    std::printf("EVENT_CHECK_RESULT {\"checks\": %u, \"failed\": %u}\n", g_checks, g_failed);
    return g_failed == 0 ? 0 : 1;
}
