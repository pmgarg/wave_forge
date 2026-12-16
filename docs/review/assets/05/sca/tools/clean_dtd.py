#!/usr/bin/env python3
"""Reviewer: the DTD files of the third-party copy carry page header/footer lines of the PDF they were taken from
('<name>.4.1.dtd UNCLASSIFIED n / m' and a bare 'Distribution Statement A ...' line). They are not DTD syntax; this
writes copies without those lines (nothing else is changed) so that xmllint can load the DTDs."""
import re, sys, pathlib
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
for f in sorted(src.glob("*.dtd")):
    out, dropped = [], 0
    for line in f.read_text(encoding="latin-1").splitlines():
        s = line.strip()
        if re.fullmatch(r"\S+\.4\.1\.dtd UNCLASSIFIED \d+ / \d+", s) or re.fullmatch(r"Distribution Statement A - Approved for public release; distribution is unlimited \(27 August 2015\)", s):
            dropped += 1; continue
        out.append(line)
    (dst / f.name).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f.name, "dropped", dropped, "line(s)")
