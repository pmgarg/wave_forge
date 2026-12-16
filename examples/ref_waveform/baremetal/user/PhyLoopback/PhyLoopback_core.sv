// PhyLoopback_core: user logic of component PhyLoopback (reference waveform).
//
// USER-OWNED FILE. WaveForge created the skeleton once and never overwrites it; this is
// the hand-written body for the reference waveform.
//
// Function: a digital loopback. Every packet received on the provides port 'tx' is sent
// back unchanged on the uses port 'rx' through a small synchronous FIFO.
//   - Backpressure: when 'rx' stalls the FIFO fills and s_tx_tready drops; nothing is lost.
//   - CONTROL.ENABLE: no new packet is accepted while enable is 0. A packet that has
//     already started is taken to its last beat, and what is in the FIFO still drains.
//   - prop_loop_count (read-only property 'loop_count'): packets completed on 'rx'
//     (wraps at 2^32); cleared by reset, including CONTROL.SOFT_RESET.
//   - prop_gain (read-write property 'gain'): a digital loopback has no use for a gain;
//     the value is only mirrored into STATUS[31:24] to show a property reaching the core.
//   - STATUS: bit 0 = enable, bit 1 = FIFO not empty, bit 2 = an input packet is in
//     progress, bits 15:8 = FIFO fill level in beats, bits 31:24 = gain[7:0].
//
// The shell places a register slice on each stream, so the combinational TREADY/TVALID
// paths below stop at the shell. One clock domain; simulated with Verilator only (not
// synthesised, not timed, not run on hardware).
//
// Testbench directive (read by gen/fpga/sim/Makefile, passed to the generated testbench):
// wf:tb stream-model=loopback packet-counter=loop_count
`default_nettype none

module PhyLoopback_core #(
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

    // Gate on packet boundaries: start a packet only while enabled, always finish it.
    assign accept      = enable || in_packet_q;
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

    assign status = {prop_gain[7:0],                              // 31:24
                     8'd0,                                        // 23:16
                     {(8 - LEVEL_W){1'b0}}, fifo_level,           // 15:8
                     5'd0, in_packet_q, m_rx_tvalid, enable};     // 7:0

    // The loopback does not use the upper gain bits.
    logic unused_ok;
    assign unused_ok = &{1'b0, prop_gain[31:8]};

endmodule

`default_nettype wire
