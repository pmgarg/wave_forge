#!/usr/bin/env bash
# Reconstruct plain-text SCA 4.1 DTD (Appendix D-1) and Core Framework IDL (Appendix C) files
# from the PDF renderings shipped in the official SCA 4.1 final release (the "Xml" and "Idl"
# folders of the download kit).
#
# The official release is NOT vendored: its PDFs and everything reconstructed from them stay in
# the git-ignored directory third_party/sca41-official/. This script only converts what the
# owner supplies locally:
#
#   third_party/import_sca41_official.sh SRC_DIR [DEST_DIR]
#
# SRC_DIR must hold Xml/*.dtd.pdf and Idl/*.idl.pdf (and optionally Idl/*.h.pdf).
# DEST_DIR defaults to third_party/sca41-official; output goes to DEST_DIR/dtd and DEST_DIR/idl.
#
# Conversion: pdftotext -layout, then per page drop the running header ("<file> UNCLASSIFIED
# n / m"), the running footer ("Distribution Statement A - ..."), the blank padding around them
# and the form feeds, and remove the common left margin that -layout adds.
# Checks: every DTD must parse (python3 lxml.etree.DTD if available, else xmllint --dtdvalid on a
# trivial instance); every IDL file must have balanced braces. Note: the release's
# CFSequenceTemplates.idl.pdf holds C++ text (a template class), not IDL; it is written as delivered. A declaration-by-declaration
# comparison with the third-party copy in third_party/sca41/idl/CF is printed when it exists.
# Requires: pdftotext (poppler-utils), python3.
set -euo pipefail

if [[ $# -lt 1 || "${1}" == "-h" || "${1}" == "--help" ]]; then
    sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 2
fi
src="$(cd "$1" && pwd)"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${2:-${here}/sca41-official}"
command -v pdftotext >/dev/null 2>&1 || { echo "error: pdftotext is required (poppler-utils)" >&2; exit 2; }
command -v python3 >/dev/null 2>&1 || { echo "error: python3 is required" >&2; exit 2; }
[[ -d "${src}/Xml" && -d "${src}/Idl" ]] || { echo "error: ${src} must contain Xml/ and Idl/" >&2; exit 2; }

mkdir -p "${dest}/dtd" "${dest}/idl"
rm -f "${dest}/dtd/"*.dtd "${dest}/idl/"*.idl "${dest}/idl/"*.h

python3 -I - "${src}" "${dest}" "${here}/sca41/idl/CF" <<'PY'
import os, re, subprocess, sys, shutil, tempfile

src, dest, tp_idl = sys.argv[1], sys.argv[2], sys.argv[3]
HEADER = re.compile(r"^\s*\S+\.(dtd|idl|h)\s+UNCLASSIFIED\s+\d+\s*/\s*\d+\s*$")
FOOTER = re.compile(r"^\s*Distribution Statement A - Approved for public release; distribution is unlimited")


def convert(pdf):
    text = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", pdf, "-"],
                          check=True, capture_output=True, text=True).stdout
    out = []
    for page in text.split("\f"):
        lines = [ln.rstrip() for ln in page.split("\n")]
        lines = [ln for ln in lines if not HEADER.match(ln) and not FOOTER.match(ln)]
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        out.extend(lines)
    indents = [len(ln) - len(ln.lstrip(" ")) for ln in out if ln.strip()]
    margin = min(indents) if indents else 0
    out = [ln[margin:] if ln[:margin].strip() == "" else ln.lstrip() for ln in out]
    return "\n".join(out).rstrip() + "\n"


def check_dtd(path):
    try:
        from lxml import etree
        with open(path, "rb") as fh:
            etree.DTD(fh)
        return "lxml"
    except ImportError:
        pass
    root = re.search(r"<!ELEMENT\s+(\S+)", open(path).read()).group(1)
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as fh:
        fh.write("<?xml version='1.0'?><%s/>\n" % root)
        inst = fh.name
    try:
        r = subprocess.run(["xmllint", "--noout", "--dtdvalid", path, inst], capture_output=True, text=True)
        # A trivial instance may be invalid; only DTD parse errors count.
        if "Could not parse DTD" in r.stderr or "parser error" in r.stderr:
            raise SystemExit("DTD parse failure %s:\n%s" % (path, r.stderr))
    finally:
        os.unlink(inst)
    return "xmllint"


counts = {"dtd": 0, "idl": 0, "h": 0}
for name in sorted(os.listdir(os.path.join(src, "Xml"))):
    if not name.endswith(".dtd.pdf"):
        continue
    out = os.path.join(dest, "dtd", name[:-4])
    with open(out, "w") as fh:
        fh.write(convert(os.path.join(src, "Xml", name)))
    how = check_dtd(out)
    counts["dtd"] += 1
    print("dtd  %-40s parses (%s)" % (name[:-4], how))

for name in sorted(os.listdir(os.path.join(src, "Idl"))):
    if not (name.endswith(".idl.pdf") or name.endswith(".h.pdf")):
        continue
    out = os.path.join(dest, "idl", name[:-4])
    body = convert(os.path.join(src, "Idl", name))
    code = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    if code.count("{") != code.count("}"):
        raise SystemExit("unbalanced braces in reconstructed %s" % out)
    with open(out, "w") as fh:
        fh.write(body)
    counts["h" if name.endswith(".h.pdf") else "idl"] += 1

print("reconstructed %d DTD, %d IDL, %d header file(s) into %s" % (counts["dtd"], counts["idl"], counts["h"], dest))

# Declaration-by-declaration comparison with the third-party copy, when present.
if os.path.isdir(tp_idl):
    def decls(directory):
        found = {}
        for fn in sorted(os.listdir(directory)):
            if not fn.endswith(".idl"):
                continue
            code = open(os.path.join(directory, fn), encoding="utf-8", errors="replace").read()
            code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
            code = re.sub(r"//[^\n]*", "", code)
            code = re.sub(r"#[^\n]*", "", code)
            for m in re.finditer(r"\b(interface|struct|enum|exception|typedef|const|union)\b([^;{]*)", code):
                kind, rest = m.group(1), " ".join(m.group(2).split())
                ident = re.findall(r"[A-Za-z_]\w*", rest.split(":")[0].split("=")[0])
                if ident:
                    found.setdefault((kind, ident[-1]), set()).add(fn)
        return found
    off, tp = decls(os.path.join(dest, "idl")), decls(tp_idl)
    both = sorted(set(off) & set(tp))
    print("IDL declarations: official %d, third-party %d, in both %d" % (len(off), len(tp), len(both)))
    for k in sorted(set(off) - set(tp)):
        print("  only official   : %s %s (%s)" % (k[0], k[1], ",".join(sorted(off[k]))))
    by_file = {}
    for k in sorted(set(tp) - set(off)):
        for fn in tp[k]:
            by_file.setdefault(fn, []).append(k[1])
    for fn in sorted(by_file):
        print("  only third-party: %d declaration(s) in %s" % (len(by_file[fn]), fn))
    print("  files only in the official release: %s" % ", ".join(
        sorted(set(f for f in os.listdir(os.path.join(dest, "idl")) if f.endswith(".idl")) - set(os.listdir(tp_idl)))))
    print("  files only in the third-party copy: %s" % ", ".join(
        sorted(set(os.listdir(tp_idl)) - set(os.listdir(os.path.join(dest, "idl"))))))
PY

stamp="${dest}/.wf-imported"
{ echo "source: ${src}"; echo "tool: $(pdftotext -v 2>&1 | head -1)"; } > "${stamp}"
