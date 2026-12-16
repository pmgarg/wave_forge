// Review 04, B1: wf_sca::ApplicationManager drives start, stop and releaseObject of the
// application through each component's wf_sca::Resource adapter, over a hand-written wf_app
// linked with the real runtime. Checked here:
//   - start calls Resource::start of every component once, in start order (LifecycleCalls);
//   - stop calls Resource::stop of every running component once, in reverse start order;
//   - start is all or nothing: when a component fails, the ones this call started are stopped
//     again through their adapters, a component that was already running stays running;
//   - releaseObject stops and releases through the adapters; a component without a given
//     adapter goes through a GenericResource (no counts, same runtime effect);
//   - a stop through one component's adapter changes the runtime state the manager sees;
//   - STOP-BUG: a stop that the component refuses does not block releaseObject, of the component
//     (Resource) or of the application (ApplicationManager); a refused stop is not asked again.
// Built and run by tests/sca/test_sca_lifecycle.py.
#include <cstdio>
#include <cstring>

#include "wf_sca/ApplicationManager.hpp"
#include "wf_sca/Device.hpp"

namespace {

int g_failures = 0;

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

struct Fake {
    int starts;
    int stops;
    int releases;
    bool fail_start;
    bool fail_stop;   // STOP-BUG: the stop operation refuses (as an on_stop returning an error)
};

wf_status ok(void *) { return WF_OK; }
wf_status start(void *self) {
    Fake *fake = static_cast<Fake *>(self);
    if (fake->fail_start) {
        return WF_IO;
    }
    ++fake->starts;
    return WF_OK;
}
wf_status stop(void *self) {
    Fake *fake = static_cast<Fake *>(self);
    ++fake->stops;   // every call, also a refused one
    return fake->fail_stop ? WF_IO : WF_OK;
}
wf_status release(void *self) {
    ++static_cast<Fake *>(self)->releases;
    return WF_OK;
}
wf_status configure(void *, std::uint32_t, const void *, std::size_t) { return WF_INVALID; }
wf_status query(void *, std::uint32_t, void *, std::size_t, std::size_t *) { return WF_INVALID; }

const wf_component_ops k_ops = {ok, configure, query, start, stop, release, nullptr};

Fake g_state[3] = {};
wf_component g_comp[3];
wf_component *g_components[3] = {&g_comp[0], &g_comp[1], &g_comp[2]};
wf_connection g_connections[1];
wf_app g_app;

void setUp() {
    const char *ids[3] = {"dev", "first", "second"};
    for (int i = 0; i < 3; ++i) {
        g_comp[i].identifier = ids[i];
        g_comp[i].component_type = ids[i];
        g_comp[i].kind = i == 0 ? WF_KIND_DEVICE : WF_KIND_APPLICATION;
        g_comp[i].ops = &k_ops;
        g_comp[i].self = &g_state[i];
    }
    g_connections[0].id = "c_far";   // the sender is in another process: only the state is kept here
    g_connections[0].from_instance = "far";
    g_connections[0].from_port = "out";
    g_connections[0].to_instance = "second";
    g_connections[0].to_port = "in";
    g_connections[0].conn = nullptr;
    g_app.name = "b1";
    g_app.components = g_components;
    g_app.count = 3;
    g_app.connections = g_connections;
    g_app.connection_count = 1;
}

// STOP-BUG: a second application whose components refuse their stop on demand.
Fake g2_state[3] = {};
wf_component g2_comp[3];
wf_component *g2_components[3] = {&g2_comp[0], &g2_comp[1], &g2_comp[2]};
wf_app g2_app;

void setUpRefusing() {
    const char *ids[3] = {"a", "b", "c"};
    for (int i = 0; i < 3; ++i) {
        g2_comp[i].identifier = ids[i];
        g2_comp[i].component_type = ids[i];
        g2_comp[i].kind = WF_KIND_APPLICATION;
        g2_comp[i].ops = &k_ops;
        g2_comp[i].self = &g2_state[i];
    }
    g2_app.name = "stop_bug";
    g2_app.components = g2_components;
    g2_app.count = 3;
}

bool all(wf_lifecycle_state state) {
    for (wf_component *c : g_components) {
        if (wf_component_state(c) != state) {
            return false;
        }
    }
    return true;
}

}  // namespace

