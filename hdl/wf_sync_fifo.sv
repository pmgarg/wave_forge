// WaveForge RTL library: synchronous FIFO with a valid/ready interface on both sides.
//
// - Single clock, synchronous active-low reset.
// - First-word fall-through: m_data is valid whenever m_valid is high.
// - Storage is a register array read combinationally (maps to LUT RAM on most FPGAs);
//   intended for small FIFOs. DEPTH must be a power of two, at least 2.
// - No combinational path between the two sides: s_ready depends only on the fill level
//   registers, m_valid likewise.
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

    if (DEPTH < 2 || (DEPTH & (DEPTH - 1)) != 0) begin : g_bad_depth
        $error("wf_sync_fifo: DEPTH must be a power of two >= 2");
    end

    logic [WIDTH-1:0] mem [DEPTH];
    logic [ADDR_W:0]  wr_ptr_q;
    logic [ADDR_W:0]  rd_ptr_q;

    logic push;
    logic pop;

    assign level   = wr_ptr_q - rd_ptr_q;
    assign s_ready = !level[ADDR_W];          // full exactly when level == DEPTH
    assign m_valid = (level != '0);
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
