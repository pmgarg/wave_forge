// Drives a fake wf_component through the generated MacScheduler_Resource adapter and checks
// that every SCA operation reached the runtime operation it is mapped to.
//
// Self-contained: the wf_component and its ops are stubs defined here, and the adapter
// references no wf_ function, so no runtime library is linked. Built and run by
// tests/sca/test_sca_code.py with -fno-exceptions -fno-rtti.
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "MacScheduler_sca.hpp"

namespace {

int g_failures = 0;

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

// The fake component: what a generated <Component>_gen.c object would hold.
struct Fake {
    int initialize_calls = 0;
    int configure_calls = 0;
    int query_calls = 0;
    int start_calls = 0;
    int stop_calls = 0;
    int release_calls = 0;
    int test_calls = 0;
    std::uint32_t last_test = 0;
    std::uint32_t slot_budget = 4;   // read-write, index 0
    std::uint32_t slots = 17;        // read-only, index 1
    wf_status fail_start = WF_OK;
};

wf_status fake_initialize(void *self) {
    static_cast<Fake *>(self)->initialize_calls++;
    return WF_OK;
}

wf_status fake_configure(void *self, uint32_t prop_index, const void *value, size_t bytes) {
    Fake *f = static_cast<Fake *>(self);
    f->configure_calls++;
    if (prop_index != 0u || bytes != sizeof(std::uint32_t)) {
        return WF_INVALID;
    }
    std::memcpy(&f->slot_budget, value, sizeof(f->slot_budget));
    return WF_OK;
}

wf_status fake_query(void *self, uint32_t prop_index, void *value, size_t cap, size_t *bytes) {
    Fake *f = static_cast<Fake *>(self);
    f->query_calls++;
    if (prop_index > 1u || cap < sizeof(std::uint32_t)) {
        return WF_INVALID;
    }
    const std::uint32_t v = prop_index == 0u ? f->slot_budget : f->slots;
    std::memcpy(value, &v, sizeof(v));
    *bytes = sizeof(v);
    return WF_OK;
}

wf_status fake_start(void *self) {
    Fake *f = static_cast<Fake *>(self);
    f->start_calls++;
    return f->fail_start;
}

wf_status fake_stop(void *self) {
    static_cast<Fake *>(self)->stop_calls++;
    return WF_OK;
}

wf_status fake_release(void *self) {
    static_cast<Fake *>(self)->release_calls++;
    return WF_OK;
}

wf_status fake_run_test(void *self, uint32_t test_id) {
    Fake *f = static_cast<Fake *>(self);
    f->test_calls++;
    f->last_test = test_id;
    return test_id == 1u ? WF_OK : WF_INVALID;
}

const wf_component_ops k_ops = {fake_initialize, fake_configure, fake_query, fake_start,
                                fake_stop,       fake_release,   fake_run_test};

const wf_property_desc k_props[] = {
    {"slot_budget", WF_T_U32, false, 4u},
    {"slots", WF_T_U32, true, 4u},
};

}  // namespace

