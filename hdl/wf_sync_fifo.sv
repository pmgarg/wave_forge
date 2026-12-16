// WaveForge RTL library: synchronous FIFO with a valid/ready interface on both sides.
//
// - Single clock, synchronous active-low reset.
// - First-word fall-through: m_data is valid whenever m_valid is high.
// - Storage is a register array read combinationally (maps to LUT RAM on most FPGAs);
//   intended for small FIFOs. DEPTH must be a power of two, at least 2.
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
    localparam int unsigned ADDR_W = $clog2(DEPTH)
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

    logic [WIDTH-1:0] mem [DEPTH];
    logic [ADDR_W:0]  wr_ptr_q;
    logic [ADDR_W:0]  rd_ptr_q;

    logic push;
    logic pop;

    assign level   = wr_ptr_q - rd_ptr_q;
    assign s_ready = rst_n && !level[ADDR_W];    // full exactly when level == DEPTH
    assign m_valid = rst_n && (level != '0);
    assign m_data  = mem[rd_ptr_q[ADDR_W-1:0]];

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
            rd_ptr_q <= '0;
        end else begin
            if (push) begin
                wr_ptr_q <= wr_ptr_q + 1'b1;
            end
            if (pop) begin
                rd_ptr_q <= rd_ptr_q + 1'b1;
            end
        end
    end

endmodule

`default_nettype wire
