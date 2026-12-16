// WaveForge RTL library: AXI4-Lite command mailbox (FPGA-XCVR task 1, review 07 F-3 / W-LINK-02).
//
// Control operations of an FPGA component that are bound to the `axi_lite` transport do not get
// an AXI4-Stream port each. Software writes the operation id, the length and the argument words
// into the register block, then rings the doorbell; the core sees one valid/ready command
// interface. A reply (or any FPGA -> CPU message bound to axi_lite) goes the other way: the core
// offers it on a valid/ready reply interface, the mailbox holds it in reply registers and sets
// STATUS.REP_VALID; software reads it and writes 1 to REP_VALID to free the reply registers.
//
// - Instantiated by the generated <Component>_regs block. The register port is that block's:
//   word index of the write (decoded here against BASE), write strobe, data and byte strobes, and
//   a combinational read (word index in, data and hit out; the register block registers it).
// - Single clock, synchronous active-low reset (the register block's reset, not the core's soft
//   reset: a command or a reply survives CONTROL.SOFT_RESET).
// - One command in flight. A doorbell while the previous command has not been taken by the core
//   (STATUS.CMD_BUSY) is refused: the command is dropped and STATUS.CMD_OVERFLOW is set (sticky,
//   write 1 to clear). Software may prepare the next command while one is in flight: the
//   doorbell copies the staging registers into the posted command.
// - One reply held. While STATUS.REP_VALID is set rep_ready is low, so the core waits; nothing is
//   lost. irq = (REP_VALID and IRQ_EN.REPLY) or (CMD_OVERFLOW and IRQ_EN.OVERFLOW), level.
//
// Register map, word index relative to BASE (byte offset = 4 x (BASE + index)):
//   0       MBOX_STATUS    R/W1C bit0 CMD_BUSY (R), bit1 CMD_OVERFLOW (W1C), bit2 REP_VALID (W1C:
//                                 frees the reply registers), bit3 IRQ (R)
//   1       MBOX_DOORBELL  W     bit0 = 1: post the staged command. Reads as 0.
//   2       MBOX_IRQ_EN    RW    bit0 REPLY, bit1 OVERFLOW
//   3       MBOX_CMD_OP    RW    bits 7:0 operation id of the staged command
//   4       MBOX_CMD_LEN   RW    bits 15:0 length of the staged arguments in bytes
//   5       MBOX_REP_OP    R     bits 7:0 operation id of the held reply
//   6       MBOX_REP_LEN   R     bits 15:0 length of the held reply in bytes
//   7       MBOX_COUNT     R     bits 15:0 commands taken by the core, 31:16 replies taken from it
//   8+i     MBOX_CMD_ARGi  RW    staged argument word i (i < WORDS), bytes little-endian
//   8+W+i   MBOX_REP_DATAi R     reply word i
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised or
// timed by the WaveForge project.
`default_nettype none

module wf_cmd_mailbox #(
    parameter  int unsigned IDX_W = 10,          // word-index width of the register block
    parameter  int unsigned BASE  = 16,          // word index of MBOX_STATUS
    parameter  int unsigned WORDS = 4,           // argument / reply words (1..64)
    localparam int unsigned NREGS = 8 + 2 * WORDS
) (
    input  wire logic                 clk,
    input  wire logic                 rst_n,
    // register port
    input  wire logic                 wr_en,
    input  wire logic [IDX_W-1:0]     wr_idx,
    input  wire logic [31:0]          wr_data,
    input  wire logic [3:0]           wr_strb,
    output      logic                 wr_hit,     // wr_idx is a mailbox register
    input  wire logic [IDX_W-1:0]     rd_idx,
    output      logic [31:0]          rd_data,
    output      logic                 rd_hit,
    // command to the core
    output      logic                 cmd_valid,
    input  wire logic                 cmd_ready,
    output      logic [7:0]           cmd_op,
    output      logic [15:0]          cmd_len,
    output      logic [32*WORDS-1:0]  cmd_args,
    // reply from the core
    input  wire logic                 rep_valid,
    output      logic                 rep_ready,
    input  wire logic [7:0]           rep_op,
    input  wire logic [15:0]          rep_len,
    input  wire logic [32*WORDS-1:0]  rep_data,
    // interrupt (level)
    output      logic                 irq
);

    if (WORDS < 1 || WORDS > 64) begin : g_bad_words
        $error("wf_cmd_mailbox: WORDS must be between 1 and 64");
    end

    localparam int unsigned R_STATUS   = 0;
    localparam int unsigned R_DOORBELL = 1;
    localparam int unsigned R_IRQ_EN   = 2;
    localparam int unsigned R_CMD_OP   = 3;
    localparam int unsigned R_CMD_LEN  = 4;
    localparam int unsigned R_REP_OP   = 5;
    localparam int unsigned R_REP_LEN  = 6;
    localparam int unsigned R_COUNT    = 7;
    localparam int unsigned R_ARG      = 8;
    localparam int unsigned R_REP      = 8 + WORDS;

    // ------------------------------------------------------------------ decode
    logic [IDX_W:0] wr_rel, rd_rel;          // one bit wider: no wrap below BASE
    assign wr_rel = {1'b0, wr_idx} - (IDX_W + 1)'(BASE);
    assign rd_rel = {1'b0, rd_idx} - (IDX_W + 1)'(BASE);
    assign wr_hit = ({1'b0, wr_idx} >= (IDX_W + 1)'(BASE)) && (wr_rel < (IDX_W + 1)'(NREGS));
    assign rd_hit = ({1'b0, rd_idx} >= (IDX_W + 1)'(BASE)) && (rd_rel < (IDX_W + 1)'(NREGS));

    // ------------------------------------------------------------------ state
    logic [7:0]          st_op_q;
    logic [15:0]         st_len_q;
    logic [31:0]         st_args_q [WORDS];
    logic [1:0]          irq_en_q;
    logic                busy_q, overflow_q;
    logic [7:0]          cmd_op_q;
    logic [15:0]         cmd_len_q;
    logic [32*WORDS-1:0] cmd_args_q;
    logic                rep_valid_q;
    logic [7:0]          rep_op_q;
    logic [15:0]         rep_len_q;
    logic [32*WORDS-1:0] rep_data_q;
    logic [15:0]         cmd_count_q, rep_count_q;

    logic wr;
    assign wr = wr_en && wr_hit;

    function automatic logic [31:0] merge(input logic [31:0] old, input logic [31:0] data, input logic [3:0] strb);
        logic [31:0] r;
        for (int b = 0; b < 4; b++) r[8*b +: 8] = strb[b] ? data[8*b +: 8] : old[8*b +: 8];
        return r;
    endfunction

    logic [32*WORDS-1:0] st_args_flat;
    always_comb begin
        for (int i = 0; i < WORDS; i++) st_args_flat[32*i +: 32] = st_args_q[i];
    end

    logic doorbell;
    assign doorbell = wr && (wr_rel == (IDX_W + 1)'(R_DOORBELL)) && wr_strb[0] && wr_data[0];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_op_q     <= '0;
            st_len_q    <= '0;
            for (int i = 0; i < WORDS; i++) st_args_q[i] <= '0;
            irq_en_q    <= '0;
            busy_q      <= 1'b0;
            overflow_q  <= 1'b0;
            cmd_op_q    <= '0;
            cmd_len_q   <= '0;
            cmd_args_q  <= '0;
            rep_valid_q <= 1'b0;
            rep_op_q    <= '0;
            rep_len_q   <= '0;
            rep_data_q  <= '0;
            cmd_count_q <= '0;
            rep_count_q <= '0;
        end else begin
            // staging registers and controls
            if (wr) begin
                if (wr_rel == (IDX_W + 1)'(R_IRQ_EN) && wr_strb[0]) irq_en_q <= wr_data[1:0];
                if (wr_rel == (IDX_W + 1)'(R_CMD_OP) && wr_strb[0]) st_op_q <= wr_data[7:0];
                if (wr_rel == (IDX_W + 1)'(R_CMD_LEN)) begin
                    if (wr_strb[0]) st_len_q[7:0]  <= wr_data[7:0];
                    if (wr_strb[1]) st_len_q[15:8] <= wr_data[15:8];
                end
                for (int i = 0; i < WORDS; i++)
                    if (wr_rel == (IDX_W + 1)'(R_ARG + i)) st_args_q[i] <= merge(st_args_q[i], wr_data, wr_strb);
            end
            // command: taken by the core, posted by the doorbell (same cycle: the old one leaves)
            if (cmd_valid && cmd_ready) begin
                busy_q      <= 1'b0;
                cmd_count_q <= cmd_count_q + 16'd1;
            end
            if (doorbell) begin
                if (busy_q && !(cmd_valid && cmd_ready)) begin
                    overflow_q <= 1'b1;
                end else begin
                    busy_q     <= 1'b1;
                    cmd_op_q   <= st_op_q;
                    cmd_len_q  <= st_len_q;
                    cmd_args_q <= st_args_flat;
                end
            end
            // reply: freed by software (W1C), captured from the core
            if (wr && wr_rel == (IDX_W + 1)'(R_STATUS) && wr_strb[0]) begin
                if (wr_data[1]) overflow_q <= 1'b0;
                if (wr_data[2]) rep_valid_q <= 1'b0;
            end
            if (rep_valid && rep_ready) begin
                rep_valid_q <= 1'b1;
                rep_op_q    <= rep_op;
                rep_len_q   <= rep_len;
                rep_data_q  <= rep_data;
                rep_count_q <= rep_count_q + 16'd1;
            end
        end
    end

    assign cmd_valid = busy_q;
    assign cmd_op    = cmd_op_q;
    assign cmd_len   = cmd_len_q;
    assign cmd_args  = cmd_args_q;
    assign rep_ready = !rep_valid_q;
    assign irq       = (rep_valid_q && irq_en_q[0]) || (overflow_q && irq_en_q[1]);

    // ------------------------------------------------------------------ read
    always_comb begin
        rd_data = 32'd0;
        if (rd_hit) begin
            if (rd_rel == (IDX_W + 1)'(R_STATUS))   rd_data = {28'd0, irq, rep_valid_q, overflow_q, busy_q};
            if (rd_rel == (IDX_W + 1)'(R_IRQ_EN))   rd_data = {30'd0, irq_en_q};
            if (rd_rel == (IDX_W + 1)'(R_CMD_OP))   rd_data = {24'd0, st_op_q};
            if (rd_rel == (IDX_W + 1)'(R_CMD_LEN))  rd_data = {16'd0, st_len_q};
            if (rd_rel == (IDX_W + 1)'(R_REP_OP))   rd_data = {24'd0, rep_op_q};
            if (rd_rel == (IDX_W + 1)'(R_REP_LEN))  rd_data = {16'd0, rep_len_q};
            if (rd_rel == (IDX_W + 1)'(R_COUNT))    rd_data = {rep_count_q, cmd_count_q};
            for (int i = 0; i < WORDS; i++) begin
                if (rd_rel == (IDX_W + 1)'(R_ARG + i)) rd_data = st_args_q[i];
                if (rd_rel == (IDX_W + 1)'(R_REP + i)) rd_data = rep_data_q[32*i +: 32];
            end
        end
    end

endmodule

`default_nettype wire
