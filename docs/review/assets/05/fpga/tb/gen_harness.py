#!/usr/bin/env python3
"""Reviewer's harness generator: wraps a generated <Comp>_wrapper in a fixed-port harness
(128-bit stream fields, two stream pairs) and writes the expected register map derived
from the MODEL (not from the generator's JSON) by the documented layout rule."""
import json, sys, hashlib, struct, re, os
model_path, deployment, comp_id, data_w, outdir = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), sys.argv[5]
core_mode = sys.argv[6] if len(sys.argv) > 6 else "none"     # "mirror": write reviewer's mirror/loopback core
skeleton = sys.argv[7] if len(sys.argv) > 7 else None
os.makedirs(outdir, exist_ok=True)
m = json.load(open(model_path))
comp = next(c for c in m["components"] if c["id"] == comp_id)
prov = [p["id"] for p in comp["ports"] if p["direction"] == "provides"]
uses = [p["id"] for p in comp["ports"] if p["direction"] == "uses"]
assert len(prov) == len(uses) <= 2
kw = data_w // 8
L = []
L.append("`default_nettype none")
L.append("module harness (input wire logic clk, input wire logic rst_n,")
L.append("  input wire logic [11:0] awaddr, input wire logic [2:0] awprot, input wire logic awvalid, output logic awready,")
L.append("  input wire logic [31:0] wdata, input wire logic [3:0] wstrb, input wire logic wvalid, output logic wready,")
L.append("  output logic [1:0] bresp, output logic bvalid, input wire logic bready,")
L.append("  input wire logic [11:0] araddr, input wire logic [2:0] arprot, input wire logic arvalid, output logic arready,")
L.append("  output logic [31:0] rdata, output logic [1:0] rresp, output logic rvalid, input wire logic rready,")
for k in range(2):
    L.append(f"  input wire logic [127:0] s{k}_tdata, input wire logic [15:0] s{k}_tkeep, input wire logic s{k}_tlast, input wire logic s{k}_tvalid, output logic s{k}_tready,")
    L.append(f"  output logic [127:0] m{k}_tdata, output logic [15:0] m{k}_tkeep, output logic m{k}_tlast, output logic m{k}_tvalid, input wire logic m{k}_tready" + ("," if k == 0 else ""))
L.append(");")
for k in range(2):
    if k < len(prov):
        L.append(f"  logic [{data_w-1}:0] m{k}_d; logic [{kw-1}:0] m{k}_k;")
        L.append(f"  assign m{k}_tdata = 128'(m{k}_d); assign m{k}_tkeep = 16'(m{k}_k);")
    else:
        L.append(f"  assign s{k}_tready = 1'b0; assign m{k}_tdata = '0; assign m{k}_tkeep = '0; assign m{k}_tlast = 1'b0; assign m{k}_tvalid = 1'b0;")
L.append(f"  {comp_id}_wrapper dut (.clk(clk), .rst_n(rst_n),")
L.append("    .s_axi_awaddr(awaddr), .s_axi_awprot(awprot), .s_axi_awvalid(awvalid), .s_axi_awready(awready),")
L.append("    .s_axi_wdata(wdata), .s_axi_wstrb(wstrb), .s_axi_wvalid(wvalid), .s_axi_wready(wready),")
L.append("    .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),")
L.append("    .s_axi_araddr(araddr), .s_axi_arprot(arprot), .s_axi_arvalid(arvalid), .s_axi_arready(arready),")
L.append("    .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready)")
for k, (p, u) in enumerate(zip(prov, uses)):
    L.append(f"    ,.s_{p}_tdata(s{k}_tdata[{data_w-1}:0]), .s_{p}_tkeep(s{k}_tkeep[{kw-1}:0]), .s_{p}_tlast(s{k}_tlast), .s_{p}_tvalid(s{k}_tvalid), .s_{p}_tready(s{k}_tready)")
    L.append(f"    ,.m_{u}_tdata(m{k}_d), .m_{u}_tkeep(m{k}_k), .m_{u}_tlast(m{k}_tlast), .m_{u}_tvalid(m{k}_tvalid), .m_{u}_tready(m{k}_tready)")
L.append("  );")
L.append("endmodule")
L.append("`default_nettype wire")
open(f"{outdir}/harness.sv", "w").write("\n".join(L) + "\n")

