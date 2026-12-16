// WaveForge RTL library: synchronous FIFO with a valid/ready interface on both sides.
//
// - Single clock, synchronous active-low reset.
// - First-word fall-through: m_data is valid whenever m_valid is high.
// - Two read architectures (review 05, F-13), the same interface and level/full/empty rules:
//     REG_READ = 0   the memory is read combinationally (m_data straight from the array): maps
//                    to distributed (LUT) RAM; a word written in cycle t is offered in t+1.
//     REG_READ = 1   the memory is read through a register (synchronous read with enable, the
//                    form block RAM needs) into an output stage: a word written in cycle t is
//                    offered in t+2; back-to-back reads still run at one word per cycle.
//     REG_READ = -1  (default) automatic: registered from AUTO_REG_READ_DEPTH (128) words on.
//   DEPTH must be a power of two, at least 2.
// - No combinational path between the two sides: s_ready depends only on the fill level
//   registers and rst_n, m_valid likewise.
// - While rst_n is low, s_ready and m_valid are low: no word is written or offered during
//   reset, however short the reset (AXI4-Stream: TVALID low and nothing accepted in reset).
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised
// or timed by the WaveForge project.
`default_nettype none

module wf_sync_fifo #(
    parameter  int unsigned WIDTH  = 8,
    parameter  int unsigned DEPTH  = 16,
    parameter  int          REG_READ = -1,     // -1 automatic, 0 combinational, 1 registered read
    localparam int unsigned ADDR_W = $clog2(DEPTH),
    localparam int unsigned AUTO_REG_READ_DEPTH = 128,
    localparam bit          USE_REG_READ = (REG_READ < 0) ? (DEPTH >= AUTO_REG_READ_DEPTH) : (REG_READ != 0)
) (
    input  wire logic              clk,
    input  wire logic              rst_n,
    // write side
    input  wire logic [WIDTH-1:0]  s_data,
    input  wire logic              s_valid,
    output      logic              s_ready,
    // read side
    output      logic [WIDTH-1:0]  m_data,
    output      logic              m_valid,
    input  wire logic              m_ready,
    // number of stored words, 0..DEPTH
    output      logic [ADDR_W:0]   level
);

    // Parameter guard. $error alone is not honoured by every tool (Icarus accepts a bad DEPTH
    // silently, Yosys only warns), so the block also instantiates a module that does not
    // exist: every tool stops at an unresolved module. Verilator resolves modules even in a
    // generate block that is not elaborated, and it honours $error, so it skips the instance.
    if (DEPTH < 2 || (DEPTH & (DEPTH - 1)) != 0) begin : g_bad_depth
        $error("wf_sync_fifo: DEPTH must be a power of two >= 2");
`ifndef VERILATOR
        wf_sync_fifo__DEPTH_must_be_a_power_of_two_at_least_2 u_bad_parameter ();
`endif
    end
    if (REG_READ < -1 || REG_READ > 1) begin : g_bad_reg_read
        $error("wf_sync_fifo: REG_READ must be -1 (automatic), 0 (combinational) or 1 (registered)");
`ifndef VERILATOR
        wf_sync_fifo__REG_READ_must_be_minus_1_0_or_1 u_bad_parameter ();
`endif
    end

    logic [WIDTH-1:0] mem [DEPTH];
    logic [ADDR_W:0]  wr_ptr_q;
    logic [ADDR_W:0]  rd_ptr_q;

    logic push;
    logic pop;

    assign s_ready = rst_n && !level[ADDR_W];    // full exactly when level == DEPTH
    assign push = s_valid && s_ready;
    assign pop  = m_valid && m_ready;

    always_ff @(posedge clk) begin
        if (push) begin
            mem[wr_ptr_q[ADDR_W-1:0]] <= s_data;
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wr_ptr_q <= '0;
        end else if (push) begin
            wr_ptr_q <= wr_ptr_q + 1'b1;
        end
    end

    if (!USE_REG_READ) begin : g_comb_read
        // ---- combinational read: the oldest word is mem[rd_ptr]
        assign level   = wr_ptr_q - rd_ptr_q;
        assign m_valid = rst_n && (level != '0);
        assign m_data  = mem[rd_ptr_q[ADDR_W-1:0]];

        always_ff @(posedge clk) begin
            if (!rst_n) begin
                rd_ptr_q <= '0;
            end else if (pop) begin
                rd_ptr_q <= rd_ptr_q + 1'b1;
            end
        end
    end else begin : g_reg_read
        // ---- registered read: rd_ptr is the next word to fetch from the memory; the oldest
        // word sits in the output register out_q. A fetch happens when the memory holds a word
        // and the output register is empty or being emptied, so a stream of pops is served
        // every cycle. The fetched address never equals the one written in the same cycle
        // (fetch needs wr_ptr != rd_ptr; a full memory takes no write).
        logic [WIDTH-1:0] out_q;
        logic             out_valid_q;
        logic             fetch;

        assign fetch   = (wr_ptr_q != rd_ptr_q) && (!out_valid_q || pop);
        assign level   = (wr_ptr_q - rd_ptr_q) + {{ADDR_W{1'b0}}, out_valid_q};
        assign m_valid = rst_n && out_valid_q;
        assign m_data  = out_q;

        always_ff @(posedge clk) begin
            if (fetch) begin
                out_q <= mem[rd_ptr_q[ADDR_W-1:0]];
            end
        end

        always_ff @(posedge clk) begin
            if (!rst_n) begin
                rd_ptr_q    <= '0;
                out_valid_q <= 1'b0;
            end else if (fetch) begin
                rd_ptr_q    <= rd_ptr_q + 1'b1;
                out_valid_q <= 1'b1;
            end else if (pop) begin
                out_valid_q <= 1'b0;
            end
        end
    end

endmodule

`default_nettype wire
