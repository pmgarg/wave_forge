#!/usr/bin/env python3
"""Reviewer's formal harness: copies the two library modules into scratch and inserts a property block
before `endmodule` (the repository files are not touched). Properties are immediate assertions in
clocked blocks so that the open-source Yosys front end accepts them."""
import sys, re
H = sys.argv[1]
SLICE = r'''
`ifdef FORMAL
    // ---- reviewer's properties ----
    reg f_init = 1'b1;  always @(posedge clk) f_init <= 1'b0;
    reg f_pv   = 1'b0;  always @(posedge clk) f_pv   <= 1'b1;
    always @(*) if (f_init) assume (!rst_n);
    wire f_m_fire = m_tvalid && m_tready;
    // environment: an AXI4-Stream master holds TVALID and the beat until TREADY
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && $past(s_tvalid && !s_tready)) begin
        assume (s_tvalid); assume ($stable(s_beat)); end
    // P1 no valid out of reset
    always @(posedge clk) if (f_pv && !$past(rst_n)) begin assert (!m_tvalid); assert (s_tready); end
    // P2 TVALID held and beat stable until TREADY
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && $past(m_tvalid && !m_tready)) begin
        assert (m_tvalid); assert ($stable(out_q)); end
    // P3 at most two beats stored; the skid register is only used behind a full output register
    always @(*) if (!f_init && skid_valid_q) assert (out_valid_q);
    // P4 no loss, no duplication, order kept: a symbolic beat number is followed through the slice
    reg [3:0] f_in, f_out;
    (* anyconst *) reg [3:0] f_sel;
    reg [BEAT_W-1:0] f_trk; reg f_trk_v;
    always @(posedge clk) begin
        if (!rst_n) begin f_in <= 0; f_out <= 0; f_trk_v <= 1'b0; end
        else begin
            if (s_fire) begin f_in <= f_in + 1'b1; if (f_in == f_sel) begin f_trk <= s_beat; f_trk_v <= 1'b1; end end
            if (f_m_fire) f_out <= f_out + 1'b1;
        end
    end
    wire [3:0] f_occ = f_in - f_out;
    reg f_rst_seen = 1'b0; always @(posedge clk) if (!rst_n) f_rst_seen <= 1'b1;
    always @(*) if (f_rst_seen && rst_n) begin
        assert (f_occ == {3'b0, out_valid_q} + {3'b0, skid_valid_q});
        if (f_m_fire && f_out == f_sel) begin assert (f_trk_v); assert (out_q == f_trk); end
        // inductive strengthening
        if (out_valid_q && f_out == f_sel) begin assert (f_trk_v); assert (out_q == f_trk); end
        if (skid_valid_q && (f_out + 4'd1) == f_sel) begin assert (f_trk_v); assert (skid_q == f_trk); end
    end
    // P5 liveness-like bounded check: an accepted beat appears at the output on the next cycle when the slice was empty
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && $past(s_fire && !out_valid_q)) assert (m_tvalid);
    // P6 full throughput: with the sink always ready the slice never deasserts s_tready
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && $past(m_tready)) assert (s_tready);
    // reachability
    always @(posedge clk) cover (rst_n && skid_valid_q && out_valid_q);
    always @(posedge clk) cover (rst_n && f_m_fire && f_out == 4'd5);
`endif
'''
FIFO = r'''
`ifdef FORMAL
    // ---- reviewer's properties ----
    reg f_init = 1'b1;  always @(posedge clk) f_init <= 1'b0;
    reg f_pv   = 1'b0;  always @(posedge clk) f_pv   <= 1'b1;
    always @(*) if (f_init) assume (!rst_n);
    reg f_rst_seen = 1'b0; always @(posedge clk) if (!rst_n) f_rst_seen <= 1'b1;
    (* anyconst *) reg [ADDR_W:0] f_sel;
    reg [WIDTH-1:0] f_trk; reg f_trk_v;
    always @(posedge clk) begin
        if (!rst_n) f_trk_v <= 1'b0;
        else if (push && wr_ptr_q == f_sel) begin f_trk <= s_data; f_trk_v <= 1'b1; end
        else if (pop && rd_ptr_q == f_sel) f_trk_v <= 1'b0;
    end
    wire [ADDR_W:0] f_dist = f_sel - rd_ptr_q;
    always @(*) if (f_rst_seen && rst_n) begin
        assert (level <= DEPTH);                       // F1 never over- or underflows
        assert (s_ready == (level != DEPTH));          // F2 full flag exact
        assert (m_valid == (level != 0));              // F3 empty flag exact
        if (pop && rd_ptr_q == f_sel) begin assert (f_trk_v); assert (m_data == f_trk); end   // F4 data integrity and order
        if (f_dist < level) begin assert (f_trk_v); assert (mem[f_sel[ADDR_W-1:0]] == f_trk); end
        else assert (!f_trk_v);
    end
    // F5 output held until taken
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && $past(m_valid && !m_ready)) begin
        assert (m_valid); assert ($stable(m_data)); end
    // F6 level arithmetic
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n && f_rst_seen && $past(f_rst_seen))
        assert (level == $past(level) + {{ADDR_W{1'b0}}, $past(push)} - {{ADDR_W{1'b0}}, $past(pop)});
    always @(posedge clk) if (f_pv && !$past(rst_n)) assert (level == 0);
    always @(posedge clk) cover (rst_n && f_rst_seen && level == DEPTH);
    // R1 (expected to FAIL - documents the finding): a beat acknowledged while rst_n is low is stored
    //    (s_ready stays high in reset once the pointers are zero, the write is discarded).
`ifdef SHOW_RESET_SWALLOW
    always @(posedge clk) if (f_pv && f_rst_seen && !rst_n) assert (!(s_valid && s_ready));
`endif
`endif
'''
for name, blk in (("wf_axis_register_slice", SLICE), ("wf_sync_fifo", FIFO)):
    s = open(f"{H}/{name}.sv").read()
    s = re.sub(r"\$error\(", "$error(", s)
    i = s.rindex("endmodule")
    open(f"{name}_fv.sv", "w").write(s[:i] + blk + s[i:])
