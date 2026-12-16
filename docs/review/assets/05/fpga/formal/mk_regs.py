#!/usr/bin/env python3
"""Reviewer's formal harness for the generated AXI4-Lite register block. Input: the package-qualified scratch
copy (Yosys 0.33 cannot parse `module x import pkg::*;`), output: PhyLoopback_regs_fv.sv with properties."""
import sys
src, pkg = sys.argv[1], sys.argv[2]
P = r'''
`ifdef FORMAL
    reg f_init = 1'b1;  always @(posedge clk) f_init <= 1'b0;
    reg f_pv   = 1'b0;  always @(posedge clk) f_pv   <= 1'b1;
    always @(*) if (f_init) assume (!rst_n);
    reg f_rst_seen = 1'b0; always @(posedge clk) if (!rst_n) f_rst_seen <= 1'b1;
    reg f_prst = 1'b0, f_pseen = 1'b0; always @(posedge clk) begin f_prst <= rst_n; f_pseen <= f_rst_seen; end
    wire f_ok = f_pv && f_prst && rst_n && f_rst_seen && f_pseen;
    // environment: a legal AXI4-Lite master
    always @(posedge clk) if (f_pv && $past(rst_n) && rst_n) begin
        if ($past(s_axi_awvalid && !s_axi_awready)) begin assume (s_axi_awvalid); assume ($stable(s_axi_awaddr)); end
        if ($past(s_axi_wvalid && !s_axi_wready))   begin assume (s_axi_wvalid);  assume ($stable(s_axi_wdata)); assume ($stable(s_axi_wstrb)); end
        if ($past(s_axi_arvalid && !s_axi_arready)) begin assume (s_axi_arvalid); assume ($stable(s_axi_araddr)); end
    end
    // A1 responses are held until taken
    always @(posedge clk) if (f_ok) begin
        if ($past(s_axi_bvalid && !s_axi_bready)) begin assert (s_axi_bvalid); assert ($stable(s_axi_bresp)); end
        if ($past(s_axi_rvalid && !s_axi_rready)) begin assert (s_axi_rvalid); assert ($stable(s_axi_rdata)); assert ($stable(s_axi_rresp)); end
    end
    // A2 nothing valid out of reset
    always @(posedge clk) if (f_pv && !$past(rst_n)) begin assert (!s_axi_bvalid); assert (!s_axi_rvalid); end
    // A3 bookkeeping: one B per AW/W pair, one R per AR, never a response without a request
    reg [2:0] f_aw, f_w, f_b, f_ar, f_r;
    always @(posedge clk) if (!rst_n) begin f_aw <= 0; f_w <= 0; f_b <= 0; f_ar <= 0; f_r <= 0; end else begin
        if (s_axi_awvalid && s_axi_awready) f_aw <= f_aw + 1'b1;
        if (s_axi_wvalid && s_axi_wready)   f_w  <= f_w + 1'b1;
        if (wr_do)                          f_b  <= f_b + 1'b1;
        if (ar_fire)                        f_ar <= f_ar + 1'b1;
        if (s_axi_rvalid && s_axi_rready)   f_r  <= f_r + 1'b1;
    end
    always @(*) if (f_rst_seen && rst_n) begin
        assert (f_aw - f_b == {2'b0, aw_pending_q});
        assert (f_w  - f_b == {2'b0, w_pending_q});
        assert (f_ar - f_r == {2'b0, s_axi_rvalid});
        assert (s_axi_bresp == RESP_OKAY || s_axi_bresp == RESP_SLVERR);
        assert (s_axi_rresp == RESP_OKAY || s_axi_rresp == RESP_SLVERR);
    end
    // A4 write semantics (byte strobes, mapped/unmapped answer, read-only registers ignore writes)
    always @(posedge clk) if (f_ok && $past(wr_do)) begin
        assert (s_axi_bvalid);
        assert (s_axi_bresp == (($past(aw_idx_q) <= 5) ? RESP_OKAY : RESP_SLVERR));
        if ($past(aw_idx_q) == PhyLoopback_regs_pkg::REG_PROP_GAIN_IDX) begin
            assert (prop_gain_q[7:0]   == ($past(w_strb_q[0]) ? $past(w_data_q[7:0])   : $past(prop_gain_q[7:0])));
            assert (prop_gain_q[15:8]  == ($past(w_strb_q[1]) ? $past(w_data_q[15:8])  : $past(prop_gain_q[15:8])));
            assert (prop_gain_q[23:16] == ($past(w_strb_q[2]) ? $past(w_data_q[23:16]) : $past(prop_gain_q[23:16])));
            assert (prop_gain_q[31:24] == ($past(w_strb_q[3]) ? $past(w_data_q[31:24]) : $past(prop_gain_q[31:24])));
        end else assert ($stable(prop_gain_q));
        if ($past(aw_idx_q) == PhyLoopback_regs_pkg::REG_CONTROL_IDX && $past(w_strb_q[0])) assert (control_q == $past(w_data_q[1:0]));
        else assert ($stable(control_q));
    end
    always @(posedge clk) if (f_ok && !$past(wr_do)) begin assert ($stable(prop_gain_q)); assert ($stable(control_q)); end
    // A5 read semantics
    always @(posedge clk) if (f_ok && $past(ar_fire)) begin
        assert (s_axi_rvalid);
        assert (s_axi_rresp == (($past(ar_idx) <= 5) ? RESP_OKAY : RESP_SLVERR));
        case ($past(ar_idx))
            0: assert (s_axi_rdata == PhyLoopback_regs_pkg::ID_VALUE);
            1: assert (s_axi_rdata == PhyLoopback_regs_pkg::VERSION_VALUE);
            2: assert (s_axi_rdata == {30'd0, $past(control_q)});
            3: assert (s_axi_rdata == $past(status_i));
            4: assert (s_axi_rdata == $past(prop_gain_q));
            5: assert (s_axi_rdata == $past(prop_loop_count_i));
            default: assert (s_axi_rdata == 32'd0);
        endcase
    end
    // A6 bounded response time: a complete write is answered within 2 cycles when the B channel is free
    always @(posedge clk) if (f_ok && $past(aw_pending_q && w_pending_q && !s_axi_bvalid)) assert (s_axi_bvalid);
    always @(posedge clk) cover (rst_n && f_rst_seen && s_axi_bvalid && s_axi_bresp == RESP_SLVERR);
    always @(posedge clk) cover (rst_n && f_rst_seen && s_axi_bvalid && aw_pending_q && w_pending_q);
    always @(posedge clk) cover (rst_n && f_rst_seen && f_b == 3'd3 && f_r == 3'd3);
`endif
'''
s = open(src).read(); i = s.rindex("endmodule")
open("PhyLoopback_regs_fv.sv", "w").write(open(pkg).read() + "\n" + s[:i] + P + s[i:])
