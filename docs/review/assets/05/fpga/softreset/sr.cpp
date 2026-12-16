// Reviewer's directed test: CONTROL.SOFT_RESET while packets are in flight (generated PhyLoopback shell + example core).
#include <cstdio>
#include <memory>
#include "VRefWaveform_pl_top.h"
#include "verilated.h"
#include "wf_fpga_sim.hpp"
using Top = VRefWaveform_pl_top;
int main() {
    auto top = std::make_unique<Top>();
    wfsim::Harness<Top> h{top.get()};
    wfsim::AxilMaster<wfsim::sig_t<decltype(Top::phy_s_axi_awaddr)>> ax{
        top->phy_s_axi_awaddr, top->phy_s_axi_awprot, top->phy_s_axi_awvalid, top->phy_s_axi_awready,
        top->phy_s_axi_wdata, top->phy_s_axi_wstrb, top->phy_s_axi_wvalid, top->phy_s_axi_wready,
        top->phy_s_axi_bresp, top->phy_s_axi_bvalid, top->phy_s_axi_bready,
        top->phy_s_axi_araddr, top->phy_s_axi_arprot, top->phy_s_axi_arvalid, top->phy_s_axi_arready,
        top->phy_s_axi_rdata, top->phy_s_axi_rresp, top->phy_s_axi_rvalid, top->phy_s_axi_rready};
    wfsim::AxisSource<wfsim::sig_t<decltype(Top::s_c_mac_phy_tdata)>, wfsim::sig_t<decltype(Top::s_c_mac_phy_tkeep)>> src{
        top->s_c_mac_phy_tdata, top->s_c_mac_phy_tkeep, top->s_c_mac_phy_tlast, top->s_c_mac_phy_tvalid, top->s_c_mac_phy_tready, 4};
    wfsim::AxisSink<wfsim::sig_t<decltype(Top::m_c_phy_mac_tdata)>, wfsim::sig_t<decltype(Top::m_c_phy_mac_tkeep)>> snk{
        top->m_c_phy_mac_tdata, top->m_c_phy_mac_tkeep, top->m_c_phy_mac_tlast, top->m_c_phy_mac_tvalid, top->m_c_phy_mac_tready, 4};
    h.add(&ax); h.add(&src); h.add(&snk);
    bool ready = false; int npk = 0;
    snk.may_accept = [&] { return ready; };
    snk.on_packet = [&](std::vector<uint8_t> &p) { printf("    packet %d out: %zu bytes, first byte 0x%02X, last byte 0x%02X\n", ++npk, p.size(), p.front(), p.back()); };
    auto wr = [&](uint32_t a, uint32_t v) { uint8_t r = 0; wfsim::axil_write(h, ax, a, v, 0xF, &r); };
    auto rd = [&](uint32_t a) { uint32_t d = 0; uint8_t r = 0; wfsim::axil_read(h, ax, a, &d, &r); return d; };
    auto pkt = [](uint8_t tag, size_t n) { std::vector<uint8_t> v(n); for (size_t i = 0; i < n; i++) v[i] = (uint8_t)(tag + (i & 0x0F)); return v; };
    for (int scen = 1; scen <= 2; scen++) {
        npk = 0; ready = false; h.reset(8); h.run(4); wr(0x008, 1);
        if (scen == 1) {
            printf("scenario 1: packet A (40 bytes, bytes 0xA0..) is inside the shell and half delivered when SOFT_RESET is pulsed; packet B (8 bytes, 0xB0..) follows\n");
            src.push(pkt(0xA0, 40)); h.run(40);
            ready = true; h.run(3); ready = false;              // three beats of A leave
            printf("    beats of A delivered before the reset: %llu (no TLAST yet)\n", (unsigned long long)snk.beats);
            wr(0x008, 3); wr(0x008, 1);                         // SOFT_RESET pulse with ENABLE kept
            src.push(pkt(0xB0, 8)); ready = true; h.run(200);
        } else {
            printf("scenario 2: SOFT_RESET is pulsed while the CPU side is half way through sending packet A (64 bytes); the rest of A keeps arriving\n");
            ready = true; src.push(pkt(0xA0, 64)); h.run(6);    // a few beats in
            wr(0x008, 3); h.run(2); wr(0x008, 1); h.run(300);
        }
        printf("    result: %d packet(s) delivered, %llu beats in, %llu beats out, loop_count=%u, sink protocol errors=%llu\n", npk,
               (unsigned long long)src.beats, (unsigned long long)snk.beats, rd(0x014), (unsigned long long)snk.protocol_errors);
        src.beats = snk.beats = 0;
    }
    top->final(); return 0;
}
