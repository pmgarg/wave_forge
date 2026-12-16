// WaveForge RTL library: AXI4-Stream time gate (WINNF-XCVR, docs/review/07 section 4.5).
//
// Holds each AXI4-Stream packet until the transceiver time reaches the packet's start time,
// then lets the whole packet through. This is what a burst at an absolute time needs on the
// FPGA side: the software queues the samples early, the gate puts them on air on time.
//
// - The start time (ns, 64 bits) travels in s_tuser of the packet's first beat; 0 means
//   "at once". time_ns is the running transceiver time, normally the time_ns output of
//   hdl/wf_time_counter.sv.
// - The first beat is not accepted (s_tready low) until time_ns >= start. The gate then
//   decides in that cycle and forwards from the next one; m_tuser carries the release time
//   (time_ns when the gate opened) on every beat of the packet, for the receive stamp.
// - Late: when the gate opens with time_ns > start + late_threshold_ns the packet is late.
//   late_count counts it and `late` pulses for one cycle. With drop_late high a late packet
//   is consumed and discarded (dropped_count) instead of forwarded.
// - Underflow: after the gate opened, a cycle in which the downstream side is ready but the
//   source has no beat before the end of the packet is an underflow (samples did not arrive
//   back to back). underflow_count counts packets with at least one such cycle.
// - Single clock, synchronous active-low reset. In the open state the data path is
//   combinational from s_* to m_* (no register slice); put wf_axis_register_slice after the
//   gate where timing needs it.
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised
// or timed by the WaveForge project.
`default_nettype none

module wf_axis_time_gate #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic [63:0]        time_ns,
    input  wire logic [31:0]        late_threshold_ns,
    input  wire logic               drop_late,
    // slave side: packets with the start time in s_tuser of the first beat
    input  wire logic [DATA_W-1:0]  s_tdata,
    input  wire logic [KEEP_W-1:0]  s_tkeep,
    input  wire logic [63:0]        s_tuser,
    input  wire logic               s_tlast,
    input  wire logic               s_tvalid,
    output      logic               s_tready,
    // master side: the packet after the gate, m_tuser = release time
    output      logic [DATA_W-1:0]  m_tdata,
    output      logic [KEEP_W-1:0]  m_tkeep,
    output      logic [63:0]        m_tuser,
    output      logic               m_tlast,
    output      logic               m_tvalid,
    input  wire logic               m_tready,
    // status
    output      logic               waiting,         // a first beat is held for its start time
    output      logic               late,            // one-cycle pulse: a late packet was released or dropped
    output      logic [31:0]        packet_count,    // packets forwarded
    output      logic [31:0]        late_count,
    output      logic [31:0]        dropped_count,
    output      logic [31:0]        underflow_count
);

    if (DATA_W < 8 || (DATA_W % 8) != 0) begin : g_bad_width
        $error("wf_axis_time_gate: DATA_W must be a multiple of 8");
`ifndef VERILATOR
        wf_axis_time_gate__DATA_W_must_be_a_multiple_of_8 u_bad_parameter ();
`endif
    end

    typedef enum logic [1:0] {S_IDLE = 2'd0, S_PASS = 2'd1, S_DROP = 2'd2} state_t;

    state_t      state_q;
    logic [63:0] release_q;
    logic        underflow_seen_q;

    logic        due;
    logic        is_late;
    logic [64:0] deadline;

    // 65-bit sum: a start time close to 2^64 cannot wrap into "late".
    assign deadline = {1'b0, s_tuser} + {33'd0, late_threshold_ns};
    assign due      = (s_tuser == 64'd0) || (time_ns >= s_tuser);
    assign is_late  = (s_tuser != 64'd0) && ({1'b0, time_ns} > deadline);

    assign waiting  = rst_n && state_q == S_IDLE && s_tvalid && !due;

    always_comb begin
        unique case (state_q)
            S_PASS:  s_tready = rst_n && m_tready;
            S_DROP:  s_tready = rst_n;
            default: s_tready = 1'b0;
        endcase
    end

    assign m_tvalid = rst_n && state_q == S_PASS && s_tvalid;
    assign m_tdata  = s_tdata;
    assign m_tkeep  = s_tkeep;
    assign m_tlast  = s_tlast;
    assign m_tuser  = release_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state_q          <= S_IDLE;
            release_q        <= 64'd0;
            underflow_seen_q <= 1'b0;
            late             <= 1'b0;
            packet_count     <= 32'd0;
            late_count       <= 32'd0;
            dropped_count    <= 32'd0;
            underflow_count  <= 32'd0;
        end else begin
            late <= 1'b0;
            unique case (state_q)
                S_IDLE: begin
                    if (s_tvalid && due) begin
                        release_q        <= time_ns;
                        underflow_seen_q <= 1'b0;
                        if (is_late) begin
                            late       <= 1'b1;
                            late_count <= late_count + 32'd1;
                        end
                        state_q <= (is_late && drop_late) ? S_DROP : S_PASS;
                    end
                end
                S_PASS: begin
                    if (m_tready && !s_tvalid && !underflow_seen_q) begin
                        underflow_seen_q <= 1'b1;
                        underflow_count  <= underflow_count + 32'd1;
                    end
                    if (s_tvalid && m_tready && s_tlast) begin
                        packet_count <= packet_count + 32'd1;
                        state_q      <= S_IDLE;
                    end
                end
                S_DROP: begin
                    if (s_tvalid && s_tlast) begin
                        dropped_count <= dropped_count + 32'd1;
                        state_q       <= S_IDLE;
                    end
                end
                default: state_q <= S_IDLE;
            endcase
        end
    end

endmodule

`default_nettype wire
