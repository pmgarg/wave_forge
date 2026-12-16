// Drives the real generated components of examples/sca_showcase (deployment host_linux)
// through the generated SCA adapters, on Linux, in one process:
//
//   initialize -> configure (scalar, string, struct, sequence) -> connect -> start -> traffic
//   -> disconnect -> refused sends counted -> reconnect -> stop -> releaseObject,
//   and on the device: allocate / deallocate with the usage state, and the admin state.
//
// Nothing is faked: the wf_component objects come from the generated assembly
// (wf_assembly_app), the operations reach the generated <Component>_gen.c and the user
// logic of the example, and the WaveForge runtime is linked. The adapter library is built
// without exceptions; this file is built with them, so that wf_sca/Raising.hpp can be used.
// Built and run by tests/sca/test_sca_integration.py.
#include <cstdio>
#include <cstring>

#include "apu_main_sca.hpp"
#include "wf_sca/Raising.hpp"

extern "C" {
#include "assembly.h"
}

namespace {

int g_failures = 0;

// Frames the modem sends in this run: enough to keep traffic going while a connection is
// taken away and given back, few enough to see all of them return before the stop.
constexpr std::uint32_t TOTAL_FRAMES = 4000u;

#define CHECK(cond)                                                            \
    do {                                                                       \
        if (!(cond)) {                                                         \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);        \
            ++g_failures;                                                      \
        }                                                                      \
    } while (0)

#define CHECK_STATUS(expr, expected)                                                         \
    do {                                                                                     \
        const CF::Status wf_s_ = (expr);                                                     \
        if (wf_s_ != (expected)) {                                                           \
            std::printf("FAIL %s:%d: %s returned %s\n", __FILE__, __LINE__, #expr,           \
                        CF::to_string(wf_s_));                                               \
            ++g_failures;                                                                    \
        }                                                                                    \
    } while (0)

void step(const char *name) { std::printf("%s\n", name); }

std::uint32_t framesOk(Modem_Resource &modem) {
    std::uint32_t value = 0;
    CHECK_STATUS(modem.query_frames_ok(value), CF::Status::OK);
    return value;
}

std::uint64_t refused(const char *connection) {
    wf_connection *row = wf_app_find_connection(&wf_assembly_app, connection);
    wf_conn_stats stats;
    if (row == nullptr || row->conn == nullptr) {
        return 0;
    }
    wf_conn_get_stats(row->conn, &stats);
    return stats.refused;
}

// Waits (at most `ms`) until frames_ok has grown by `more`.
bool trafficGrows(Modem_Resource &modem, std::uint32_t more, unsigned ms) {
    const std::uint32_t before = framesOk(modem);
    for (unsigned waited = 0; waited < ms; ++waited) {
        if (framesOk(modem) - before >= more) {
            return true;
        }
        wf_sleep_us(1000u);
    }
    return false;
}

}  // namespace

