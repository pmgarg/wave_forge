// WaveForge RTL library: AXI4-Stream register slice (skid buffer).
//
// - Single clock, synchronous active-low reset.
// - Every output (m_tdata, m_tkeep, m_tlast, m_tvalid and s_tready) comes straight from a
//   flip-flop (TVALID and TREADY gated with rst_n only), so the slice cuts all combinational
//   paths between its two sides.
// - While rst_n is low, s_tready and m_tvalid are low: no beat is accepted or offered during
//   reset, however short the reset.
// - Full throughput: one beat per cycle when the downstream side is ready.
// - TVALID, once asserted on the master side, stays asserted with stable data until
//   TREADY (AXI4-Stream rule); the slave side accepts TREADY-before-TVALID.
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised
// or timed by the WaveForge project.
`default_nettype none

module wf_axis_register_slice #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    // slave side
    input  wire logic [DATA_W-1:0]  s_tdata,
    input  wire logic [KEEP_W-1:0]  s_tkeep,
    input  wire logic               s_tlast,
    input  wire logic               s_tvalid,
    output      logic               s_tready,
    // master side
    output      logic [DATA_W-1:0]  m_tdata,
    output      logic [KEEP_W-1:0]  m_tkeep,
    output      logic               m_tlast,
    output      logic               m_tvalid,
    input  wire logic               m_tready
);

    // Parameter guard: $error for the message, and an unresolvable module so that every tool
    // (also those that ignore $error in a generate block) stops. Not for Verilator, which
    // honours $error and would resolve the module even when the block is not elaborated.
    if (DATA_W < 8 || (DATA_W % 8) != 0) begin : g_bad_width
        $error("wf_axis_register_slice: DATA_W must be a multiple of 8");
`ifndef VERILATOR
        wf_axis_register_slice__DATA_W_must_be_a_multiple_of_8 u_bad_parameter ();
`endif
    end

    localparam int unsigned BEAT_W = DATA_W + KEEP_W + 1;

    logic [BEAT_W-1:0] s_beat;
    logic [BEAT_W-1:0] out_q;
    logic [BEAT_W-1:0] skid_q;
    logic              out_valid_q;
    logic              skid_valid_q;

    logic s_fire;
    logic out_can_load;

    assign s_beat       = {s_tlast, s_tkeep, s_tdata};
    assign s_tready     = rst_n && !skid_valid_q;
    assign s_fire       = s_tvalid && s_tready;
    assign out_can_load = m_tready || !out_valid_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            out_valid_q  <= 1'b0;
            skid_valid_q <= 1'b0;
        end else if (out_can_load) begin
            // The output register is free or is being read this cycle: refill it from the
            // skid register first (older data), otherwise straight from the input.
            out_valid_q  <= skid_valid_q || s_fire;
            skid_valid_q <= 1'b0;
        end else if (s_fire) begin
            // Output stalled while a beat arrives: park it and drop s_tready.
            skid_valid_q <= 1'b1;
        end
    end

    always_ff @(posedge clk) begin
        if (out_can_load) begin
            out_q <= skid_valid_q ? skid_q : s_beat;
        end
        if (s_fire) begin
            skid_q <= s_beat;
        end
    end

    assign {m_tlast, m_tkeep, m_tdata} = out_q;
    assign m_tvalid                    = rst_n && out_valid_q;

endmodule

`default_nettype wire
