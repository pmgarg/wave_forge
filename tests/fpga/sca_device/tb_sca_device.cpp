// tb_sca_device.cpp - the SCA device adapter of an FPGA component against its Verilated register block.
//
// Test of WP-C (review finding S-03): the generated PhyLoopback_Device (gen/sca/components/
// PhyLoopback/PhyLoopback_fpga_device.hpp) reaches the register block of the Verilated
// PhyLoopback_wrapper through a wf_reg_io whose read32 / write32 are AXI4-Lite transactions of
// the generated bus-functional model (gen/fpga/sim/wf_fpga_sim.hpp). Every check reads the
// register block independently of the adapter, through the same AXI4-Lite master.
//
// It also exercises the board-level aggregate of the platform (host_sim_Platform): the FPGA
// device joins the board next to the executable devices, and the board's releaseObject releases
// every child (SCA238), which leaves each one LOCKED (SCA237) and unregistered (SCA241).
//
// Output: one line `WF_SCA_DEVICE_RESULT {"status": "ok"|"failed", "checks": n, "failed": m}`;
// exit status 0 when every check passed.
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "VPhyLoopback_wrapper.h"
#include "verilated.h"
#include "wf_fpga_sim.hpp"

#include "PhyLoopback_fpga_device.hpp"
#include "host_sim_platform.hpp"

using Top = VPhyLoopback_wrapper;

namespace {

unsigned g_checks = 0;
unsigned g_failed = 0;

void check(bool ok, const char *what) {
    ++g_checks;
    if (!ok) {
        ++g_failed;
    }
    std::printf("[%s] %s\n", ok ? "ok" : "FAILED", what);
}

struct Bench {
    VerilatedContext ctx;
    Top top{&ctx};
    wfsim::Harness<Top> h{&top};
    wfsim::AxilMaster<wfsim::sig_t<decltype(Top::s_axi_awaddr)>> axil{
        top.s_axi_awaddr, top.s_axi_awprot, top.s_axi_awvalid, top.s_axi_awready, top.s_axi_wdata, top.s_axi_wstrb,
        top.s_axi_wvalid, top.s_axi_wready, top.s_axi_bresp, top.s_axi_bvalid, top.s_axi_bready, top.s_axi_araddr,
        top.s_axi_arprot, top.s_axi_arvalid, top.s_axi_arready, top.s_axi_rdata, top.s_axi_rresp, top.s_axi_rvalid,
        top.s_axi_rready};
    unsigned bus_errors = 0;

    Bench() {
        h.add(&axil);
        h.reset(16);
        h.run(4);
    }
    uint32_t rd(uint32_t addr) {
        uint32_t data = 0;
        uint8_t resp = 0;
        if (!wfsim::axil_read(h, axil, addr, &data, &resp) || resp != 0) {
            ++bus_errors;
        }
        return data;
    }
    void wr(uint32_t addr, uint32_t data) {
        uint8_t resp = 0;
        if (!wfsim::axil_write(h, axil, addr, data, 0xF, &resp) || resp != 0) {
            ++bus_errors;
        }
    }
};

uint32_t bus_read32(void *ctx, uint32_t off) {
    return static_cast<Bench *>(ctx)->rd(off);
}

void bus_write32(void *ctx, uint32_t off, uint32_t value) {
    static_cast<Bench *>(ctx)->wr(off, value);
}

// A registry standing for the device manager of the platform devices (SCA241).
struct Registry {
    unsigned unregistered = 0;
    const char *last = nullptr;
};

void unregister(void *context, const char *identifier) {
    Registry *registry = static_cast<Registry *>(context);
    registry->unregistered++;
    registry->last = identifier;
}

bool has_child(const wf_sca::AggregateDevice &aggregate, const char *identifier) {
    for (std::size_t i = 0; i < aggregate.count(); ++i) {
        if (std::strcmp(aggregate.identifierAt(i), identifier) == 0) {
            return true;
        }
    }
    return false;
}

}  // namespace

