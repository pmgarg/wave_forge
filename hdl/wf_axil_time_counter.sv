// WaveForge RTL library: wf_time_counter behind an AXI4-Lite slave (FPGA-XCVR, WINNF-TIME S13).
//
// The generated PL top instantiates this once when a core asks for the PL time (implementation
// key fpga_time). Software reaches the counter registers of hdl/wf_time_counter.sv at byte offset
// 4 x index (TIME_LO 0x00 ... VERSION 0x34); time_ns goes to the cores.
//
// AXI4-Lite: 32-bit data, ADDR_W-bit address, AW and W accepted independently, one write and one
// read in flight; word-aligned decode (the two low address bits and AxPROT are ignored). Indices
// 0..13 answer OKAY; any other address answers SLVERR (reads return 0, writes change nothing).
// Writes need all four byte strobes: a partial write of a counter register answers SLVERR and
// changes nothing (the counter's registers are whole words). A read of TIME_LO, PPS_CAP_LO or
// STROBE_CAP_LO latches the matching HI word (one read strobe per accepted AR), so a LO-then-HI
// pair is one value even when a capture lands between the two reads. The C accessors are in
// the generated include/wf_pl_time_regs.h (host/wf/generators/fpga/templates/wf_pl_time_regs.h.tmpl).
//
// Single clock, synchronous active-low reset. Hand-written library source (not generated).
// Simulated with Verilator; not synthesised or timed by the WaveForge project.
`default_nettype none

module wf_axil_time_counter #(
    parameter int unsigned ADDR_W       = 12,
    parameter logic [31:0] RESET_INCR   = 32'h0400_0000,
    parameter int unsigned HOST_COUPLED = 0
) (
    input  wire logic              clk,
    input  wire logic              rst_n,
    // AXI4-Lite slave
    input  wire logic [ADDR_W-1:0] s_axi_awaddr,
    input  wire logic [2:0]        s_axi_awprot,
    input  wire logic              s_axi_awvalid,
    output      logic              s_axi_awready,
    input  wire logic [31:0]       s_axi_wdata,
    input  wire logic [3:0]        s_axi_wstrb,
    input  wire logic              s_axi_wvalid,
    output      logic              s_axi_wready,
    output      logic [1:0]        s_axi_bresp,
    output      logic              s_axi_bvalid,
    input  wire logic              s_axi_bready,
    input  wire logic [ADDR_W-1:0] s_axi_araddr,
    input  wire logic [2:0]        s_axi_arprot,
    input  wire logic              s_axi_arvalid,
    output      logic              s_axi_arready,
    output      logic [31:0]       s_axi_rdata,
    output      logic [1:0]        s_axi_rresp,
    output      logic              s_axi_rvalid,
    input  wire logic              s_axi_rready,
    // time to the fabric
    output      logic [63:0]       time_ns,
    output      logic              time_running,
    input  wire logic              pps_in,
    input  wire logic              strobe_in,
    output      logic              alarm,
    input  wire logic [31:0]       adv_ns          // host-simulation coupling (HOST_COUPLED only)
);

    if (ADDR_W < 6 || ADDR_W > 32) begin : g_bad_addr
        $error("wf_axil_time_counter: ADDR_W must be between 6 and 32");
    end

    localparam logic [1:0] RESP_OKAY   = 2'b00;
    localparam logic [1:0] RESP_SLVERR = 2'b10;
    localparam int unsigned NREGS      = 14;

    // ------------------------------------------------------------------ write channel
    logic [ADDR_W-3:0] aw_idx_q;
    logic              aw_pending_q, w_pending_q;
    logic [31:0]       w_data_q;
    logic [3:0]        w_strb_q;
    logic              wr_do, wr_ok;

    assign s_axi_awready = !aw_pending_q;
    assign s_axi_wready  = !w_pending_q;
    assign wr_do         = aw_pending_q && w_pending_q && !s_axi_bvalid;
    assign wr_ok         = (aw_idx_q < (ADDR_W - 2)'(NREGS)) && (w_strb_q == 4'hF);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            aw_idx_q     <= '0;
            aw_pending_q <= 1'b0;
            w_data_q     <= '0;
            w_strb_q     <= '0;
            w_pending_q  <= 1'b0;
            s_axi_bvalid <= 1'b0;
            s_axi_bresp  <= RESP_OKAY;
        end else begin
            if (s_axi_awvalid && s_axi_awready) begin
                aw_idx_q     <= s_axi_awaddr[ADDR_W-1:2];
                aw_pending_q <= 1'b1;
            end
            if (s_axi_wvalid && s_axi_wready) begin
                w_data_q    <= s_axi_wdata;
                w_strb_q    <= s_axi_wstrb;
                w_pending_q <= 1'b1;
            end
            if (wr_do) begin
                aw_pending_q <= 1'b0;
                w_pending_q  <= 1'b0;
                s_axi_bvalid <= 1'b1;
                s_axi_bresp  <= wr_ok ? RESP_OKAY : RESP_SLVERR;
            end else if (s_axi_bvalid && s_axi_bready) begin
                s_axi_bvalid <= 1'b0;
            end
        end
    end

    // ------------------------------------------------------------------ read channel
    logic [ADDR_W-3:0] ar_idx;
    logic              ar_fire, rd_ok, rd_stall;
    logic [31:0]       reg_rdata;

    assign ar_idx        = s_axi_araddr[ADDR_W-1:2];
    assign s_axi_arready = !s_axi_rvalid && !rd_stall;     // the counter's register port is busy with a write
    assign ar_fire       = s_axi_arvalid && s_axi_arready;
    assign rd_ok         = ar_idx < (ADDR_W - 2)'(NREGS);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s_axi_rvalid <= 1'b0;
            s_axi_rdata  <= '0;
            s_axi_rresp  <= RESP_OKAY;
        end else if (ar_fire) begin
            s_axi_rvalid <= 1'b1;
            s_axi_rdata  <= rd_ok ? reg_rdata : 32'd0;
            s_axi_rresp  <= rd_ok ? RESP_OKAY : RESP_SLVERR;
        end else if (s_axi_rvalid && s_axi_rready) begin
            s_axi_rvalid <= 1'b0;
        end
    end

    // ------------------------------------------------------------------ the counter
    // One register port serves both channels: a write uses it in its wr_do cycle, a read in its
    // AR cycle; in a write cycle ARREADY is low, so the read waits one cycle.
    logic [3:0] reg_addr;

    assign rd_stall = wr_do && wr_ok;
    assign reg_addr = rd_stall ? aw_idx_q[3:0] : ar_idx[3:0];

    wf_time_counter #(
        .RESET_INCR   (RESET_INCR),
        .HOST_COUPLED (HOST_COUPLED)
    ) u_counter (
        .clk          (clk),
        .rst_n        (rst_n),
        .time_ns      (time_ns),
        .time_running (time_running),
        .pps_in       (pps_in),
        .strobe_in    (strobe_in),
        .alarm        (alarm),
        .reg_addr     (reg_addr),
        .reg_wr       (wr_do && wr_ok),
        .reg_wdata    (w_data_q),
        .reg_rd       (ar_fire && rd_ok),
        .reg_rdata    (reg_rdata),
        .adv_ns       (adv_ns)
    );

    logic unused_ok;
    assign unused_ok = &{1'b0, s_axi_awprot, s_axi_arprot, s_axi_awaddr[1:0], s_axi_araddr[1:0]};

endmodule

`default_nettype wire
