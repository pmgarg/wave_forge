// WaveForge RTL library: free-running time-stamp counter (terminal time in the PL).
//
// Package WINNF-TIME. A 64-bit count of nanoseconds that advances every clock by a programmable
// fixed-point increment (TIME_INCR, Q8.24 ns per cycle). Changing the increment changes the
// rate without a jump, which is how a disciplining loop in software steers it (WInnForum
// TS-3004 §1.5.3.1 describes terminal time as such a counter). The value is never stepped once
// the counter runs: LOAD is accepted only while the counter is disabled (after reset).
//
// - Single clock, synchronous active-low reset (as the rest of the library).
// - time_ns: the count, to cores that stamp samples or schedule bursts.
// - Register port: word index, write and read strobes, combinational read data. Every 64-bit
//   value software reads is read LO then HI, and the LO read latches the high word of the same
//   value (review 05 F-10 convention): TIME_LO latches the count's high word into TIME_HI,
//   PPS_CAP_LO the PPS capture's into PPS_CAP_HI, STROBE_CAP_LO the strobe capture's into
//   STROBE_CAP_HI. A capture that lands between the two reads therefore does not tear the pair
//   (FPGA-XCVR; version 1 returned the live high word of the captures). A HI read alone
//   returns the word latched by the last LO read of that pair (0 after reset).
// - pps_in: asynchronous pin, two-flop synchroniser, rising edge captured into PPS_CAP. The
//   capture is the count two cycles after the clock edge that first samples the pin high;
//   software subtracts 2 x increment if it needs the count at that edge.
// - strobe_in: synchronous to clk, rising edge captured into STROBE_CAP in the same cycle.
// - Alarm: CTRL.ALARM_ARM arms a compare against ALARM; when time_ns >= ALARM the alarm output
//   pulses for one cycle, STATUS.ALARM is set and the arm bit clears.
//
// Register map (32-bit words, byte offset = 4 x index):
//   0 TIME_LO        R   low word of the count; latches the high word
//   1 TIME_HI        R   high word latched by the last TIME_LO read
//   2 TIME_INCR      RW  ns per cycle, Q8.24 (reset value RESET_INCR)
//   3 CTRL           RW  bit0 ENABLE, bit1 LOAD (write 1, self-clearing, only while ENABLE is 0),
//                        bit2 PPS_EN, bit3 ALARM_ARM (clears when the alarm fires)
//   4 LOAD_LO        RW  value LOAD copies into the count (fraction cleared)
//   5 LOAD_HI        RW
//   6 PPS_CAP_LO     R   count at the last PPS edge (while PPS_EN), low word; latches the high word
//   7 PPS_CAP_HI     R   high word latched by the last PPS_CAP_LO read
//   8 STROBE_CAP_LO  R   count at the last strobe edge, low word; latches the high word
//   9 STROBE_CAP_HI  R   high word latched by the last STROBE_CAP_LO read
//  10 ALARM_LO       RW  alarm compare value (write while CTRL.ALARM_ARM is 0; arming commits it)
//  11 ALARM_HI       RW
//  12 STATUS         R/W1C  bit0 PPS captured, bit1 STROBE captured, bit2 ALARM fired
//  13 VERSION        R   0x5754_0002 ("WT", version 2: capture HI words latched by the LO read)
//
// LOAD_LO/HI and ALARM_LO/HI are written by software only and take effect through CTRL (LOAD,
// ALARM_ARM), so they need no shadow: write both words, then CTRL.
//
// Hand-written library source (not generated). Simulated with Verilator; not synthesised or
// timed by the WaveForge project. Whether software on the A53 and R5 can read this counter with
// a bounded latency is a board question (see docs/review/07-winnf-facilities-gap-analysis.md).
`default_nettype none

// FPGA-XCVR hook (host simulation only): with HOST_COUPLED = 1 the running count advances by
// adv_ns whole nanoseconds per cycle instead of TIME_INCR. The Verilated PL process drives adv_ns
// with the host terminal time that elapsed since the previous cycle, so the PL time equals the
// host's terminal time (time coupling "equal to platform terminal time") although a simulated
// clock cycle takes far longer than a real one. Hardware builds keep HOST_COUPLED = 0, which
// ignores adv_ns.
module wf_time_counter #(
    parameter logic [31:0] RESET_INCR   = 32'h0400_0000,   // 4.0 ns per cycle (250 MHz)
    parameter int unsigned HOST_COUPLED = 0
) (
    input  wire logic        clk,
    input  wire logic        rst_n,
    // time to the fabric
    output      logic [63:0] time_ns,
    output      logic        time_running,
    // events
    input  wire logic        pps_in,
    input  wire logic        strobe_in,
    output      logic        alarm,
    // register port
    input  wire logic [3:0]  reg_addr,
    input  wire logic        reg_wr,
    input  wire logic [31:0] reg_wdata,
    input  wire logic        reg_rd,
    output      logic [31:0] reg_rdata,
    // host-simulation coupling (FPGA-XCVR): ns to add this cycle; ignored unless HOST_COUPLED
    input  wire logic [31:0] adv_ns
);

    localparam logic [31:0] VERSION = 32'h5754_0002;

    localparam logic [3:0] A_TIME_LO   = 4'd0;
    localparam logic [3:0] A_TIME_HI   = 4'd1;
    localparam logic [3:0] A_INCR      = 4'd2;
    localparam logic [3:0] A_CTRL      = 4'd3;
    localparam logic [3:0] A_LOAD_LO   = 4'd4;
    localparam logic [3:0] A_LOAD_HI   = 4'd5;
    localparam logic [3:0] A_PPS_LO    = 4'd6;
    localparam logic [3:0] A_PPS_HI    = 4'd7;
    localparam logic [3:0] A_STB_LO    = 4'd8;
    localparam logic [3:0] A_STB_HI    = 4'd9;
    localparam logic [3:0] A_ALARM_LO  = 4'd10;
    localparam logic [3:0] A_ALARM_HI  = 4'd11;
    localparam logic [3:0] A_STATUS    = 4'd12;
    localparam logic [3:0] A_VERSION   = 4'd13;

    logic [63:0] time_q;
    logic [23:0] frac_q;
    logic [31:0] incr_q;
    logic        enable_q, pps_en_q, alarm_arm_q;
    logic [63:0] load_q, alarm_q, pps_cap_q, stb_cap_q;
    logic [31:0] hi_latch_q, pps_hi_q, stb_hi_q;   // HI words latched by the LO reads
    logic [2:0]  status_q;
    logic [1:0]  pps_sync_q;
    logic        pps_prev_q, stb_prev_q;
    logic        alarm_pulse_q;

    logic wr_ctrl;
    logic load_now;
    logic pps_edge, stb_edge, alarm_hit;
    logic [87:0] next_acc;

    assign wr_ctrl   = reg_wr && reg_addr == A_CTRL;
    assign load_now  = wr_ctrl && reg_wdata[1] && !enable_q;
    assign pps_edge  = pps_en_q && pps_sync_q[1] && !pps_prev_q;
    assign stb_edge  = strobe_in && !stb_prev_q;
    assign alarm_hit = alarm_arm_q && enable_q && (time_q >= alarm_q);
    if (HOST_COUPLED != 0) begin : g_host_coupled
        assign next_acc = {time_q, frac_q} + {32'd0, adv_ns, 24'd0};
    end else begin : g_incr
        assign next_acc = {time_q, frac_q} + {56'd0, incr_q};
        logic unused_adv;
        assign unused_adv = &{1'b0, adv_ns};
    end

    assign time_ns      = time_q;
    assign time_running = enable_q;
    assign alarm        = alarm_pulse_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            time_q        <= '0;
            frac_q        <= '0;
            incr_q        <= RESET_INCR;
            enable_q      <= 1'b0;
            pps_en_q      <= 1'b0;
            alarm_arm_q   <= 1'b0;
            load_q        <= '0;
            alarm_q       <= '0;
            pps_cap_q     <= '0;
            stb_cap_q     <= '0;
            hi_latch_q    <= '0;
            pps_hi_q      <= '0;
            stb_hi_q      <= '0;
            status_q      <= '0;
            pps_sync_q    <= '0;
            pps_prev_q    <= 1'b0;
            stb_prev_q    <= 1'b0;
            alarm_pulse_q <= 1'b0;
        end else begin
            // count
            if (load_now) begin
                time_q <= load_q;
                frac_q <= '0;
            end else if (enable_q) begin
                {time_q, frac_q} <= next_acc;
            end

            // events: the captured value is the count in the cycle of the edge
            pps_sync_q <= {pps_sync_q[0], pps_in};
            pps_prev_q <= pps_sync_q[1];
            stb_prev_q <= strobe_in;
            if (pps_edge) begin
                pps_cap_q   <= time_q;
                status_q[0] <= 1'b1;
            end
            if (stb_edge) begin
                stb_cap_q   <= time_q;
                status_q[1] <= 1'b1;
            end
            alarm_pulse_q <= alarm_hit;
            if (alarm_hit) begin
                alarm_arm_q <= 1'b0;
                status_q[2] <= 1'b1;
            end

            // register writes (a write to CTRL in the alarm cycle wins for ALARM_ARM)
            if (reg_wr) begin
                case (reg_addr)
                    A_INCR:     incr_q <= reg_wdata;
                    A_CTRL: begin
                        enable_q    <= reg_wdata[0];
                        pps_en_q    <= reg_wdata[2];
                        alarm_arm_q <= reg_wdata[3];
                    end
                    A_LOAD_LO:  load_q[31:0]   <= reg_wdata;
                    A_LOAD_HI:  load_q[63:32]  <= reg_wdata;
                    A_ALARM_LO: alarm_q[31:0]  <= reg_wdata;
                    A_ALARM_HI: alarm_q[63:32] <= reg_wdata;
                    A_STATUS:   status_q <= status_q & ~reg_wdata[2:0]
                                          | {alarm_hit, stb_edge, pps_edge};   // a new event is not lost
                    default: ;
                endcase
            end

            // A LO read latches HI of the same value. A capture in the cycle of the LO read: the
            // read returns the old LO and latches the old HI (both before the edge), so the pair
            // is the previous capture, whole; the next LO read returns the new one.
            if (reg_rd) begin
                case (reg_addr)
                    A_TIME_LO: hi_latch_q <= time_q[63:32];
                    A_PPS_LO:  pps_hi_q   <= pps_cap_q[63:32];
                    A_STB_LO:  stb_hi_q   <= stb_cap_q[63:32];
                    default: ;
                endcase
            end
        end
    end

    always_comb begin
        unique case (reg_addr)
            A_TIME_LO:  reg_rdata = time_q[31:0];
            A_TIME_HI:  reg_rdata = hi_latch_q;
            A_INCR:     reg_rdata = incr_q;
            A_CTRL:     reg_rdata = {28'd0, alarm_arm_q, pps_en_q, 1'b0, enable_q};
            A_LOAD_LO:  reg_rdata = load_q[31:0];
            A_LOAD_HI:  reg_rdata = load_q[63:32];
            A_PPS_LO:   reg_rdata = pps_cap_q[31:0];
            A_PPS_HI:   reg_rdata = pps_hi_q;
            A_STB_LO:   reg_rdata = stb_cap_q[31:0];
            A_STB_HI:   reg_rdata = stb_hi_q;
            A_ALARM_LO: reg_rdata = alarm_q[31:0];
            A_ALARM_HI: reg_rdata = alarm_q[63:32];
            A_STATUS:   reg_rdata = {29'd0, status_q};
            A_VERSION:  reg_rdata = VERSION;
            default:    reg_rdata = 32'd0;
        endcase
    end

endmodule

`default_nettype wire
