"""Shared helpers for the FPGA backend tests (fixtures are in conftest.py).

Everything is generated into pytest temporary directories; the user-owned code is a
temporary copy, so the tests never touch examples/ or any other part of the checkout.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from wf import compiler
from wf.diagnostics import Diagnostics

REPO = Path(__file__).resolve().parents[2]
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
REF_CORE = REPO / "examples" / "ref_waveform" / "user" / "PhyLoopback" / "PhyLoopback_core.sv"
HDL = REPO / "hdl"
TWOPROC = Path(__file__).resolve().parent / "twoproc"

HAVE_VERILATOR = shutil.which("verilator") is not None
HAVE_CMAKE = shutil.which("cmake") is not None
needs_verilator = pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator is not installed")
needs_cmake = pytest.mark.skipif(not (HAVE_VERILATOR and HAVE_CMAKE), reason="verilator and cmake are both needed")


def run(cmd, timeout=600, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout, **kwargs)


def ref_ir(deployment: str) -> dict:
    ir, diags = compiler.compile_file(REF_MODEL, deployment)
    assert ir is not None, [d.format() for d in diags.items]
    return ir


def ir_from(model: dict, deployment: str, tmp: Path, pack: dict | None = None) -> dict:
    """Resolve an in-memory model (and optionally an in-memory board pack) into an IR."""
    tmp.mkdir(parents=True, exist_ok=True)
    pack_dirs = None
    if pack is not None:
        pack_dir = tmp / "packs"
        pack_dir.mkdir(exist_ok=True)
        (pack_dir / f"{pack['id']}.json").write_text(json.dumps(pack))
        pack_dirs = [pack_dir]
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    ir, diags = compiler.compile_file(path, deployment, pack_dirs)
    assert ir is not None, [d.format() for d in diags.items]
    return ir


def generate(ir: dict, out: Path, user_dir: Path) -> dict:
    return compiler.generate(ir, out, ["fpga"], user_dir=user_dir)


def with_reference_core(user_dir: Path) -> Path:
    """A user directory holding a copy of the hand-written reference PhyLoopback core."""
    target = user_dir / "PhyLoopback"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REF_CORE, target / "PhyLoopback_core.sv")
    return user_dir


def host_pack(data_bits: int = 32, addr_bits: int = 12, pack_id: str = "host_sim") -> dict:
    """The host_sim board pack with other FPGA bus widths (same id, so the model still resolves)."""
    pack = json.loads((REPO / "packs" / "boards" / "host_sim.json").read_text())
    pack["id"] = pack_id
    pack["fpga"]["axi_stream_data_bits"] = data_bits
    pack["fpga"]["axi_lite_addr_bits"] = addr_bits
    return pack


def ref_model() -> dict:
    return copy.deepcopy(json.loads(REF_MODEL.read_text()))


def lint(files: list[Path], top: str, include_dirs: list[Path] = ()) -> subprocess.CompletedProcess:
    cmd = ["verilator", "--lint-only", "-Wall", "--top-module", top]
    for d in include_dirs:
        cmd += ["-y", d]
    return run(cmd + list(files))


def result_line(stdout: str, prefix: str) -> dict:
    lines = [ln for ln in stdout.splitlines() if ln.startswith(prefix + " ")]
    assert len(lines) == 1, f"expected exactly one {prefix} line, got {len(lines)}:\n{stdout}"
    return json.loads(lines[0][len(prefix) + 1:])


def env_with(**extra) -> dict:
    env = dict(os.environ)
    env.update({k: str(v) for k, v in extra.items()})
    return env


__all__ = ["HAVE_VERILATOR", "HAVE_CMAKE", "REPO", "REF_MODEL", "REF_CORE", "HDL", "TWOPROC", "Diagnostics", "needs_verilator", "needs_cmake", "run",
           "ref_ir", "ir_from", "generate", "with_reference_core", "host_pack", "ref_model", "lint", "result_line",
           "env_with"]