int main() {
    CHECK(wf_runtime_init() == WF_OK);
    CHECK(wf_assembly_wire() == WF_OK);        // static objects and connections; nothing runs yet
    CHECK(wf_assembly_link_up(1000u) == WF_OK);

    static apu_main_ScaAssembly sca(wf_assembly_app);
    CHECK(sca.bound());
    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }
    Modem_Resource &modem = sca.get_modem();
    RadioDevice_Device &radio = sca.get_radio();
    Controller_Resource &ctl = sca.get_ctl();
    wf_sca::ApplicationManager &manager = sca.manager();
    CF::ApplicationManager &application = manager;

    // ---- identity ---------------------------------------------------------------------
    step("identify");
    CHECK(std::strcmp(modem.identifier(), "modem") == 0);
    CHECK(std::strcmp(static_cast<CF::ComponentIdentifier &>(radio).identifier(), "radio") == 0);
    CHECK(application.name() != nullptr && std::strcmp(application.name(), wf_assembly_app.name) == 0);
    std::printf("  application %s\n", application.name());
    CHECK(std::strcmp(manager.assemblyController(), "ctl") == 0);
    {
        CF::ComponentInfo items[4] = {};
        CF::Components all = {items, 0, 4};
        CHECK_STATUS(manager.getComponents(all), CF::Status::OK);
        CHECK(all.length == 3);
        bool device_seen = false;
        for (std::size_t i = 0; i < all.length; ++i) {
            std::printf("  component %s profile %s\n", items[i].identifier, items[i].profile);
            if (std::strcmp(items[i].identifier, "radio") == 0) {
                device_seen = items[i].type == CF::ComponentInfo::DEVICE_COMPONENT &&
                              std::strcmp(items[i].profile, "RadioDevice.spd.xml") == 0;
            }
        }
        CHECK(device_seen);
    }

    // ---- LifeCycle::initialize, state kept by the application manager -------------------
    step("initialize");
    CHECK_STATUS(modem.start(), CF::Status::START_ERROR);   // not initialised yet
    CHECK_STATUS(application.initialize(), CF::Status::OK);
    CHECK(wf_app_find(&wf_assembly_app, "modem")->state == WF_STATE_INITIALIZED);
    CHECK(modem.state() == WF_STATE_INITIALIZED && !modem.started());
    CHECK(wf_assembly_configure() == WF_OK);    // the property values of the model

    // ---- PropertySet: scalar, string, struct, sequence -----------------------------------
    step("configure");
    CHECK_STATUS(modem.configure_total_frames(TOTAL_FRAMES), CF::Status::OK);        // scalar
    std::uint32_t total = 0;
    CHECK_STATUS(modem.query_total_frames(total), CF::Status::OK);
    CHECK(total == TOTAL_FRAMES);

    CHECK_STATUS(modem.configure_waveform_name("WALK-7"), CF::Status::OK);           // string
    char name[Modem_Resource::SIZE_WAVEFORM_NAME] = {};
    CHECK_STATUS(modem.query_waveform_name(name, sizeof name), CF::Status::OK);
    CHECK(std::strcmp(name, "WALK-7") == 0);
    char small[3] = {};
    CHECK_STATUS(modem.query_waveform_name(small, sizeof small), CF::Status::INSUFFICIENT_CAPACITY);
    CHECK_STATUS(modem.configure_waveform_name("a name that is longer than thirty-one characters"),
                 CF::Status::INVALID_CONFIGURATION);
    CHECK_STATUS(modem.query_waveform_name(name, sizeof name), CF::Status::OK);
    CHECK(std::strcmp(name, "WALK-7") == 0);                                         // unchanged

    Modem_Resource::framing_t framing = {};                                          // struct
    CHECK_STATUS(modem.query_framing(framing), CF::Status::OK);
    CHECK(framing.preamble_len == 4 && framing.crc);
    framing.preamble_len = 6;
    framing.sync_word = 0x1ACFFC1Du;
    CHECK_STATUS(modem.configure_framing(framing), CF::Status::OK);
    Modem_Resource::framing_t framing_back = {};
    CHECK_STATUS(modem.query_framing(framing_back), CF::Status::OK);
    CHECK(framing_back.preamble_len == 6 && framing_back.sync_word == 0x1ACFFC1Du && framing_back.crc);

    RadioDevice_Resource::channel_t channel = {};                                    // struct with a string member
    CHECK_STATUS(radio.query_channel(channel), CF::Status::OK);
    CHECK(std::strcmp(channel.label, "CH-A") == 0);     // the instance value of the model
    std::snprintf(channel.label, sizeof channel.label, "%s", "WALK");
    channel.gain_db = -2.0f;
    CHECK_STATUS(radio.configure_channel(channel), CF::Status::OK);
    RadioDevice_Resource::channel_t channel_back = {};
    CHECK_STATUS(radio.query_channel(channel_back), CF::Status::OK);
    CHECK(std::strcmp(channel_back.label, "WALK") == 0 && channel_back.gain_db == -2.0f);

    const std::uint32_t hops[] = {433100u, 433500u, 434100u};                        // sequence
    CHECK_STATUS(modem.configure_hop_set(hops, 3), CF::Status::OK);
    Modem_Resource::hop_set_t hop_set = {};
    CHECK_STATUS(modem.query_hop_set(hop_set), CF::Status::OK);
    CHECK(hop_set.count == 3 && hop_set.items[0] == 433100u && hop_set.items[2] == 434100u);
    const std::uint32_t outside[] = {399999u};          // below the range of the model
    CHECK_STATUS(modem.configure_hop_set(outside, 1), CF::Status::INVALID_CONFIGURATION);
    CHECK_STATUS(modem.query_hop_set(hop_set), CF::Status::OK);
    CHECK(hop_set.count == 3);

    {   // the generic form: several properties in one call, one of them read-only
        CF::DataType items[2] = {};
        items[0].id = Modem_Resource::PROP_TOTAL_FRAMES;
        items[0].type = CF::PropertyType::ULONG;
        items[0].value.ulong_value = 77u;
        items[1].id = Modem_Resource::PROP_FRAMES_OK;   // kind query only
        items[1].type = CF::PropertyType::ULONG;
        CF::Properties request = {items, 2, 2};
        CHECK_STATUS(modem.configure(request), CF::Status::PARTIAL_CONFIGURATION);   // one applied, one rejected
        CHECK(!items[0].invalid && items[1].invalid);
        CHECK_STATUS(modem.query_total_frames(total), CF::Status::OK);
        CHECK(total == 77u);
        CF::Properties only_bad = {&items[1], 1, 1};
        CHECK_STATUS(modem.configure(only_bad), CF::Status::INVALID_CONFIGURATION);  // nothing applied
        items[1].id = "no_such_property";
        CHECK_STATUS(modem.query(request), CF::Status::UNKNOWN_PROPERTIES);
        CHECK(!items[0].invalid && items[1].invalid && items[0].value.ulong_value == 77u);
        CHECK_STATUS(modem.configure_total_frames(TOTAL_FRAMES), CF::Status::OK);
    }
    {   // through the application manager: "<instance>.<property>"
        CF::DataType item = {};
        item.id = "radio.tx_power_dbm";
        item.type = CF::PropertyType::INT8;
        item.value.int8_value = 12;
        CF::Properties request = {&item, 1, 1};
        CHECK_STATUS(application.configure(request), CF::Status::OK);
        std::int8_t power = 0;
        CHECK_STATUS(radio.query_tx_power_dbm(power), CF::Status::OK);
        CHECK(power == 12);
        item.value.int8_value = 99;     // above the range of the model
        CHECK_STATUS(application.configure(request), CF::Status::INVALID_CONFIGURATION);
    }

    // ---- the SCA exceptions (wf_sca/Raising.hpp) ------------------------------------------
    step("exceptions");
    {
        wf_sca::Raising<Modem_Resource> raising(modem);
        CF::DataType item = {};
        item.id = Modem_Resource::PROP_MODE;            // read-only
        item.type = CF::PropertyType::OCTET;
        CF::Properties request = {&item, 1, 1};
        bool caught = false;
        try {
            raising.configure(request);
        } catch (const CF::PropertySet::InvalidConfiguration &e) {
            caught = e.invalidProperties.length == 1 && e.invalidProperties.items[0].invalid;
        }
        CHECK(caught);
        const CF::PortAccessor::ConnectionIdType bad = {"c_tx", "no_such_port"};
        const CF::PortAccessor::Disconnections off = {&bad, 1};
        caught = false;
        try {
            raising.disconnectPorts(off);
        } catch (const CF::PortAccessor::InvalidPort &e) {
            caught = e.invalidConnections.errorCode == CF::PortAccessor::ERROR_UNKNOWN_PORT;
        }
        CHECK(caught);
        CF::Properties none = {nullptr, 0, 0};
        caught = false;
        try {
            raising.runTest(424242u, none);
        } catch (const CF::TestableInterface::UnknownTest &) {
            caught = true;
        }
        CHECK(caught);
        wf_sca::RaisingDevice<RadioDevice_Device> raising_device(radio);
        caught = false;
        try {
            raising_device.load(nullptr, "modem.bit", CF::LoadableInterface::EXECUTABLE);
        } catch (const CF::LoadableInterface::LoadFail &e) {
            caught = e.errorNumber == CF::CF_ENOTSUP;
        }
        CHECK(caught);
    }

    // ---- PortAccessor: the ports and the connection table ---------------------------------
    step("ports");
    {
        CF::PortAccessor::ConnectionType items[8] = {};
        CF::PortAccessor::Connections provided = {items, 0, 8};
        CHECK_STATUS(modem.getProvidesPorts(provided), CF::Status::OK);
        bool mgmt = false;
        for (std::size_t i = 0; i < provided.length; ++i) {
            std::printf("  modem provides %s (%s)\n", items[i].portReference.portName,
                        items[i].portReference.interfaceRepId);
            if (std::strcmp(items[i].portReference.portName, "mgmt") == 0) {
                mgmt = std::strcmp(items[i].portReference.interfaceRepId, "IDL:ScaShowcase/ModemMgmt:1.0") == 0;
            }
        }
        CHECK(mgmt);
    }
    CHECK(modem.connected("c_tx") && ctl.connected("c_mgmt") && manager.connected("c_radio"));
    CHECK(manager.connectionCount() == 7);

    // ---- start ----------------------------------------------------------------------------
    step("start");
    CHECK(wf_assembly_start_contexts() == WF_OK);
    wf_heap_freeze();   // from here on the adapters are used after the freeze point
    CHECK_STATUS(application.start(), CF::Status::OK);
    CHECK(application.started() && modem.started() && radio.started());
    CHECK_STATUS(modem.start(), CF::Status::OK);            // already started: no effect
    CHECK(wf_assembly_activate() == WF_OK);

    // ---- traffic: the controller tunes the radio and switches the modem to transmit --------
    step("traffic");
    CHECK(trafficGrows(modem, 5, 5000));
    std::uint8_t mode = 0;
    CHECK_STATUS(modem.query_mode(mode), CF::Status::OK);
    CHECK(mode == 1);
    CHECK(refused("c_tx") == 0);

    // ---- disconnect: sends are refused and counted -------------------------------------------
    step("disconnect");
    const CF::PortAccessor::ConnectionIdType tx = {"c_tx", Modem_Resource::PORT_TO_RADIO};
    const CF::PortAccessor::Disconnections tx_off = {&tx, 1};
    CHECK_STATUS(modem.disconnectPorts(tx_off), CF::Status::OK);
    CHECK(!modem.connected("c_tx") && !manager.connected("c_tx") && manager.connected("c_rx"));
    {
        bool counted = false;
        for (unsigned waited = 0; waited < 5000 && !counted; ++waited) {
            counted = refused("c_tx") >= 3;
            wf_sleep_us(1000u);
        }
        CHECK(counted);
        wf_sleep_us(20000u);                      // what was under way has arrived
        const std::uint32_t settled = framesOk(modem);
        wf_sleep_us(50000u);
        CHECK(framesOk(modem) == settled);             // nothing gets through
        std::printf("  refused sends on c_tx: %lu\n", static_cast<unsigned long>(refused("c_tx")));
    }
    {   // a connection the model does not have, and a provides port
        const CF::PortAccessor::ConnectionIdType unknown = {"c_nowhere", Modem_Resource::PORT_TO_RADIO};
        CF::PortAccessor::ConnectionType entry = {unknown, {nullptr, nullptr, nullptr}};
        const CF::PortAccessor::Connections request = {&entry, 1, 1};
        CHECK_STATUS(modem.connectUsesPorts(request), CF::Status::INVALID_PORT);
        // FIX-SCA S-08: a new connectionId is a connection made at run time; without the provides
        // port reference it is errorCode 1 (SCA 4.1 section 3.1.3.2.1.2.3.6)
        CHECK(modem.lastInvalidConnection().errorCode == CF::PortAccessor::ERROR_INVALID_REFERENCE);
        entry.portConnectionId = {"c_rx", Modem_Resource::PORT_FROM_RADIO};
        CHECK_STATUS(modem.connectUsesPorts(request), CF::Status::INVALID_PORT);
        CHECK(modem.lastInvalidConnection().errorCode == CF::PortAccessor::ERROR_WRONG_DIRECTION);
        CHECK(!modem.connected("c_tx"));
    }

    // ---- reconnect ---------------------------------------------------------------------------
    step("reconnect");
    {
        CF::PortAccessor::ConnectionType entry = {tx, {nullptr, nullptr, nullptr}};
        const CF::PortAccessor::Connections request = {&entry, 1, 1};
        CHECK_STATUS(modem.connectUsesPorts(request), CF::Status::OK);
    }
    CHECK(modem.connected("c_tx"));
    CHECK(trafficGrows(modem, 5, 5000));
    {   // a request/reply connection of the model stands for several runtime connections
        const CF::PortAccessor::ConnectionIdType mgmt = {"c_mgmt", nullptr};
        const CF::PortAccessor::Disconnections mgmt_off = {&mgmt, 1};
        CHECK_STATUS(manager.disconnectPorts(mgmt_off), CF::Status::OK);
        CHECK(!manager.connected("c_mgmt") && !manager.connected("c_mgmt__set_mode") &&
              !manager.connected("c_mgmt__reset_stats") && !ctl.connected("c_mgmt"));
        CF::PortAccessor::ConnectionType entry = {mgmt, {nullptr, nullptr, nullptr}};
        const CF::PortAccessor::Connections request = {&entry, 1, 1};
        CHECK_STATUS(manager.connectUsesPorts(request), CF::Status::OK);
        CHECK(manager.connected("c_mgmt") && manager.connected("c_mgmt__set_mode_reply"));
    }

    // ---- base device interfaces ---------------------------------------------------------------
    step("device");
    {
        bool allocated = false;
        CHECK(radio.operationalState() == CF::DeviceAttributes::ENABLED);
        CHECK(radio.adminState() == CF::AdministratableInterface::UNLOCKED);
        CHECK(radio.usageState() == CF::CapacityManagement::IDLE);
        CHECK_STATUS(radio.allocate_tx_channels(1, allocated), CF::Status::OK);
        CHECK(allocated && radio.usageState() == CF::CapacityManagement::ACTIVE);
        CHECK_STATUS(radio.allocate_tx_channels(2, allocated), CF::Status::OK);   // only 1 of 2 is left
        CHECK(!allocated && radio.usageState() == CF::CapacityManagement::ACTIVE);
        CHECK_STATUS(radio.allocate_tx_channels(1, allocated), CF::Status::OK);
        CHECK(allocated && radio.usageState() == CF::CapacityManagement::BUSY);

        CF::DataType item = {};                          // the generic form, a property that is not of kind allocation
        item.id = RadioDevice_Resource::PROP_TX_POWER_DBM;
        item.type = CF::PropertyType::INT8;
        item.value.int8_value = 1;
        CF::Properties request = {&item, 1, 1};
        CHECK_STATUS(radio.allocateCapacity(request, allocated), CF::Status::INVALID_CAPACITY);
        CHECK(!allocated && item.invalid);

        CHECK_STATUS(radio.deallocate_tx_channels(1), CF::Status::OK);
        CHECK(radio.usageState() == CF::CapacityManagement::ACTIVE);
        CHECK_STATUS(radio.deallocate_tx_channels(5), CF::Status::INVALID_CAPACITY);   // more than is allocated
        CHECK_STATUS(radio.deallocate_tx_channels(1), CF::Status::OK);
        CHECK(radio.usageState() == CF::CapacityManagement::IDLE);

        CHECK_STATUS(radio.adminState(CF::AdministratableInterface::LOCKED), CF::Status::OK);
        CHECK(radio.adminState() == CF::AdministratableInterface::LOCKED);
        CHECK_STATUS(radio.allocate_tx_channels(1, allocated), CF::Status::INVALID_STATE);
        CHECK(!allocated && radio.usageState() == CF::CapacityManagement::IDLE);
        CHECK_STATUS(radio.adminState(CF::AdministratableInterface::UNLOCKED), CF::Status::OK);
        CHECK_STATUS(radio.allocate_tx_channels(1, allocated), CF::Status::OK);
        CHECK(allocated);
        CHECK_STATUS(radio.deallocate_tx_channels(1), CF::Status::OK);

        CF::ExecutableInterface::ExecutionID_Type execution = {};
        const CF::Properties none = {nullptr, 0, 0};
        CHECK_STATUS(radio.load(nullptr, "modem.bit", CF::LoadableInterface::EXECUTABLE), CF::Status::LOAD_FAIL);
        CHECK(radio.lastErrorNumber() == CF::CF_ENOTSUP);
        CHECK_STATUS(radio.unload("modem.bit"), CF::Status::INVALID_FILE_NAME);
        CHECK_STATUS(radio.execute("modem", none, none, execution), CF::Status::EXECUTE_FAIL);
        CHECK_STATUS(radio.terminate(execution), CF::Status::INVALID_PROCESS);
        CHECK(sca.findDevice("radio") == &static_cast<wf_sca::Device &>(radio) && sca.findDevice("modem") == nullptr);
    }

    // ---- every frame returns in spite of the interruption -----------------------------------------
    step("complete");
    {
        bool complete = false;
        for (unsigned waited = 0; waited < 30000 && !complete; ++waited) {
            complete = framesOk(modem) == TOTAL_FRAMES;
            if (!complete) {
                wf_sleep_us(1000u);
            }
        }
        CHECK(complete);
        char status[Modem_Resource::SIZE_STATUS_TEXT] = {};
        CHECK_STATUS(modem.query_status_text(status, sizeof status), CF::Status::OK);
        std::printf("  modem status: %s\n", status);
    }

    // ---- stop, release --------------------------------------------------------------------------
    step("stop");
    wf_assembly_deactivate();     // timers and contexts first, so that no handler runs during on_stop
    CHECK_STATUS(application.stop(), CF::Status::OK);
    CHECK(!application.started() && !modem.started());
    CHECK(wf_app_find(&wf_assembly_app, "modem")->state == WF_STATE_STOPPED);

    step("releaseObject");
    CHECK_STATUS(application.releaseObject(), CF::Status::OK);
    CHECK(wf_app_find(&wf_assembly_app, "modem")->state == WF_STATE_RELEASED);
    CHECK_STATUS(modem.start(), CF::Status::START_ERROR);
    wf_assembly_unlink();
    wf_runtime_shutdown();

    if (g_failures != 0) {
        std::printf("RESULT failed (%d check(s))\n", g_failures);
        return 1;
    }
    std::printf("RESULT ok\n");
    return 0;
}