# ---- expected register map from the model and the documented rule
BITS = {"u8": 8, "u16": 16, "u32": 32, "u64": 64, "i8": 8, "i16": 16, "i32": 32, "i64": 64, "bool": 1, "f32": 32, "f64": 64}
def raw(t, v):
    if t == "bool": return 1 if v else 0
    if t == "f32": return struct.unpack("<I", struct.pack("<f", float(v)))[0]
    if t == "f64": return struct.unpack("<Q", struct.pack("<d", float(v)))[0]
    return int(v) & ((1 << BITS[t]) - 1)
idv = int(hashlib.sha256(("waveforge.fpga.component:" + comp_id).encode()).hexdigest()[:8], 16)
rows = []   # offset, kind, bits, reset, link
# kinds: 0 CONST, 1 CONTROL, 2 STATUS, 3 RW, 4 RO_CORE(unchecked/special), 5 RO_MIRROR (link = offset of rw word), 6 RO_MIRROR_HI (link = offset of rw HI word; shadow captured on read of offset-4)
rows.append((0x0, 0, 32, idv, 0)); rows.append((0x4, 0, 32, 0x01000200, 0)); rows.append((0x8, 1, 2, 0, 0)); rows.append((0xC, 2, 32, 0, 0))
off = 0x10
rw_off = {}
props = []
for p in comp["properties"]:
    b = BITS[p["type"]]; words = 2 if b == 64 else 1
    props.append((p["id"], p["type"], p["access"], off, words))
    if p["access"] == "readwrite":
        rw_off[p["id"]] = off
        r = raw(p["type"], p["default"])
        for w in range(words):
            rows.append((off + 4 * w, 3, min(b, 32), (r >> (32 * w)) & 0xFFFFFFFF, 0))
    else:
        twin = "w_" + p["id"][2:] if p["id"].startswith("r_") else None
        for w in range(words):
            if core_mode == "mirror" and twin in rw_off:
                rows.append((off + 4 * w, 5 if w == 0 else 6, min(b, 32), 0, rw_off[twin] + 4 * w))
            else:
                rows.append((off + 4 * w, 4, min(b, 32), 0, 1 if (words == 2 and w == 1) else 0))
    off += 4 * words
with open(f"{outdir}/expect_map.h", "w") as f:
    f.write("// reviewer-derived register map (from the model + documented layout rule)\n")
    f.write("struct RegRow { unsigned off; int kind; int bits; unsigned reset; unsigned link; };\n")
    f.write("static const RegRow EXPECT_MAP[] = {\n")
    for r in rows: f.write("  {0x%03X, %d, %d, 0x%08Xu, 0x%03X},\n" % r)
    f.write("};\n")
    f.write(f"#define N_STREAMS {len(prov)}\n#define DATA_W {data_w}\n#define SPAN 0x{off:X}\n")
    f.write(f'#define COMP_ID "{comp_id}"\n')
json.dump({"component": comp_id, "rows": [dict(offset=r[0], kind=r[1], bits=r[2], reset=r[3]) for r in rows],
           "props": [dict(id=a, type=b, access=c, offset=d, words=e) for a, b, c, d, e in props]}, open(f"{outdir}/expect_map.json", "w"), indent=1)

if core_mode == "mirror":
    t = open(skeleton).read()
    head = t[t.index("module " + comp_id + "_core"):]
    head = head[:head.index(");") + 2]
    B = ["// REVIEWER'S TEST CORE (not WaveForge output): loops provides port i to uses port i through",
         "// wf_sync_fifo and mirrors every read-write property w_<t> into the read-only property r_<t>.",
         "`default_nettype none", head, "  localparam int unsigned BEAT_W = DATA_W + KEEP_W + 1;"]
    depths = [2, 8]
    for k, (p, u) in enumerate(zip(prov, uses)):
        B.append(f"  wf_sync_fifo #(.WIDTH(BEAT_W), .DEPTH({depths[k]})) u_f{k} (.clk(clk), .rst_n(rst_n),")
        B.append(f"    .s_data({{s_{p}_tlast, s_{p}_tkeep, s_{p}_tdata}}), .s_valid(s_{p}_tvalid), .s_ready(s_{p}_tready),")
        B.append(f"    .m_data({{m_{u}_tlast, m_{u}_tkeep, m_{u}_tdata}}), .m_valid(m_{u}_tvalid), .m_ready(m_{u}_tready), .level());")
    for p in comp["properties"]:
        if p["access"] == "readonly":
            B.append(f"  assign prop_{p['id']} = prop_w_{p['id'][2:]};")
    B.append("  assign status = {16'hC0DE, 15'd0, enable};")
    B.append("endmodule")
    B.append("`default_nettype wire")
    open(f"{outdir}/{comp_id}_core.sv", "w").write("\n".join(B) + "\n")
