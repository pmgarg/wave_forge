// Review 05, S-13 and S-12 (FIX-SCA): the identifier and the thread safety of wf_sca::Resource,
// over a hand-written wf_app linked with the real runtime. Checked here:
//   S-13 (SCA6, SCA77, SCA387, SCA442)
//     - an adapter bound by its instance id reports that id until an identifier is assigned;
//     - assignApplicationIdentifier gives "<instance>:<application name>", kept in the adapter's
//       own fixed storage (the caller's buffer can change afterwards);
//     - an identifier longer than WF_SCA_IDENTIFIER_MAX - 1 is refused and nothing changes;
//     - an adapter constructed with "<instance>:<name>" binds the instance and reports the whole id;
//     - identifiedBy accepts the identifier, the instance id and "<instance>:<anything>" only;
//     - wf_sca::ApplicationManager::adapter finds the adapter by either form, and getComponents
//       reports the assigned identifier; a device keeps its instance (DCD) id.
//   S-12
//     - two threads call configure / query / start / stop on the same adapter many times: every
//       call succeeds (no life-cycle collision is refused by the runtime) and the component's own
//       handlers never run at the same time. Built a second time with -fsanitize=thread, the
//       same program must report no data race.
// Built and run by tests/sca/test_sca_identifier_threads.py.
#include <atomic>
#include <cstdio>
#include <cstring>
#include <thread>

#include "wf_sca/ApplicationManager.hpp"
#include "wf_sca/Device.hpp"

namespace {

std::atomic<int> g_failures{0};

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

// The component's own state, touched only by its handlers: plain fields, so that a second
// handler running at the same time is a data race ThreadSanitizer sees, and `inside` sees it too.
struct Fake {
    std::uint32_t value;
    int inside;
    int overlap;
};

void enter(Fake *f) {
    if (++f->inside != 1) {
        ++f->overlap;
    }
}
void leave(Fake *f) { --f->inside; }

wf_status ok(void *self) {
    Fake *f = static_cast<Fake *>(self);
    enter(f);
    leave(f);
    return WF_OK;
}
wf_status configure(void *self, std::uint32_t, const void *value, std::size_t bytes) {
    Fake *f = static_cast<Fake *>(self);
    enter(f);
    if (bytes == sizeof f->value) {
        std::memcpy(&f->value, value, bytes);
    }
    leave(f);
    return bytes == sizeof f->value ? WF_OK : WF_INVALID;
}
wf_status query(void *self, std::uint32_t, void *value, std::size_t cap, std::size_t *bytes) {
    Fake *f = static_cast<Fake *>(self);
    enter(f);
    const bool fits = cap >= sizeof f->value;
    if (fits) {
        std::memcpy(value, &f->value, sizeof f->value);
        *bytes = sizeof f->value;
    }
    leave(f);
    return fits ? WF_OK : WF_TOO_SMALL;
}

// S-09: test 5 doubles `gain` (its input and its result); any other id is unknown.
wf_status run_test(void *self, std::uint32_t id) {
    Fake *f = static_cast<Fake *>(self);
    if (id != 5u) {
        return WF_INVALID;
    }
    f->value *= 2u;
    return WF_OK;
}

const wf_component_ops k_ops = {ok, configure, query, ok, ok, ok, run_test};
const wf_property_desc k_props[1] = {{"gain", WF_T_U32, false, 4u, WF_PK_CONFIGURE | WF_PK_QUERY, 0u}};

Fake g_state[2] = {};
wf_component g_comp[2];
wf_component *g_components[2] = {&g_comp[0], &g_comp[1]};
wf_app g_app;

void setUp() {
    const char *ids[2] = {"dev", "modem"};
    for (int i = 0; i < 2; ++i) {
        g_comp[i].identifier = ids[i];
        g_comp[i].component_type = ids[i];
        g_comp[i].kind = i == 0 ? WF_KIND_DEVICE : WF_KIND_APPLICATION;
        g_comp[i].ops = &k_ops;
        g_comp[i].self = &g_state[i];
        g_comp[i].properties = k_props;
        g_comp[i].property_count = 1;
    }
    g_app.name = "s13";
    g_app.components = g_components;
    g_app.count = 2;
}

constexpr int k_rounds = 2000;

void hammer(wf_sca::Resource &resource, std::uint32_t seed, std::atomic<int> &refused) {
    for (int n = 0; n < k_rounds; ++n) {
        std::uint32_t value = seed + static_cast<std::uint32_t>(n);
        CF::DataType item{};
        item.id = "gain";
        item.type = CF::PropertyType::ULONG;
        item.value.ulong_value = value;
        item.bytes = sizeof value;
        CF::Properties one{&item, 1, 1};
        if (resource.configure(one) != CF::Status::OK) {
            ++refused;
        }
        CF::DataType out{};
        out.id = "gain";
        CF::Properties back{&out, 1, 1};
        if (resource.query(back) != CF::Status::OK) {
            ++refused;
        }
        if (resource.start() != CF::Status::OK) {
            ++refused;
        }
        (void)resource.started();
        if (resource.stop() != CF::Status::OK) {
            ++refused;
        }
    }
}

}  // namespace

