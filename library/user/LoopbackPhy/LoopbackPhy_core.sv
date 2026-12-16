// LoopbackPhy_core: user logic of component LoopbackPhy (library reference logic).
//
// USER-OWNED FILE. Copied into your project by WaveForge Studio because no file of this
// name existed; WaveForge never overwrites it.
//
// Function: a digital loopback. Every packet received on the provides port 'tx' is sent
// back unchanged on the uses port 'rx' through a small synchronous FIFO.
//   - Backpressure: when 'rx' stalls the FIFO fills and s_tx_tready drops; nothing is lost,
//     so prop_discarded stays 0 in this core.
//   - The loopback runs while CONTROL.ENABLE and the property 'enabled' are both 1. While
//     either is 0 no new packet is accepted (the sender is held back, nothing is discarded);
//     a packet that has started is taken to its last beat, and the FIFO still drains.
//   - prop_loop_count (read-only property 'loop_count'): packets completed on 'rx'.
//   - STATUS: bit 0 = running, bit 1 = FIFO not empty, bit 2 = an input packet is in
//     progress, bits 15:8 = FIFO fill level in beats.
//
// One clock domain; simulated with Verilator only (not synthesised, not timed, not run on
// hardware).
//
// Testbench directive (read by gen/fpga/sim/Makefile, passed to the generated testbench):
// wf:tb stream-model=loopback packet-counter=loop_count
`default_nettype none

module LoopbackPhy_core #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic               enable,
    output      logic [31:0]        status,

    // properties
    input  wire logic [0:0]         prop_enabled,
    output      logic [31:0]        prop_loop_count,
    output      logic [31:0]        prop_discarded,

    // provides port 'tx' (message Burst): AXI4-Stream slave
    input  wire logic [DATA_W-1:0]  s_tx_tdata,
    input  wire logic [KEEP_W-1:0]  s_tx_tkeep,
    input  wire logic               s_tx_tlast,
    input  wire logic               s_tx_tvalid,
    output      logic               s_tx_tready,

    // uses port 'rx' (message Burst): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_rx_tdata,
    output      logic [KEEP_W-1:0]  m_rx_tkeep,
    output      logic               m_rx_tlast,
    output      logic               m_rx_tvalid,
    input  wire logic               m_rx_tready
);

    localparam int unsigned FIFO_DEPTH = 16;                    // beats
    localparam int unsigned LEVEL_W    = $clog2(FIFO_DEPTH) + 1;
    localparam int unsigned BEAT_W     = DATA_W + KEEP_W + 1;

    logic               fifo_s_ready;
    logic [LEVEL_W-1:0] fifo_level;
    logic               in_packet_q;     // an input packet has started and not yet ended
    logic               accept;          // input beats may enter the FIFO this cycle
    logic               s_fire;
    logic               m_fire;
    logic [31:0]        loop_count_q;
    logic               running;

    assign running     = enable && prop_enabled[0];

    // Gate on packet boundaries: start a packet only while enabled, always finish it.
    assign accept      = running || in_packet_q;
    assign s_tx_tready = accept && fifo_s_ready;
    assign s_fire      = s_tx_tvalid && s_tx_tready;
    assign m_fire      = m_rx_tvalid && m_rx_tready;

    wf_sync_fifo #(
        .WIDTH (BEAT_W),
        .DEPTH (FIFO_DEPTH)
    ) u_fifo (
        .clk     (clk),
        .rst_n   (rst_n),
        .s_data  ({s_tx_tlast, s_tx_tkeep, s_tx_tdata}),
        .s_valid (s_tx_tvalid && accept),
        .s_ready (fifo_s_ready),
        .m_data  ({m_rx_tlast, m_rx_tkeep, m_rx_tdata}),
        .m_valid (m_rx_tvalid),
        .m_ready (m_rx_tready),
        .level   (fifo_level)
    );

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            in_packet_q  <= 1'b0;
            loop_count_q <= 32'd0;
        end else begin
            if (s_fire) begin
                in_packet_q <= !s_tx_tlast;
            end
            if (m_fire && m_rx_tlast) begin
                loop_count_q <= loop_count_q + 32'd1;
            end
        end
    end

    assign prop_loop_count = loop_count_q;

    assign prop_discarded = 32'd0;

    assign status = {16'd0,                                       // 31:16
                     {(8 - LEVEL_W){1'b0}}, fifo_level,           // 15:8
                     5'd0, in_packet_q, m_rx_tvalid, running};    // 7:0

endmodule

`default_nettype wire