int main() {
    CHECK(wf_runtime_init() == WF_OK);
    setUp();
    static wf_sca::GenericDevice dev(g_app, "dev");
    static wf_sca::GenericResource first(g_app, "first");
    static wf_sca::GenericResource second(g_app, "second");
    static wf_sca::Resource *const adapters[3] = {&dev, &first, &second};
    static wf_sca::ApplicationManager manager(g_app, "second", adapters, 3);
    static wf_sca::ApplicationManager bare(g_app, "second");   // no adapters: GenericResource per call

    CHECK(manager.initialize() == CF::Status::OK && all(WF_STATE_INITIALIZED));

    // ---- start: once per adapter, in start order -----------------------------------------------
    CHECK(manager.start() == CF::Status::OK && manager.started() && all(WF_STATE_RUNNING));
    for (wf_sca::Resource *r : adapters) {
        CHECK(r->lifecycleCalls().start == 1 && r->lifecycleCalls().stop == 0);
    }
    CHECK(dev.lifecycleCalls().lastStart < first.lifecycleCalls().lastStart);
    CHECK(first.lifecycleCalls().lastStart < second.lifecycleCalls().lastStart);
    CHECK(g_state[0].starts == 1 && g_state[1].starts == 1 && g_state[2].starts == 1);
    std::printf("start\n");

    // ---- one component through its own adapter: the manager sees the runtime state -----------
    CHECK(first.stop() == CF::Status::OK && wf_component_state(&g_comp[1]) == WF_STATE_STOPPED);
    CHECK(!manager.started());
    CHECK(manager.start() == CF::Status::OK && manager.started());   // starts only `first` again
    CHECK(g_state[0].starts == 1 && g_state[1].starts == 2 && g_state[2].starts == 1);
    CHECK(dev.lifecycleCalls().start == 2 && first.lifecycleCalls().start == 2);   // every adapter was called
    std::printf("component\n");

    // ---- stop: once per running component, in reverse start order -------------------------------
    const std::uint32_t stops_before = first.lifecycleCalls().stop;
    CHECK(manager.stop() == CF::Status::OK && all(WF_STATE_STOPPED));
    CHECK(first.lifecycleCalls().stop == stops_before + 1 && dev.lifecycleCalls().stop == 1 && second.lifecycleCalls().stop == 1);
    CHECK(second.lifecycleCalls().lastStop < first.lifecycleCalls().lastStop);
    CHECK(first.lifecycleCalls().lastStop < dev.lifecycleCalls().lastStop);
    CHECK(manager.stop() == CF::Status::OK && dev.lifecycleCalls().stop == 1);   // nothing running: no call
    std::printf("stop\n");

    // ---- start is all or nothing; an already running component stays running --------------------
    CHECK(first.start() == CF::Status::OK);
    g_state[2].fail_start = true;
    CHECK(manager.start() == CF::Status::START_ERROR && manager.lastRuntimeStatus() == WF_IO);
    CHECK(wf_component_state(&g_comp[0]) == WF_STATE_STOPPED);   // started by the call, stopped again
    CHECK(wf_component_state(&g_comp[1]) == WF_STATE_RUNNING);   // running before the call: left running
    CHECK(wf_component_state(&g_comp[2]) == WF_STATE_FAILED);
    CHECK(dev.lifecycleCalls().stop == 2 && first.lifecycleCalls().stop == stops_before + 1);
    CHECK(manager.start() == CF::Status::START_ERROR && manager.lastRuntimeStatus() == WF_STATE);   // FAILED: refused
    std::printf("rollback\n");

    // ---- releaseObject without adapters: GenericResource, same runtime effect --------------------
    const std::uint32_t releases_before = first.lifecycleCalls().release;
    CHECK(bare.releaseObject() == CF::Status::OK && all(WF_STATE_RELEASED));
    CHECK(first.lifecycleCalls().release == releases_before);   // not through the counted adapter
    CHECK(g_state[0].releases == 1 && g_state[1].releases == 1 && g_state[2].releases == 1);
    CHECK(!g_connections[0].connected);
    CHECK(bare.releaseObject() == CF::Status::RELEASE_ERROR && bare.lastRuntimeStatus() == WF_STATE);
    std::printf("releaseObject\n");

    // ---- STOP-BUG: a refused stop does not block releaseObject ---------------------------------
    setUpRefusing();
    static wf_sca::GenericResource ra(g2_app, "a");
    static wf_sca::GenericResource rb(g2_app, "b");
    static wf_sca::GenericResource rc(g2_app, "c");
    static wf_sca::Resource *const adapters2[3] = {&ra, &rb, &rc};
    static wf_sca::ApplicationManager manager2(g2_app, "c", adapters2, 3);
    CHECK(manager2.initialize() == CF::Status::OK && manager2.start() == CF::Status::OK && manager2.started());
    // one component: the stop is refused, the component stays started; its release works
    g2_state[1].fail_stop = true;
    CHECK(rb.stop() == CF::Status::STOP_ERROR && rb.lastRuntimeStatus() == WF_IO);
    CHECK(wf_component_state(&g2_comp[1]) == WF_STATE_RUNNING && wf_component_stop_failed(&g2_comp[1]));
    CHECK(rb.releaseObject() == CF::Status::OK && wf_component_state(&g2_comp[1]) == WF_STATE_RELEASED);
    CHECK(g2_state[1].stops == 1 && g2_state[1].releases == 1);   // the refused stop is not asked again
    // releaseObject of a started component whose stop is refused: one stop, then the release
    g2_state[2].fail_stop = true;
    CHECK(rc.releaseObject() == CF::Status::OK && wf_component_state(&g2_comp[2]) == WF_STATE_RELEASED);
    CHECK(g2_state[2].stops == 1 && g2_state[2].releases == 1);
    // the application: its stop fails, its releaseObject releases everything that is left
    g2_state[0].fail_stop = true;
    CHECK(manager2.stop() == CF::Status::STOP_ERROR && manager2.lastRuntimeStatus() == WF_IO);
    CHECK(wf_component_state(&g2_comp[0]) == WF_STATE_RUNNING);
    CHECK(manager2.releaseObject() == CF::Status::OK && manager2.lastRuntimeStatus() == WF_OK);
    CHECK(wf_component_state(&g2_comp[0]) == WF_STATE_RELEASED && g2_state[0].releases == 1);
    CHECK(g2_state[0].stops == 1);                                 // not asked again
    std::printf("refused stop\n");

    std::printf("RESULT %s\n", g_failures == 0 ? "ok" : "failed");
    return g_failures == 0 ? 0 : 1;
}