int main() {
    CHECK(wf_runtime_init() == WF_OK);
    setUp();
    static wf_sca::GenericDevice dev(g_app, "dev");
    static wf_sca::GenericResource modem(g_app, "modem");
    static wf_sca::Resource *const adapters[2] = {&dev, &modem};
    static wf_sca::ApplicationManager manager(g_app, "modem", adapters, 2);

    // ---- S-13 ----------------------------------------------------------------------------------
    CHECK(modem.bound() && std::strcmp(modem.identifier(), "modem") == 0);
    CHECK(std::strcmp(modem.instanceId(), "modem") == 0);
    char name[32];
    std::snprintf(name, sizeof name, "%s", "Radio_1");
    CHECK(modem.assignApplicationIdentifier(name));
    std::snprintf(name, sizeof name, "%s", "changed");   // the adapter keeps its own copy
    CHECK(std::strcmp(modem.identifier(), "modem:Radio_1") == 0);
    CHECK(std::strcmp(modem.instanceId(), "modem") == 0);
    char too_long[WF_SCA_IDENTIFIER_MAX + 8];
    std::memset(too_long, 'x', sizeof too_long - 1);
    too_long[sizeof too_long - 1] = '\0';
    CHECK(!modem.setIdentifier(too_long) && !modem.assignApplicationIdentifier(too_long));
    CHECK(!modem.setIdentifier(nullptr) && !modem.setIdentifier(""));
    CHECK(std::strcmp(modem.identifier(), "modem:Radio_1") == 0);
    CHECK(modem.identifiedBy("modem:Radio_1") && modem.identifiedBy("modem") && modem.identifiedBy("modem:Other"));
    CHECK(!modem.identifiedBy("modemx") && !modem.identifiedBy("mode") && !modem.identifiedBy("") &&
          !modem.identifiedBy(nullptr));
    {
        wf_sca::GenericResource by_sca_id(g_app, "modem:Radio_2");
        CHECK(by_sca_id.bound() && by_sca_id.component() == &g_comp[1]);
        CHECK(std::strcmp(by_sca_id.identifier(), "modem:Radio_2") == 0);
        wf_sca::GenericResource unknown(g_app, "nobody:Radio_2");
        CHECK(!unknown.bound());
    }
    CHECK(manager.adapter("modem") == &modem && manager.adapter("modem:Radio_1") == &modem);
    CHECK(manager.adapter("dev") == &dev && std::strcmp(dev.identifier(), "dev") == 0);
    CF::ComponentInfo items[2];
    CF::Components components{items, 0, 2};
    CHECK(manager.getComponents(components) == CF::Status::OK && components.length == 2);
    CHECK(std::strcmp(items[0].identifier, "dev") == 0 && std::strcmp(items[1].identifier, "modem:Radio_1") == 0);
    std::printf("identifier\n");

    // ---- S-08: configure, query and runTest before initialize: the state, not the ids --------
    {
        CF::DataType one = {};
        one.id = "gain";
        one.type = CF::PropertyType::ULONG;
        one.value.ulong_value = 3u;
        CF::Properties list{&one, 1, 1};
        CHECK(modem.query(list) == CF::Status::INVALID_STATE && !one.invalid && modem.lastRuntimeStatus() == WF_STATE);
        CHECK(modem.configure(list) == CF::Status::INVALID_STATE && !one.invalid);
        CF::Properties none{nullptr, 0, 0};
        CHECK(modem.runTest(1u, none) == CF::Status::INVALID_STATE && modem.lastRuntimeStatus() == WF_STATE);
        CHECK(modem.runTest(99u, none) == CF::Status::INVALID_STATE);   // the state is checked first
    }
    std::printf("state\n");

    // ---- S-09: runTest carries testValues (SCA19, SCA21, SCA24) -----------------------------
    CHECK(modem.initialize() == CF::Status::OK);
    {
        CF::DataType values[2] = {};
        values[0].id = "test5.gain";   // the PRF test id form; the bare property id works too
        values[0].type = CF::PropertyType::ULONG;
        values[0].value.ulong_value = 21u;
        values[0].bytes = 4u;
        CF::Properties in{values, 1, 2};
        CHECK(modem.runTest(5u, in) == CF::Status::OK && !values[0].invalid && values[0].value.ulong_value == 42u);
        values[1].id = "no_such_value";
        CF::Properties bad{values, 2, 2};
        values[0].value.ulong_value = 1u;
        CHECK(modem.runTest(5u, bad) == CF::Status::UNKNOWN_PROPERTIES && values[1].invalid);
        CHECK(g_state[1].value == 42u);   // nothing was configured or run
        CF::Properties none{nullptr, 0, 0};
        CHECK(modem.runTest(9u, none) == CF::Status::UNKNOWN_TEST);
    }
    std::printf("testValues\n");

    // ---- S-12 ----------------------------------------------------------------------------------
    CHECK(modem.serialised() && dev.serialised());
    std::atomic<int> refused{0};
    std::thread a([&]() { hammer(modem, 1000u, refused); });
    std::thread b([&]() { hammer(modem, 900000u, refused); });
    a.join();
    b.join();
    CHECK(refused.load() == 0);
    CHECK(g_state[1].overlap == 0 && g_state[1].inside == 0);
    CHECK(modem.lifecycleCalls().start == 2u * k_rounds && modem.lifecycleCalls().stop == 2u * k_rounds);
    CHECK(modem.releaseObject() == CF::Status::OK);
    {   // S-08: after releaseObject the object is gone; the runtime still holds the last value
        CF::DataType one = {};
        one.id = "gain";
        one.type = CF::PropertyType::ULONG;
        CF::Properties list{&one, 1, 1};
        CHECK(modem.query(list) == CF::Status::INVALID_STATE && !one.invalid);
        CHECK(modem.configure(list) == CF::Status::INVALID_STATE);
        CF::Properties none{nullptr, 0, 0};
        CHECK(modem.runTest(1u, none) == CF::Status::INVALID_STATE);
        std::uint32_t raw = 0;
        CHECK(wf_app_query(&g_app, "modem", "gain", &raw, sizeof raw, nullptr) == WF_OK);
    }
    std::printf("threads %d\n", 2 * k_rounds);

    std::printf("RESULT %s\n", g_failures.load() == 0 ? "ok" : "failed");
    return g_failures.load() == 0 ? 0 : 1;
}
