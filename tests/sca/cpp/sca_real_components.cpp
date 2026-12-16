// Drives the real generated components of the reference waveform (deployment host_linux)
// through the generated SCA adapters, on Linux, in one process.
//
// Unlike test_resource_adapter.cpp nothing is faked here: the wf_component objects come
// from the generated assembly (wf_assembly_app), the operations reach the generated
// <Component>_gen.c and the user hooks, and the WaveForge runtime is linked.
// Built and run by tests/sca/test_sca_integration.py.
#include <cstdio>
#include <cstring>

#include "AppSource_sca.hpp"
#include "MacScheduler_sca.hpp"
#include "PhyLoopback_sca.hpp"

extern "C" {
#include "assembly.h"
}

namespace {

int g_failures = 0;

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

void show(wf_sca::Resource &resource) {
    CF::DataType items[16] = {};
    CF::Properties all = {items, 0, 16};
    const CF::Status status = resource.query(all);   // an empty request returns every property
    CHECK(status == CF::Status::OK);
    std::printf("  %-4s started=%d properties:", resource.identifier(), resource.started() ? 1 : 0);
    for (std::size_t i = 0; i < all.length; ++i) {
        std::printf(" %s=%lu", items[i].id, static_cast<unsigned long>(
            items[i].type == CF::PropertyType::USHORT ? items[i].value.ushort_value : items[i].value.ulong_value));
    }
    std::printf("\n");
}

}  // namespace

int main() {
    CHECK(wf_runtime_init() == WF_OK);
    CHECK(wf_assembly_wire() == WF_OK);   // static objects and connections; nothing runs yet

    wf_component *app_c = wf_app_find(&wf_assembly_app, "app");
    wf_component *mac_c = wf_app_find(&wf_assembly_app, "mac");
    wf_component *phy_c = wf_app_find(&wf_assembly_app, "phy");
    CHECK(app_c != nullptr && mac_c != nullptr && phy_c != nullptr);
    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }

    AppSource_Resource app(*app_c);
    MacScheduler_Resource mac(*mac_c);
    PhyLoopback_Resource phy(*phy_c);
    wf_sca::Resource *in_start_order[] = {&phy, &app, &mac};   // devices first, then applications

    // CF::ComponentIdentifier
    CHECK(std::strcmp(app.identifier(), "app") == 0);
    CHECK(std::strcmp(mac.identifier(), "mac") == 0);
    CHECK(std::strcmp(phy.identifier(), "phy") == 0);

    // CF::LifeCycle::initialize
    std::printf("initialize\n");
    for (wf_sca::Resource *r : in_start_order) {
        CHECK(r->initialize() == CF::Status::OK);
        show(*r);
    }

    // CF::PropertySet: configure the values of the model, read them back
    std::printf("configure\n");
    CHECK(app.configure_total_pdus(2000u) == CF::Status::OK);
    CHECK(mac.configure_slot_budget(8u) == CF::Status::OK);
    std::uint32_t u32 = 0u;
    std::uint16_t u16 = 0u;
    CHECK(app.query_total_pdus(u32) == CF::Status::OK && u32 == 2000u);
    CHECK(app.query_payload_len(u16) == CF::Status::OK && u16 == 64u);
    CHECK(mac.query_slot_budget(u32) == CF::Status::OK && u32 == 8u);
    CHECK(phy.query_gain(u32) == CF::Status::OK && u32 == 1u);
    CHECK(app.query_pdus_ok(u32) == CF::Status::OK && u32 == 0u);

    // a read-only property is refused; so is an unknown one; the real component is not changed
    CF::DataType item = {};
    item.id = MacScheduler_Resource::PROP_SLOTS;
    item.type = CF::PropertyType::ULONG;
    item.value.ulong_value = 99u;
    CF::Properties one = {&item, 1, 1};
    CHECK(mac.configure(one) == CF::Status::INVALID_CONFIGURATION && item.invalid);
    CHECK(mac.query_slots(u32) == CF::Status::OK && u32 == 0u);
    item.id = "no_such_property";
    CHECK(mac.configure(one) == CF::Status::INVALID_CONFIGURATION);
    CHECK(mac.query(one) == CF::Status::UNKNOWN_PROPERTIES);
    for (wf_sca::Resource *r : in_start_order) {
        show(*r);
    }

    // CF::PortAccessor: ports and the static connections of the generated assembly
    std::printf("ports\n");
    CF::PortAccessor::ConnectionType ports[8] = {};
    CF::PortAccessor::Connections provides = {ports, 0, 8};
    CHECK(mac.getProvidesPorts(provides) == CF::Status::OK && provides.length == 2);
    for (std::size_t i = 0; i < provides.length; ++i) {
        std::printf("  mac provides %s (%s)\n", ports[i].portConnectionId.portName, ports[i].portReference.interfaceRepId);
    }
    CF::PortAccessor::ConnectionType uses[1] = {};
    uses[0].portConnectionId.portName = MacScheduler_Resource::PORT_TO_PHY;
    uses[0].portConnectionId.connectionId = "c_mac_phy";
    CF::PortAccessor::Connections connect = {uses, 1, 1};
    CHECK(mac.connectUsesPorts(connect) == CF::Status::STATICALLY_CONNECTED);
    std::printf("  mac.to_phy / c_mac_phy: %s\n", CF::to_string(mac.connectUsesPorts(connect)));

    // CF::TestableInterface: the generated components know test 0 only
    CF::Properties none = {nullptr, 0, 0};
    CHECK(mac.runTest(0u, none) == CF::Status::OK);
    CHECK(mac.runTest(12345u, none) == CF::Status::UNKNOWN_TEST);

    // CF::ControllableInterface::start / stop. The execution contexts and timers are not
    // activated here, so no handler runs: this exercises the lifecycle operations only.
    std::printf("start\n");
    for (wf_sca::Resource *r : in_start_order) {
        CHECK(r->start() == CF::Status::OK);
        CHECK(r->started());
    }
    CHECK(mac_c->state == WF_STATE_RUNNING);
    show(mac);
    std::printf("stop\n");
    for (int i = 2; i >= 0; --i) {
        CHECK(in_start_order[i]->stop() == CF::Status::OK);
        CHECK(!in_start_order[i]->started());
    }

    // CF::LifeCycle::releaseObject, reverse order
    std::printf("releaseObject\n");
    for (int i = 2; i >= 0; --i) {
        CHECK(in_start_order[i]->releaseObject() == CF::Status::OK);
    }
    CHECK(app_c->state == WF_STATE_RELEASED && mac_c->state == WF_STATE_RELEASED && phy_c->state == WF_STATE_RELEASED);
    CHECK(mac.initialize() == CF::Status::INITIALIZE_ERROR);   // a released component is not initialised again

    wf_runtime_shutdown();
    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }
    std::printf("RESULT ok\n");
    return 0;
}
