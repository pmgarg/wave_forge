// WaveForge RTL library: sequential unsigned divider (FPGA-XCVR).
//
// quotient = dividend / divisor, remainder = dividend % divisor, for an N-bit dividend and a
// D-bit divisor (D <= N), one quotient bit per clock (restoring division): a division takes N
// cycles from the start pulse to done. Division by zero gives quotient all ones and remainder =
// the low D bits of the dividend, flagged by div_by_zero; it is done after one cycle.
//
// Handshake: start is taken when busy is low (operands sampled in that cycle); done pulses for one
// cycle when the result is valid, and the result holds until the next start. A start while busy
// is ignored.
//
// Single clock, synchronous active-low reset. Hand-written library source (not generated).
// Simulated with Verilator; not synthesised or timed by the WaveForge project.
`default_nettype none

module wf_divu #(
    parameter int unsigned N = 64,      // dividend and quotient width
    parameter int unsigned D = 32       // divisor and remainder width
) (
    input  wire logic         clk,
    input  wire logic         rst_n,
    input  wire logic         start,
    input  wire logic [N-1:0] dividend,
    input  wire logic [D-1:0] divisor,
    output      logic         busy,
    output      logic         done,
    output      logic [N-1:0] quotient,
    output      logic [D-1:0] remainder,
    output      logic         div_by_zero
);

    if (D > N || D < 1) begin : g_bad_width
        $error("wf_divu: D must be between 1 and N");
    end

    localparam int unsigned CW = $clog2(N + 1);

    logic [N-1:0] q_q;          // dividend bits shift out at the top, quotient bits in at the bottom
    logic [D-1:0] r_q;          // partial remainder (< divisor)
    logic [D-1:0] d_q;
    logic [CW-1:0] n_q;         // bits still to do
    logic         zero_q;

    logic [D:0] r_shift, r_sub;
    assign r_shift = {r_q, q_q[N-1]};
    assign r_sub   = r_shift - {1'b0, d_q};

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            q_q    <= '0;
            r_q    <= '0;
            d_q    <= '0;
            n_q    <= '0;
            zero_q <= 1'b0;
            busy   <= 1'b0;
            done   <= 1'b0;
        end else begin
            done <= 1'b0;
            if (!busy) begin
                if (start) begin
                    zero_q <= divisor == '0;
                    q_q    <= divisor == '0 ? '1 : dividend;
                    r_q    <= divisor == '0 ? dividend[D-1:0] : '0;
                    d_q    <= divisor;
                    n_q    <= divisor == '0 ? CW'(1) : CW'(N);
                    busy   <= 1'b1;
                end
            end else begin
                if (zero_q) begin
                    // result already in place
                end else if (r_sub[D] == 1'b0) begin   // r_shift >= divisor
                    r_q <= r_sub[D-1:0];
                    q_q <= {q_q[N-2:0], 1'b1};
                end else begin
                    r_q <= r_shift[D-1:0];        // r_shift < divisor: top bit is 0
                    q_q <= {q_q[N-2:0], 1'b0};
                end
                n_q <= n_q - CW'(1);
                if (n_q == CW'(1)) begin
                    busy <= 1'b0;
                    done <= 1'b1;
                end
            end
        end
    end

    assign quotient    = q_q;
    assign remainder   = r_q;
    assign div_by_zero = zero_q;

endmodule

`default_nettype wire
