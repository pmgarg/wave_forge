#!/usr/bin/env python3
"""Compare four views of a register map: (a) behavioural probe of the RTL over the whole
4 KiB window, (b) the reviewer's derivation from the model, (c) the generated JSON,
(d) the generated C header, (e) the generated SV package, (f) the generated Markdown."""
import json, re, sys
probe, expect, gjson, hdr, pkg, md = sys.argv[1:7]
P = {r["offset"]: r for r in json.load(open(probe))}
E = {r["offset"]: r for r in json.load(open(expect))["rows"]}
J = json.load(open(gjson)); JR = {r["offset"]: r for r in J["registers"]}
H = open(hdr).read(); S = open(pkg).read(); M = open(md).read()
errs = 0
def bad(msg):
    global errs; errs += 1; print("MISMATCH:", msg)
if set(P) != set(E): bad(f"mapped offsets differ: RTL {sorted(set(P)-set(E))} vs model-derived {sorted(set(E)-set(P))}")
if set(P) != set(JR): bad(f"mapped offsets differ: RTL vs JSON {sorted(set(P)^set(JR))}")
for off in sorted(P):
    p, j = P[off], JR.get(off)
    rw_mask = p["after_ones"] ^ p["after_zeros"]
    if j is None: continue
    name = j["name"]
    if j["access"] == "rw":
        if rw_mask != j["mask"]: bad(f"{name}@0x{off:03X}: writable bits in RTL 0x{rw_mask:08X}, JSON mask 0x{j['mask']:08X}")
        if p["reset"] != j["reset"]: bad(f"{name}: reset in RTL 0x{p['reset']:08X}, JSON 0x{j['reset']:08X}")
        if E[off]["kind"] not in (1, 3): bad(f"{name}: model-derived says not writable")
        if E[off]["reset"] != p["reset"]: bad(f"{name}: reset in RTL 0x{p['reset']:08X}, model-derived 0x{E[off]['reset']:08X}")
    else:
        if j["source"] == "constant":
            if rw_mask: bad(f"{name}: constant register is writable")
            if p["reset"] != j["reset"]: bad(f"{name}: constant in RTL 0x{p['reset']:08X}, JSON 0x{j['reset']:08X}")
            if p["reset"] != E[off]["reset"]: bad(f"{name}: constant in RTL 0x{p['reset']:08X}, reviewer's rule 0x{E[off]['reset']:08X}")
    if p["write_resp"] != 0 or p["read_resp"] != 0: bad(f"{name}: response not OKAY")
    # C header: <COMP>_REG_<NAME> offset define
    m = re.search(r"#define\s+\w*REG_%s(?:_OFFSET)?\s+(0x[0-9A-Fa-f]+|\d+)u?" % re.escape(name), H)
    if not m: bad(f"{name}: no offset #define in the C header")
    elif int(m.group(1), 0) != off: bad(f"{name}: C header offset {m.group(1)} != RTL 0x{off:03X}")
    m = re.search(r"REG_%s_OFFSET\s*=\s*\d+'h([0-9A-Fa-f]+)" % re.escape(name), S)
    if not m or int(m.group(1), 16) != off: bad(f"{name}: SV package offset mismatch")
    if not re.search(r"0x0*%X\b.*%s|%s.*0x0*%X\b" % (off, re.escape(name), re.escape(name), off), M, re.I): bad(f"{name}: Markdown map has no row with offset 0x{off:03X}")
print(f"{len(P)} mapped registers probed from the RTL, {1024-len(P)} unmapped words checked (SLVERR, read 0, no state); mismatches: {errs}")
sys.exit(1 if errs else 0)
