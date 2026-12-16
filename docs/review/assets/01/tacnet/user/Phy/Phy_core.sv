// Phy_core: user logic of component Phy.
//
// USER-OWNED FILE. WaveForge created it once as a starting point and never overwrites it.
// The generated shell Phy_wrapper instantiates this module by name with exactly the
// ports below; keep the module name, the parameter and the port list, write the body.
//
// What the shell gives you
//   clk, rst_n   one clock domain; rst_n is a synchronous, active-low reset that is also
//                asserted while software holds CONTROL.SOFT_RESET.
//   enable       CONTROL.ENABLE (0 after reset). Do not start new work while it is 0.
//   status       your 32-bit STATUS register (read-only for software); the layout is yours.
//   prop_gain    read-write property 'gain' (u32, 32 bits): written by software, stable between writes.
//   prop_loop_count read-only property 'loop_count' (u32, 32 bits): you drive it, software reads it.
//   s_tx_*       provides port 'tx': AXI4-Stream slave, one packet per Big message (up to 4030 bytes).
//   m_rx_*       uses port 'rx': AXI4-Stream master, one packet per Big message (up to 4030 bytes).
//
// STREAM FRAMING CONTRACT (AXI4-Stream, TDATA DATA_W bits, TKEEP KEEP_W bits)
//   - One message = one packet. TLAST is set on the final beat of the packet.
//   - The packet bytes are exactly the WaveForge wire encoding of the message
//     (fields in order, little endian, no padding; `bytes` = u16 length + data).
//     The 24-byte inter-process frame header is NOT part of the packet.
//   - Bytes are packed little-endian into TDATA: byte i of the packet travels in
//     beat i / KEEP_W, bits [8*(i % KEEP_W) +: 8].
//   - TKEEP marks the valid bytes: all ones on every beat but the last, contiguous from
//     bit 0 on the last beat. There are no null beats and no empty packets. Bytes whose
//     TKEEP bit is 0 are undefined.
//   - TVALID/TREADY handshake per AXI4-Stream: TVALID never waits for TREADY and, once
//     high, stays high with stable TDATA/TKEEP/TLAST until TREADY.
//
// The shell places a register slice on every stream, so your TREADY/TVALID logic may be
// combinational. Library modules you can instantiate: wf_sync_fifo, wf_axis_register_slice
// (copied to gen/fpga/rtl/lib/). Timing closure and clock-domain crossings are yours.
//
// Testbench directive (read by gen/fpga/sim/Makefile, passed to the generated testbench):
//   stream-model=none        registers only; the streams are not checked.
//   stream-model=loopback    every packet on the i-th provides port must come back
//                            unchanged on the i-th uses port; with
//                            packet-counter=<read-only property> that property must equal
//                            the number of looped packets.
// wf:tb stream-model=loopback packet-counter=loop_count
`default_nettype none

module Phy_core #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic               enable,
    output      logic [31:0]        status,

    // properties
    input  wire logic [31:0]        prop_gain,
    output      logic [31:0]        prop_loop_count,

    // provides port 'tx' (message Big): AXI4-Stream slave
    input  wire logic [DATA_W-1:0]  s_tx_tdata,
    input  wire logic [KEEP_W-1:0]  s_tx_tkeep,
    input  wire logic               s_tx_tlast,
    input  wire logic               s_tx_tvalid,
    output      logic               s_tx_tready,

    // uses port 'rx' (message Big): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_rx_tdata,
    output      logic [KEEP_W-1:0]  m_rx_tkeep,
    output      logic               m_rx_tlast,
    output      logic               m_rx_tvalid,
    input  wire logic               m_rx_tready
);

    // Reviewer's loopback: combinational pass-through gated by enable, with a packet counter.
    logic [31:0] loops;

    assign s_tx_tready = enable & m_rx_tready;
    assign m_rx_tvalid = enable & s_tx_tvalid;
    assign m_rx_tdata  = s_tx_tdata;
    assign m_rx_tkeep  = s_tx_tkeep;
    assign m_rx_tlast  = s_tx_tlast;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            loops <= 32'd0;
        end else if (m_rx_tvalid && m_rx_tready && m_rx_tlast) begin
            loops <= loops + 32'd1;
        end
    end

    assign prop_loop_count = loops;
    assign status = loops;

    logic unused_ok;
    assign unused_ok = &{1'b0, prop_gain};

endmodule

`default_nettype wire
