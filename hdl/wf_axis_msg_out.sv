// WaveForge RTL library: queue of fixed-size messages sent as AXI4-Stream packets (FPGA-XCVR).
//
// A core that emits notification messages (events, errors, reports) writes each one as a packed
// little-endian byte vector (byte i in bits 8*i+7:8*i, the WaveForge wire encoding of the
// message) into s_msg with s_valid/s_ready. The messages wait in a wf_sync_fifo of DEPTH entries
// and leave on the AXI4-Stream master one packet each: ceil(BYTES / KEEP_W) beats, bytes in
// order, TKEEP marking the bytes of the last beat, TLAST on the last beat. TDATA, TKEEP and TLAST
// are stable while TVALID waits for TREADY.
//
// Single clock, synchronous active-low reset. Hand-written library source (not generated).
// Simulated with Verilator; not synthesised or timed by the WaveForge project.
`default_nettype none

module wf_axis_msg_out #(
    parameter  int unsigned BYTES  = 16,
    parameter  int unsigned DEPTH  = 8,          // power of two, at least 2 (wf_sync_fifo)
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8,
    localparam int unsigned BEATS  = (BYTES + KEEP_W - 1) / KEEP_W,
    localparam int unsigned BEAT_W = BEATS > 1 ? $clog2(BEATS) : 1
) (
    input  wire logic                 clk,
    input  wire logic                 rst_n,
    input  wire logic [8*BYTES-1:0]   s_msg,
    input  wire logic                 s_valid,
    output      logic                 s_ready,
    output      logic [DATA_W-1:0]    m_tdata,
    output      logic [KEEP_W-1:0]    m_tkeep,
    output      logic                 m_tlast,
    output      logic                 m_tvalid,
    input  wire logic                 m_tready,
    output      logic [$clog2(DEPTH):0] level      // messages queued (the one being sent included)
);

    if (DATA_W % 8 != 0 || DATA_W < 8) begin : g_bad_width
        $error("wf_axis_msg_out: DATA_W must be a multiple of 8");
    end
    if (BYTES < 1) begin : g_bad_bytes
        $error("wf_axis_msg_out: BYTES must be at least 1");
    end

    logic [8*BYTES-1:0] head;
    logic               head_valid, pop;
    logic [BEAT_W-1:0]  beat_q;

    wf_sync_fifo #(.WIDTH(8 * BYTES), .DEPTH(DEPTH), .REG_READ(0)) u_fifo (
        .clk     (clk),
        .rst_n   (rst_n),
        .s_data  (s_msg),
        .s_valid (s_valid),
        .s_ready (s_ready),
        .m_data  (head),
        .m_valid (head_valid),
        .m_ready (pop),
        .level   (level)
    );

    assign m_tvalid = head_valid;
    assign m_tlast  = int'(beat_q) == BEATS - 1;
    assign pop      = m_tvalid && m_tready && m_tlast;

    always_comb begin
        m_tdata = '0;
        m_tkeep = '0;
        for (int b = 0; b < KEEP_W; b++) begin
            if (int'(beat_q) * KEEP_W + b < BYTES) begin
                m_tdata[8*b +: 8] = head[8*(int'(beat_q) * KEEP_W + b) +: 8];
                m_tkeep[b]        = 1'b1;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            beat_q <= '0;
        end else if (m_tvalid && m_tready) begin
            beat_q <= m_tlast ? '0 : beat_q + BEAT_W'(1);
        end
    end

endmodule

`default_nettype wire