int main() {
    Fake fake;
    wf_component component = {};
    component.identifier = "mac";
    component.component_type = "MacScheduler";
    component.kind = WF_KIND_APPLICATION;
    component.ops = &k_ops;
    component.self = &fake;
    component.properties = k_props;
    component.property_count = 2u;
    component.state = WF_STATE_NEW;

    MacScheduler_Resource resource(component);

    // The adapter is usable through each SCA interface on its own.
    CF::ComponentIdentifier &identifier = resource;
    CF::LifeCycle &life_cycle = resource;
    CF::ControllableInterface &controllable = resource;
    CF::PropertySet &property_set = resource;
    CF::TestableInterface &testable = resource;
    CF::PortAccessor &port_accessor = resource;

    // ---- ComponentIdentifier
    CHECK(std::strcmp(identifier.identifier(), "mac") == 0);

    // ---- operations before initialize are refused without reaching the component
    CHECK(controllable.start() == CF::Status::START_ERROR);
    CHECK(fake.start_calls == 0);
    CHECK(life_cycle.releaseObject() == CF::Status::RELEASE_ERROR);
    CHECK(fake.release_calls == 0);

    // ---- LifeCycle::initialize
    CHECK(life_cycle.initialize() == CF::Status::OK);
    CHECK(fake.initialize_calls == 1);
    CHECK(component.state == WF_STATE_INITIALIZED);
    CHECK(life_cycle.initialize() == CF::Status::INITIALIZE_ERROR);   // only once
    CHECK(fake.initialize_calls == 1);

    // ---- PropertySet::configure of a read-write property, then query it back
    CF::DataType one[1] = {};
    one[0].id = MacScheduler_Resource::PROP_SLOT_BUDGET;
    one[0].type = CF::PropertyType::ULONG;
    one[0].value.ulong_value = 12u;
    CF::Properties props = {one, 1, 1};
    CHECK(property_set.configure(props) == CF::Status::OK);
    CHECK(fake.configure_calls == 1);
    CHECK(fake.slot_budget == 12u);
    CHECK(!one[0].invalid);

    one[0].value.ulong_value = 0u;
    CHECK(property_set.query(props) == CF::Status::OK);
    CHECK(fake.query_calls == 1);
    CHECK(one[0].value.ulong_value == 12u);
    CHECK(one[0].type == CF::PropertyType::ULONG);

    // typed helpers
    CHECK(resource.configure_slot_budget(9u) == CF::Status::OK);
    std::uint32_t value = 0u;
    CHECK(resource.query_slot_budget(value) == CF::Status::OK);
    CHECK(value == 9u);
    CHECK(resource.query_slots(value) == CF::Status::OK);
    CHECK(value == 17u);

    // ---- configure of a read-only property is rejected and never reaches the component
    const int configure_calls_before = fake.configure_calls;
    one[0].id = MacScheduler_Resource::PROP_SLOTS;
    one[0].type = CF::PropertyType::ULONG;
    one[0].value.ulong_value = 99u;
    one[0].invalid = false;
    CHECK(property_set.configure(props) == CF::Status::INVALID_CONFIGURATION);
    CHECK(one[0].invalid);
    CHECK(fake.configure_calls == configure_calls_before);
    CHECK(fake.slots == 17u);

    // ---- unknown id and wrong type are rejected; a mixed request is a partial configuration
    CF::DataType three[3] = {};
    three[0].id = "no_such_property";
    three[0].type = CF::PropertyType::ULONG;
    three[1].id = MacScheduler_Resource::PROP_SLOT_BUDGET;
    three[1].type = CF::PropertyType::USHORT;   // wrong type
    three[2].id = MacScheduler_Resource::PROP_SLOT_BUDGET;
    three[2].type = CF::PropertyType::ULONG;
    three[2].value.ulong_value = 5u;
    CF::Properties mixed = {three, 3, 3};
    CHECK(property_set.configure(mixed) == CF::Status::PARTIAL_CONFIGURATION);
    CHECK(three[0].invalid && three[1].invalid && !three[2].invalid);
    CHECK(fake.slot_budget == 5u);

    // ---- query: unknown id, and the empty request that returns every property
    CF::DataType unknown[1] = {};
    unknown[0].id = "no_such_property";
    CF::Properties unknown_props = {unknown, 1, 1};
    CHECK(property_set.query(unknown_props) == CF::Status::UNKNOWN_PROPERTIES);
    CHECK(unknown[0].invalid);

    CF::DataType all[4] = {};
    CF::Properties all_props = {all, 0, 4};
    CHECK(property_set.query(all_props) == CF::Status::OK);
    CHECK(all_props.length == MacScheduler_Resource::PROPERTY_COUNT);
    CHECK(std::strcmp(all[0].id, "slot_budget") == 0 && all[0].value.ulong_value == 5u);
    CHECK(std::strcmp(all[1].id, "slots") == 0 && all[1].value.ulong_value == 17u);
    CF::Properties too_small = {all, 0, 1};
    CHECK(property_set.query(too_small) == CF::Status::INSUFFICIENT_CAPACITY);

    // ---- ControllableInterface
    CHECK(!controllable.started());
    fake.fail_start = WF_UNAVAILABLE;
    CHECK(controllable.start() == CF::Status::START_ERROR);
    CHECK(resource.lastRuntimeStatus() == WF_UNAVAILABLE);
    CHECK(!controllable.started());
    fake.fail_start = WF_OK;
    CHECK(controllable.start() == CF::Status::OK);
    CHECK(fake.start_calls == 2);
    CHECK(controllable.started());
    CHECK(component.state == WF_STATE_RUNNING);
    CHECK(controllable.start() == CF::Status::OK);   // already started: no second call
    CHECK(fake.start_calls == 2);

    // ---- TestableInterface
    CF::Properties no_values = {nullptr, 0, 0};
    CHECK(testable.runTest(1u, no_values) == CF::Status::OK);
    CHECK(fake.test_calls == 1 && fake.last_test == 1u);
    CHECK(testable.runTest(42u, no_values) == CF::Status::UNKNOWN_TEST);

    // ---- PortAccessor::getProvidesPorts: every provides port, then one by name
    CF::PortAccessor::ConnectionType ports[4] = {};
    CF::PortAccessor::Connections provides = {ports, 0, 4};
    CHECK(port_accessor.getProvidesPorts(provides) == CF::Status::OK);
    CHECK(provides.length == 2);
    CHECK(std::strcmp(ports[0].portConnectionId.portName, "from_app") == 0);
    CHECK(std::strcmp(ports[0].portReference.interfaceRepId, "IDL:RefWaveform/PduPush:1.0") == 0);
    CHECK(std::strcmp(ports[1].portConnectionId.portName, "from_phy") == 0);
    CHECK(std::strcmp(ports[1].portReference.interfaceRepId, "IDL:RefWaveform/BurstPush:1.0") == 0);

    CF::PortAccessor::ConnectionType named[1] = {};
    named[0].portConnectionId.portName = MacScheduler_Resource::PORT_FROM_PHY;
    CF::PortAccessor::Connections by_name = {named, 1, 1};
    CHECK(port_accessor.getProvidesPorts(by_name) == CF::Status::OK);
    CHECK(std::strcmp(named[0].portReference.interfaceRepId, "IDL:RefWaveform/BurstPush:1.0") == 0);
    named[0].portConnectionId.portName = MacScheduler_Resource::PORT_TO_PHY;   // a uses port
    CHECK(port_accessor.getProvidesPorts(by_name) == CF::Status::INVALID_PORT);

    // ---- PortAccessor::connectUsesPorts / disconnectPorts: static wiring, validation only
    CF::PortAccessor::ConnectionType connect[1] = {};
    connect[0].portConnectionId.portName = MacScheduler_Resource::PORT_TO_PHY;
    connect[0].portConnectionId.connectionId = "c_mac_phy";
    CF::PortAccessor::Connections connections = {connect, 1, 1};
    CHECK(port_accessor.connectUsesPorts(connections) == CF::Status::STATICALLY_CONNECTED);
    connect[0].portConnectionId.connectionId = "c_not_in_the_model";
    CHECK(port_accessor.connectUsesPorts(connections) == CF::Status::INVALID_PORT);
    connect[0].portConnectionId.portName = MacScheduler_Resource::PORT_FROM_APP;   // a provides port
    connect[0].portConnectionId.connectionId = "c_app_mac";
    CHECK(port_accessor.connectUsesPorts(connections) == CF::Status::INVALID_PORT);

    CF::PortAccessor::ConnectionIdType disconnect[1] = {{"c_mac_app", MacScheduler_Resource::PORT_TO_APP}};
    CF::PortAccessor::Disconnections disconnections = {disconnect, 1};
    CHECK(port_accessor.disconnectPorts(disconnections) == CF::Status::STATICALLY_CONNECTED);
    disconnect[0].portName = "no_such_port";
    CHECK(port_accessor.disconnectPorts(disconnections) == CF::Status::INVALID_PORT);

    CHECK(resource.portCount() == MacScheduler_Resource::PORT_COUNT);
    CHECK(resource.staticConnectionCount() == MacScheduler_Resource::STATIC_CONNECTION_COUNT);

    // ---- stop, then releaseObject
    CHECK(controllable.stop() == CF::Status::OK);
    CHECK(fake.stop_calls == 1);
    CHECK(!controllable.started());
    CHECK(component.state == WF_STATE_STOPPED);
    CHECK(life_cycle.releaseObject() == CF::Status::OK);
    CHECK(fake.release_calls == 1);
    CHECK(component.state == WF_STATE_RELEASED);
    CHECK(life_cycle.releaseObject() == CF::Status::RELEASE_ERROR);
    CHECK(fake.release_calls == 1);

    // ---- releaseObject on a running component stops it first
    Fake fake2;
    wf_component component2 = component;
    component2.self = &fake2;
    component2.state = WF_STATE_NEW;
    MacScheduler_Resource resource2(component2);
    CHECK(resource2.initialize() == CF::Status::OK);
    CHECK(resource2.start() == CF::Status::OK);
    CHECK(resource2.releaseObject() == CF::Status::OK);
    CHECK(fake2.stop_calls == 1 && fake2.release_calls == 1);

    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }
    std::printf("RESULT ok\n");
    return 0;
}
