// PduAccelerator_core: user logic of component PduAccelerator (library reference logic).
//
// USER-OWNED FILE. Copied into your project by WaveForge Studio because no file of this
// name existed; WaveForge never overwrites it.
//
// Function: the same as the Linux model of this block. Every packet received on the
// provides port 'input' is sent unchanged on the uses port 'out' through a small
// synchronous FIFO, and counted.
//   - Backpressure: when 'out' stalls the FIFO fills and s_input_tready drops; nothing is lost.
//   - CONTROL.ENABLE: no new packet is accepted while enable is 0; a packet that has
//     started is taken to its last beat, and what is in the FIFO still drains.
//   - prop_processed (read-only property 'processed'): packets completed on 'out'.
//   - prop_bypass, prop_gain: placeholders for the settings of a real algorithm. They are
//     only mirrored into STATUS to show a property reaching the core.
//   - STATUS: bit 0 = enable, bit 1 = FIFO not empty, bit 2 = an input packet is in
//     progress, bit 3 = bypass, bits 15:8 = FIFO fill level in beats, bits 31:16 = gain.
//
// One clock domain; simulated with Verilator only (not synthesised, not timed, not run on
// hardware).
//
// Testbench directive (read by gen/fpga/sim/Makefile, passed to the generated testbench):
// wf:tb stream-model=loopback packet-counter=processed
`default_nettype none

module PduAccelerator_core #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic               enable,
    output      logic [31:0]        status,

    // properties
    input  wire logic [0:0]         prop_bypass,
    input  wire logic [15:0]        prop_gain,
    output      logic [31:0]        prop_processed,

    // provides port 'input' (message Pdu): AXI4-Stream slave
    input  wire logic [DATA_W-1:0]  s_input_tdata,
    input  wire logic [KEEP_W-1:0]  s_input_tkeep,
    input  wire logic               s_input_tlast,
    input  wire logic               s_input_tvalid,
    output      logic               s_input_tready,

    // uses port 'out' (message Pdu): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_out_tdata,
    output      logic [KEEP_W-1:0]  m_out_tkeep,
    output      logic               m_out_tlast,
    output      logic               m_out_tvalid,
    input  wire logic               m_out_tready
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

    // Gate on packet boundaries: start a packet only while enabled, always finish it.
    assign accept      = enable || in_packet_q;
    assign s_input_tready = accept && fifo_s_ready;
    assign s_fire      = s_input_tvalid && s_input_tready;
    assign m_fire      = m_out_tvalid && m_out_tready;

    wf_sync_fifo #(
        .WIDTH (BEAT_W),
        .DEPTH (FIFO_DEPTH)
    ) u_fifo (
        .clk     (clk),
        .rst_n   (rst_n),
        .s_data  ({s_input_tlast, s_input_tkeep, s_input_tdata}),
        .s_valid (s_input_tvalid && accept),
        .s_ready (fifo_s_ready),
        .m_data  ({m_out_tlast, m_out_tkeep, m_out_tdata}),
        .m_valid (m_out_tvalid),
        .m_ready (m_out_tready),
        .level   (fifo_level)
    );

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            in_packet_q  <= 1'b0;
            loop_count_q <= 32'd0;
        end else begin
            if (s_fire) begin
                in_packet_q <= !s_input_tlast;
            end
            if (m_fire && m_out_tlast) begin
                loop_count_q <= loop_count_q + 32'd1;
            end
        end
    end

    assign prop_processed = loop_count_q;

    assign status = {prop_gain,                                   // 31:16
                     {(8 - LEVEL_W){1'b0}}, fifo_level,           // 15:8
                     4'd0, prop_bypass, in_packet_q, m_out_tvalid, enable};   // 7:0

endmodule

`default_nettype wire
