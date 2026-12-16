#!/usr/bin/env python3
"""Refresh the copies inside the v0.2 review package, run its self-check and build the zip.

Usage: python3 scripts/make_baseline_zip.py
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "baseline" / "WaveForge-v0.2"
ZIP = ROOT / "baseline" / "WaveForge_Engineering_Baseline_v0.2.zip"

COPIES = {
    "contracts/model.schema.json": "schemas/model.schema.json",
    "contracts/board-pack.schema.json": "schemas/board-pack.schema.json",
    "contracts/wf.h": "runtime/include/wf/wf.h",
    "contracts/host_sim.json": "packs/boards/host_sim.json",
    "contracts/zcu102.json": "packs/boards/zcu102.json",
    "contracts/tools.manifest.json": "host/wf/agent/tools.manifest.json",
    "examples/ref_waveform.model.json": "examples/ref_waveform/model.json",
    "STATUS.md": "docs/status.md",
}


def main() -> int:
    for dst, src in COPIES.items():
        if (ROOT / src).exists():
            shutil.copyfile(ROOT / src, PKG / dst)

    # Hash list in contracts/README.md.
    readme = PKG / "contracts" / "README.md"
    text = readme.read_text()
    names = sorted(p.name for p in (PKG / "contracts").iterdir() if p.name != "README.md")
    block = "\n".join(f"{hashlib.sha256((PKG / 'contracts' / n).read_bytes()).hexdigest()}  {n}" for n in names)
    text, count = re.subn(r"(## SHA-256 of the copies\n\n```\n).*?(\n```)", lambda m: m.group(1) + block + m.group(2),
                          text, flags=re.S)
    if count:
        readme.write_text(text)

    check = subprocess.run([sys.executable, "-I", "verification/check_package.py"], cwd=PKG,
                           capture_output=True, text=True)
    (PKG / "verification" / "package-check.txt").write_text(check.stdout + check.stderr)
    print(check.stdout[-1500:], check.stderr[-500:])

    files = sorted(p for p in PKG.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            info = zipfile.ZipInfo(str(Path("WaveForge-v0.2") / path.relative_to(PKG)), date_time=(2026, 12, 16, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    print(f"{ZIP.relative_to(ROOT)}: {len(files)} files, {ZIP.stat().st_size} bytes; package check exit {check.returncode}")
    return check.returncode


if __name__ == "__main__":
    sys.exit(main())
