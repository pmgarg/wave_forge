// WaveForge RTL library: AXI4-Stream TUSER time stamp (FPGA-XCVR, WINNF-TIME S13).
//
// Watches an AXI4-Stream master interface and drives its TUSER with the time at which the
// current packet's first beat was first offered: in the first cycle with TVALID high at a
// packet start, tuser is time_ns of that cycle (combinational) and is captured; from the next
// cycle to the packet's last handshake (TLAST) the captured value is held. So TUSER carries one
// stamp per packet, it is the same on every beat of the packet, and it does not change while
// TVALID waits for TREADY (AXI4-Stream: TUSER is stable with TDATA). Between packets tuser
// follows time_ns. Stamps are monotonic when time_ns is.
//
// Single clock, synchronous active-low reset. The generated shell instantiates one per uses
// port listed in the implementation's fpga_time.stamp_ports.
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised or
// timed by the WaveForge project.
`default_nettype none

module wf_axis_stamp (
    input  wire logic        clk,
    input  wire logic        rst_n,
    input  wire logic [63:0] time_ns,
    input  wire logic        tvalid,
    input  wire logic        tready,
    input  wire logic        tlast,
    output      logic [63:0] tuser
);

    logic        held_q;      // a packet has been offered and its stamp is held
    logic [63:0] stamp_q;

    assign tuser = held_q ? stamp_q : time_ns;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            held_q  <= 1'b0;
            stamp_q <= '0;
        end else begin
            if (tvalid && !held_q) stamp_q <= time_ns;
            if (tvalid && tready && tlast) held_q <= 1'b0;
            else if (tvalid)               held_q <= 1'b1;
        end
    end

endmodule

`default_nettype wire
