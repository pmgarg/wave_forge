// EchoCore_core: user logic of the mailbox test fixture (tests/fpga/mbox, FPGA-XCVR).
//
// Hand-written test core. Commands arrive through the AXI4-Lite command mailbox:
//   op MBOX_OP_CTL_ECHO (EchoReq: tag u32, a u32, b u64)
//       reply MBOX_REP_CTL_ECHO_REPLY (EchoRep: tag u32, sum u64, time_ns u64) with
//       sum = a + b * scale and time_ns = the PL time when the reply was made.
//   op MBOX_OP_CTL_POKE (Poke: count u16)
//       `count` Tick packets (seq u32, time_ns u64) on the stream port 'ticks'; seq counts
//       from 0 since reset, time_ns is the PL time when the packet was built. The shell adds
//       the TUSER stamp.
// The core waits prop_delay_cycles cycles before it takes each command, so a software side
// that posts back to back meets a busy mailbox. A command is taken only when the previous
// reply has been taken by the mailbox and no ticks are being sent.
// wf:tb stream-model=none
`default_nettype none

module EchoCore_core #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic               enable,
    output      logic [31:0]        status,
    input  wire logic [63:0]        time_ns,

    // properties
    input  wire logic [31:0]        prop_scale,
    input  wire logic [31:0]        prop_delay_cycles,
    output      logic [31:0]        prop_echoes,
    output      logic [31:0]        prop_ticks_sent,

    // AXI4-Lite command mailbox
    input  wire logic               cmd_valid,
    output      logic               cmd_ready,
    input  wire logic [7:0]         cmd_op,
    input  wire logic [15:0]        cmd_len,
    input  wire logic [159:0]       cmd_args,
    output      logic               rep_valid,
    input  wire logic               rep_ready,
    output      logic [7:0]         rep_op,
    output      logic [15:0]        rep_len,
    output      logic [159:0]       rep_data,

    // uses port 'ticks' (message Tick): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_ticks_tdata,
    output      logic [KEEP_W-1:0]  m_ticks_tkeep,
    output      logic               m_ticks_tlast,
    output      logic               m_ticks_tvalid,
    input  wire logic               m_ticks_tready
);

    import EchoCore_regs_pkg::*;

    localparam int unsigned TICK_BYTES = 12;
    localparam int unsigned TICK_BEATS = (TICK_BYTES + KEEP_W - 1) / KEEP_W;

    logic [31:0] wait_q;          // cycles waited for the current command
    logic        rep_valid_q;
    logic [7:0]  rep_op_q;
    logic [15:0] rep_len_q;
    logic [159:0] rep_data_q;
    logic [15:0] ticks_left_q;    // ticks still to send for the current poke
    logic [31:0] tick_seq_q;
    logic [95:0] tick_q;          // the packet being sent
    logic [7:0]  beat_q;
    logic        tick_active_q;
    logic [31:0] echoes_q, ticks_sent_q;
    logic [31:0] bad_cmds_q;

    logic idle, take;
    assign idle      = !rep_valid_q && !tick_active_q && ticks_left_q == 16'd0;
    assign cmd_ready = enable && idle && wait_q >= prop_delay_cycles;
    assign take      = cmd_valid && cmd_ready;

    // command fields
    logic [31:0] req_tag, req_a;
    logic [63:0] req_b;
    logic [15:0] poke_count;
    assign req_tag    = cmd_args[31:0];
    assign req_a      = cmd_args[63:32];
    assign req_b      = cmd_args[127:64];
    assign poke_count = cmd_args[15:0];

    logic m_fire;
    assign m_fire = m_ticks_tvalid && m_ticks_tready;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wait_q        <= '0;
            rep_valid_q   <= 1'b0;
            rep_op_q      <= '0;
            rep_len_q     <= '0;
            rep_data_q    <= '0;
            ticks_left_q  <= '0;
            tick_seq_q    <= '0;
            tick_q        <= '0;
            beat_q        <= '0;
            tick_active_q <= 1'b0;
            echoes_q      <= '0;
            ticks_sent_q  <= '0;
            bad_cmds_q    <= '0;
        end else begin
            // wait before each command
            if (take || !cmd_valid) wait_q <= '0;
            else if (idle && wait_q != 32'hFFFF_FFFF) wait_q <= wait_q + 32'd1;

            if (take) begin
                if (cmd_op == MBOX_OP_CTL_ECHO && cmd_len == 16'd16) begin
                    rep_valid_q <= 1'b1;
                    rep_op_q    <= MBOX_REP_CTL_ECHO_REPLY;
                    rep_len_q   <= 16'd20;
                    rep_data_q  <= {time_ns, req_b * {32'd0, prop_scale} + {32'd0, req_a}, req_tag};
                    echoes_q    <= echoes_q + 32'd1;
                end else if (cmd_op == MBOX_OP_CTL_POKE && cmd_len == 16'd2) begin
                    ticks_left_q <= poke_count;
                end else begin
                    bad_cmds_q <= bad_cmds_q + 32'd1;
                end
            end
            if (rep_valid_q && rep_ready) rep_valid_q <= 1'b0;

            // ticks: build a packet, send it beat by beat
            if (!tick_active_q && ticks_left_q != 16'd0) begin
                tick_q        <= {time_ns, tick_seq_q};
                tick_seq_q    <= tick_seq_q + 32'd1;
                ticks_left_q  <= ticks_left_q - 16'd1;
                beat_q        <= '0;
                tick_active_q <= 1'b1;
            end
            if (m_fire) begin
                if (m_ticks_tlast) begin
                    tick_active_q <= 1'b0;
                    ticks_sent_q  <= ticks_sent_q + 32'd1;
                end else begin
                    beat_q <= beat_q + 8'd1;
                end
            end
        end
    end

    assign rep_valid = rep_valid_q;
    assign rep_op    = rep_op_q;
    assign rep_len   = rep_len_q;
    assign rep_data  = rep_data_q;

    // little-endian byte packing of the 12-byte Tick into DATA_W beats
    always_comb begin
        m_ticks_tdata = '0;
        m_ticks_tkeep = '0;
        for (int b = 0; b < KEEP_W; b++) begin
            if (int'(beat_q) * KEEP_W + b < TICK_BYTES) begin
                m_ticks_tdata[8*b +: 8] = tick_q[8*(int'(beat_q) * KEEP_W + b) +: 8];
                m_ticks_tkeep[b]        = 1'b1;
            end
        end
    end
    assign m_ticks_tvalid = tick_active_q;
    assign m_ticks_tlast  = int'(beat_q) == TICK_BEATS - 1;

    assign prop_echoes     = echoes_q;
    assign prop_ticks_sent = ticks_sent_q;
    assign status          = {bad_cmds_q[15:0], 13'd0, tick_active_q, rep_valid_q, cmd_ready};

    logic unused_ok;
    assign unused_ok = &{1'b0, cmd_args[159:128]};

endmodule

`default_nettype wire
