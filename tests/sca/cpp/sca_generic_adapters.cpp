// The model-independent adapters (wf_sca::GenericResource, wf_sca::GenericDevice,
// wf_sca::ApplicationManager) over a hand-written wf_app, linked with the real runtime.
// It covers what the showcase walk cannot reach in one process:
//   - a connection whose sending end is in another process (wf_connection::conn == NULL):
//     connect and disconnect record the state and return STATICALLY_CONNECTED, not OK;
//   - a life-cycle call that the runtime refuses (wrong state) is reported with the status
//     of its operation and lastRuntimeStatus() == WF_STATE, and changes nothing;
//   - allocateCapacity with several properties gives back what it allocated when a later
//     property cannot be allocated.
// Built and run by tests/sca/test_sca_integration.py.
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
    std::uint32_t channels;   // allocation property
    std::uint16_t slots;      // allocation property
    int starts;
};

wf_status ok(void *) { return WF_OK; }
wf_status start(void *self) {
    ++static_cast<Fake *>(self)->starts;
    return WF_OK;
}
wf_status configure(void *, std::uint32_t, const void *, std::size_t) { return WF_INVALID; }
wf_status query(void *self, std::uint32_t index, void *value, std::size_t cap, std::size_t *bytes) {
    Fake *fake = static_cast<Fake *>(self);
    if (index == 0 && cap >= sizeof fake->channels) {
        std::memcpy(value, &fake->channels, sizeof fake->channels);
        *bytes = sizeof fake->channels;
        return WF_OK;
    }
    if (index == 1 && cap >= sizeof fake->slots) {
        std::memcpy(value, &fake->slots, sizeof fake->slots);
        *bytes = sizeof fake->slots;
        return WF_OK;
    }
    return WF_INVALID;
}

const wf_component_ops k_ops = {ok, configure, query, start, ok, ok, nullptr};

wf_property_desc g_properties[2];
Fake g_sink_state = {4u, 1u, 0};
Fake g_source_state = {0u, 0u, 0};
wf_component g_sink;
wf_component g_source;
wf_component *g_components[2] = {&g_sink, &g_source};
// One connection of a two-process deployment, seen from the receiving process: the sink is
// here, the sender ("far") is not, so there is no wf_conn in this process.
wf_connection g_connections[1];
wf_app g_app;

void setUp() {
    g_properties[0].id = "channels";
    g_properties[0].type = WF_T_U32;
    g_properties[0].readonly = true;
    g_properties[0].bytes = sizeof(std::uint32_t);
    g_properties[0].kinds = WF_PK_ALLOCATION | WF_PK_QUERY;
    g_properties[1].id = "slots";
    g_properties[1].type = WF_T_U16;
    g_properties[1].readonly = true;
    g_properties[1].bytes = sizeof(std::uint16_t);
    g_properties[1].kinds = WF_PK_ALLOCATION | WF_PK_QUERY;

    g_sink.identifier = "sink";
    g_sink.component_type = "Sink";
    g_sink.kind = WF_KIND_DEVICE;
    g_sink.ops = &k_ops;
    g_sink.self = &g_sink_state;
    g_sink.properties = g_properties;
    g_sink.property_count = 2;
    g_source.identifier = "source";
    g_source.component_type = "Source";
    g_source.kind = WF_KIND_APPLICATION;
    g_source.ops = &k_ops;
    g_source.self = &g_source_state;

    g_connections[0].id = "c_far";
    g_connections[0].from_instance = "far";
    g_connections[0].from_port = "out";
    g_connections[0].to_instance = "sink";
    g_connections[0].to_port = "in";
    g_connections[0].conn = nullptr;

    g_app.name = "generic";
    g_app.components = g_components;
    g_app.count = 2;
    g_app.connections = g_connections;
    g_app.connection_count = 1;
}

}  // namespace