int main(int argc, char **argv) {
    (void)argc;
    (void)argv;
    static Bench bench;
    const wf_reg_io io{bus_read32, bus_write32, &bench};
    static PhyLoopback_Device phy("phy", io);

    // ---- LifeCycle, TestableInterface
    check(phy.initialize() == CF::Status::OK, "initialize: the ID register holds the PhyLoopback constant");
    check(phy.operationalState() == CF::DeviceAttributes::ENABLED &&
              phy.adminState() == CF::AdministratableInterface::UNLOCKED,
          "after initialize: ENABLED and UNLOCKED");
    CF::Properties none{nullptr, 0, 0};
    check(phy.runTest(0, none) == CF::Status::OK, "runTest(0): ID register check passes");
    check(phy.runTest(7, none) == CF::Status::UNKNOWN_TEST, "runTest(7): UNKNOWN_TEST");

    // ---- PropertySet over the registers
    std::uint32_t gain = 0;
    check(phy.query_gain(gain) == CF::Status::OK && gain == 1u, "query(gain) reads the reset value 1 from the register");
    check(phy.configure_gain(5u) == CF::Status::OK, "configure(gain = 5) -> OK");
    check(bench.rd(PHYLOOPBACK_REG_PROP_GAIN_OFFSET) == 5u, "configure wrote 5 into PROP_GAIN (read over AXI4-Lite)");
    gain = 0;
    check(phy.query_gain(gain) == CF::Status::OK && gain == 5u, "query(gain) reads 5 back from the register");
    bench.wr(PHYLOOPBACK_REG_PROP_GAIN_OFFSET, 9u);
    check(phy.query_gain(gain) == CF::Status::OK && gain == 9u, "query(gain) sees a value written behind its back (9)");

    CF::DataType ro{};
    ro.id = PhyLoopback_Device::PROP_LOOP_COUNT;
    ro.type = CF::PropertyType::ULONG;
    ro.value.ulong_value = 3u;
    CF::Properties ro_props{&ro, 1, 1};
    check(phy.configure(ro_props) == CF::Status::INVALID_CONFIGURATION && ro.invalid,
          "configure(loop_count): read-only -> INVALID_CONFIGURATION");
    CF::DataType wrong{};
    wrong.id = PhyLoopback_Device::PROP_GAIN;
    wrong.type = CF::PropertyType::USHORT;   // not the property's type
    CF::DataType good{};
    good.id = PhyLoopback_Device::PROP_GAIN;
    good.type = CF::PropertyType::ULONG;
    good.value.ulong_value = 12u;
    CF::DataType mixed[2] = {wrong, good};
    CF::Properties mixed_props{mixed, 2, 2};
    check(phy.configure(mixed_props) == CF::Status::PARTIAL_CONFIGURATION && mixed[0].invalid && !mixed[1].invalid &&
              bench.rd(PHYLOOPBACK_REG_PROP_GAIN_OFFSET) == 12u,
          "configure(wrong type, gain = 12) -> PARTIAL_CONFIGURATION, 12 in the register");

    CF::DataType all[4] = {};
    CF::Properties all_props{all, 0, 4};
    const CF::Status queried = phy.query(all_props);
    check(queried == CF::Status::OK && all_props.length == 2 && std::strcmp(all[0].id, "gain") == 0 &&
              all[0].value.ulong_value == 12u && std::strcmp(all[1].id, "loop_count") == 0 &&
              all[1].value.ulong_value == bench.rd(PHYLOOPBACK_REG_PROP_LOOP_COUNT_OFFSET),
          "query(all): gain and loop_count, the values of the registers");
    CF::DataType unknown{};
    unknown.id = "no_such_property";
    CF::Properties unknown_props{&unknown, 1, 1};
    check(phy.query(unknown_props) == CF::Status::UNKNOWN_PROPERTIES && unknown.invalid,
          "query(no_such_property) -> UNKNOWN_PROPERTIES");

    // ---- ControllableInterface: CONTROL.ENABLE
    check(phy.start() == CF::Status::OK && phy.started() &&
              (bench.rd(PHYLOOPBACK_REG_CONTROL_OFFSET) & PHYLOOPBACK_CONTROL_ENABLE_MASK) != 0u,
          "start: CONTROL.ENABLE = 1");
    check(phy.stop() == CF::Status::OK && !phy.started() &&
              (bench.rd(PHYLOOPBACK_REG_CONTROL_OFFSET) & PHYLOOPBACK_CONTROL_ENABLE_MASK) == 0u,
          "stop: CONTROL.ENABLE = 0");

    // ---- Loadable / Executable: not supported
    check(phy.load(nullptr, "phy.bit", CF::LoadableInterface::KERNEL_MODULE) == CF::Status::LOAD_FAIL &&
              phy.lastErrorNumber() == CF::CF_ENOTSUP,
          "load -> LOAD_FAIL (CF_ENOTSUP)");

    // ---- the board aggregate: APU, RPU and PL children
    static host_sim_Platform platform;
    check(platform.initialize() == CF::Status::OK, "host_sim_Platform.initialize: board and executable devices");
    check(phy.joinComposite(platform.board()) == CF::Status::OK && phy.compositeDevice() == static_cast<CF::AggregateDevice *>(&platform.board()),
          "PhyLoopback_Device joins the board: compositeDevice is the board (SCA299, SCA458)");
    const wf_sca::AggregateDevice &children = *platform.board().aggregate();
    check(platform.board().devices().length == 3 && children.count() == 3 && has_child(children, "apu_executable_device") &&
              has_child(children, "rpu_executable_device") && has_child(children, "phy"),
          "board.devices: apu_executable_device, rpu_executable_device, phy");
    check(platform.board().compositeDevice() == nullptr, "board.compositeDevice: nil, it is part of no aggregate");

    wf_sca::ExecutableDevice *apu = platform.findExecutableDevice("apu");
    CF::DataType os{};
    os.id = "os_name";
    CF::DataType loads{};
    loads.id = "DCE:15f831a0-371b-11e5-b974-0002a5d5c51b";
    CF::DataType exe_props[2] = {os, loads};
    CF::Properties exe_query{exe_props, 2, 2};
    check(apu != nullptr && apu->query(exe_query) == CF::Status::OK &&
              std::strcmp(static_cast<const char *>(exe_props[0].data), "Linux") == 0 &&
              exe_props[1].type == CF::PropertyType::SEQUENCE && exe_props[1].value.ulong_value == 0u,
          "apu executable device: os_name Linux, supported_load_types empty");
    CF::ExecutableInterface::ExecutionID_Type id{};
    check(apu->execute("/bin/true", none, none, id) == CF::Status::EXECUTE_FAIL &&
              apu->lastErrorNumber() == CF::CF_ENOTSUP,
          "apu executable device: execute -> EXECUTE_FAIL (CF_ENOTSUP)");

    Registry registry;
    phy.setRegistry(unregister, &registry);
    platform.executableDevice(0).setRegistry(unregister, &registry);
    platform.executableDevice(1).setRegistry(unregister, &registry);
    phy.start();
    check(platform.board().releaseObject() == CF::Status::OK, "board.releaseObject -> OK");
    check(children.count() == 0 && phy.compositeDevice() == nullptr, "every child released and removed (SCA238, SCA239)");
    check(phy.adminState() == CF::AdministratableInterface::LOCKED && apu->adminState() == CF::AdministratableInterface::LOCKED &&
              platform.board().adminState() == CF::AdministratableInterface::LOCKED,
          "phy, apu and the board are LOCKED (SCA237)");
    check(registry.unregistered == 3, "phy and both executable devices unregistered from their registry (SCA241)");
    check((bench.rd(PHYLOOPBACK_REG_CONTROL_OFFSET) & PHYLOOPBACK_CONTROL_ENABLE_MASK) == 0u,
          "release cleared CONTROL.ENABLE in the register block");
    check(phy.configure_gain(3u) != CF::Status::OK, "configure after release is refused");

    check(bench.bus_errors == 0 && bench.axil.protocol_errors == 0, "no AXI4-Lite error or protocol violation");
    std::printf("WF_SCA_DEVICE_RESULT {\"status\": \"%s\", \"checks\": %u, \"failed\": %u}\n",
                g_failed == 0 ? "ok" : "failed", g_checks, g_failed);
    bench.top.final();
    return g_failed == 0 ? 0 : 1;
}
