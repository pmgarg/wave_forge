#!/usr/bin/env python3
"""Reviewer: compare canonical IDL signature dumps (sigdump back end). argv: reference.sig generated.sig out.txt"""
import re, sys
ref = [l.rstrip("\n") for l in open(sys.argv[1])]
gen = [l.rstrip("\n") for l in open(sys.argv[2])]
def key(l):
    p = l.split(" ", 2)
    return (p[0], p[1].rstrip(":"))
rk = {key(l): l for l in ref}
gk = {key(l): l for l in gen if key(l)[1].split("::")[0] in ("CF", "StandardEvent", "PortTypes", "CosNaming", "CosEventChannelAdmin", "CosLwLog")}
same = sorted(k for k in gk if k in rk and gk[k] == rk[k]); diff = sorted(k for k in gk if k in rk and gk[k] != rk[k])
only_g = sorted(k for k in gk if k not in rk); only_r = sorted(k for k in rk if k not in gk)
print(f"CF IDL declarations generated: {len(gk)}; identical to the Appendix C copy: {len(same)}; differing: {len(diff)}; not in the copy: {len(only_g)}; in the copy but not generated: {len(only_r)}")
for k in diff: print("  DIFF gen:", gk[k]); print("       ref:", rk[k])
for k in only_g: print("  NOT IN REFERENCE:", gk[k])
with open(sys.argv[3], "w") as f:
    for k in same: f.write("identical: " + gk[k] + "\n")
    for k in diff: f.write("DIFF generated: " + gk[k] + "\nDIFF reference: " + rk[k] + "\n")
    for k in only_g: f.write("only generated: " + gk[k] + "\n")
    for k in only_r: f.write("only reference: " + rk[k] + "\n")