int main() {
    CHECK(wf_runtime_init() == WF_OK);
    setUp();
    static wf_sca::GenericDevice sink(g_app, "sink");
    static wf_sca::GenericResource source(g_app, "source");
    static wf_sca::GenericResource nobody(g_app, "nobody");
    static wf_sca::ApplicationManager manager(g_app, "source");
    CHECK(sink.bound() && source.bound() && !nobody.bound());
    CHECK(nobody.initialize() == CF::Status::INVALID_OBJECT_REFERENCE);

    // ---- a refused life-cycle call: reported, cause readable, nothing changed -------------
    CHECK(source.start() == CF::Status::START_ERROR);          // NEW: start is refused
    CHECK(source.lastRuntimeStatus() == WF_STATE && g_source_state.starts == 0);
    CHECK(source.state() == WF_STATE_NEW);
    CHECK(manager.initialize() == CF::Status::OK);
    CHECK(source.initialize() == CF::Status::INITIALIZE_ERROR);   // already initialised
    CHECK(source.lastRuntimeStatus() == WF_STATE && source.state() == WF_STATE_INITIALIZED);
    CHECK(source.start() == CF::Status::OK && g_source_state.starts == 1 && source.started());
    CHECK(source.start() == CF::Status::OK && g_source_state.starts == 1);   // started: no second call
    std::printf("lifecycle\n");

    // ---- a connection whose sending end is in another process ------------------------------
    CHECK(manager.connected("c_far"));          // connected by initialize
    const CF::PortAccessor::ConnectionIdType far_id = {"c_far", "in"};
    const CF::PortAccessor::Disconnections off = {&far_id, 1};
    CF::Status status = sink.disconnectPorts(off);
    CHECK(status == CF::Status::STATICALLY_CONNECTED && CF::succeeded(status));
    CHECK(!sink.connected("c_far") && !manager.connected("c_far"));      // the state is recorded
    CF::PortAccessor::ConnectionType entry = {{"c_far", nullptr}, {nullptr, nullptr, nullptr}};
    const CF::PortAccessor::Connections on = {&entry, 1, 1};
    status = manager.connectUsesPorts(on);
    CHECK(status == CF::Status::STATICALLY_CONNECTED && manager.connected("c_far"));
    const CF::PortAccessor::ConnectionIdType by_id = {"c_far", nullptr};
    const CF::PortAccessor::Disconnections off_by_id = {&by_id, 1};
    CHECK(manager.disconnectPorts(off_by_id) == CF::Status::STATICALLY_CONNECTED && !manager.connected("c_far"));
    const CF::PortAccessor::Disconnections all = {nullptr, 0};
    CHECK(manager.connectUsesPorts(on) == CF::Status::STATICALLY_CONNECTED);
    CHECK(sink.disconnectPorts(all) == CF::Status::STATICALLY_CONNECTED && !sink.connected("c_far"));
    const CF::PortAccessor::ConnectionIdType unknown = {"c_none", "in"};
    const CF::PortAccessor::Disconnections bad = {&unknown, 1};
    CHECK(sink.disconnectPorts(bad) == CF::Status::INVALID_PORT);
    std::printf("remote connection\n");

    // ---- allocateCapacity with several properties is all or nothing ---------------------------
    {
        CF::DataType items[2] = {};
        items[0].id = "channels";
        items[0].type = CF::PropertyType::ULONG;
        items[0].value.ulong_value = 3;          // 3 of 4: available
        items[1].id = "slots";
        items[1].type = CF::PropertyType::USHORT;
        items[1].value.ushort_value = 2;         // 2 of 1: not available
        CF::Properties request = {items, 2, 2};
        bool allocated = true;
        CHECK(sink.allocateCapacity(request, allocated) == CF::Status::OK && !allocated);
        CHECK(sink.usageState() == CF::CapacityManagement::IDLE);   // the 3 channels were given back
        items[1].value.ushort_value = 1;
        CHECK(sink.allocateCapacity(request, allocated) == CF::Status::OK && allocated);
        CHECK(sink.usageState() == CF::CapacityManagement::ACTIVE);  // one channel is left
        items[0].value.ulong_value = 1;
        CF::Properties one = {items, 1, 1};
        CHECK(sink.allocateCapacity(one, allocated) == CF::Status::OK && allocated);
        CHECK(sink.usageState() == CF::CapacityManagement::BUSY);
        items[0].value.ulong_value = 4;
        CHECK(sink.deallocateCapacity(request) == CF::Status::OK);
        CHECK(sink.usageState() == CF::CapacityManagement::IDLE);
        items[1].id = "no_such_property";
        CHECK(sink.allocateCapacity(request, allocated) == CF::Status::INVALID_CAPACITY && !allocated);
        CHECK(sink.usageState() == CF::CapacityManagement::IDLE);   // rolled back again
    }
    std::printf("capacity\n");

    // ---- WP-B: PRODUCER_LOG_LEVEL without a component property goes to the log service -------
    {
        struct {
            std::uint32_t count;
            std::uint16_t items[2];
        } levels = {2, {WF_LOG_FAILURE_ALARM, WF_LOG_ADMINISTRATIVE_EVENT}};
        CF::DataType item = {};
        item.id = "PRODUCER_LOG_LEVEL";
        item.type = CF::PropertyType::SEQUENCE;
        item.data = &levels;
        item.bytes = sizeof levels;
        CF::Properties one = {&item, 1, 1};
        CHECK(source.configure(one) == CF::Status::OK);
        CHECK(wf_logsvc_level_enabled("source", WF_LOG_ADMINISTRATIVE_EVENT));
        CHECK(!wf_logsvc_level_enabled("source", WF_LOG_STATISTIC_REPORT));
        CHECK(wf_logl(WF_LOG_STATISTIC_REPORT, "source", "dropped") == WF_DROPPED);   // SCA421
        levels = {};
        CHECK(source.query(one) == CF::Status::OK && levels.count == 2);
        CHECK(levels.items[0] == WF_LOG_FAILURE_ALARM && levels.items[1] == WF_LOG_ADMINISTRATIVE_EVENT);
        item.type = CF::PropertyType::USHORT;
        item.data = nullptr;
        item.bytes = 0;
        item.value.ushort_value = WF_LOG_STATISTIC_REPORT;                          // levels 1..9
        CHECK(source.configure(one) == CF::Status::OK);
        CHECK(wf_logsvc_level_enabled("source", WF_LOG_STATISTIC_REPORT));
        CHECK(!wf_logsvc_level_enabled("source", WF_LOG_PROGRAMMER_DEBUG1));
    }
    std::printf("producer log level\n");

    CHECK(manager.releaseObject() == CF::Status::OK);
    CHECK(source.state() == WF_STATE_RELEASED && !source.started());
    wf_runtime_shutdown();
    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }
    std::printf("RESULT ok\n");
    return 0;
}
