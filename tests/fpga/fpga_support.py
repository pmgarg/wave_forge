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
    ir, diags = compile_model(model, deployment, tmp, pack)
    assert ir is not None, [d.format() for d in diags.items]
    return ir


def compile_model(model: dict, deployment: str, tmp: Path, pack: dict | None = None):
    """Compile an in-memory model; returns (ir or None, Diagnostics) without asserting success."""
    tmp.mkdir(parents=True, exist_ok=True)
    pack_dirs = None
    if pack is not None:
        pack_dir = tmp / "packs"
        pack_dir.mkdir(exist_ok=True)
        (pack_dir / f"{pack['id']}.json").write_text(json.dumps(pack))
        pack_dirs = [pack_dir]
    path = tmp / "model.json"
    path.write_text(json.dumps(model))
    return compiler.compile_file(path, deployment, pack_dirs)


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
           "ref_ir", "ir_from", "compile_model", "generate", "with_reference_core", "host_pack", "ref_model", "lint", "result_line",
           "env_with"]


def synthetic_model() -> dict:
    """A model that stresses the backend: every property type, two FPGA components, three FPGA
    instances, an FPGA-to-FPGA chain, optional ports left open and messages of other sizes."""
    std = json.loads(REF_MODEL.read_text())["standard"]
    return {
        "schema_version": "0.2.0",
        "id": "Synth",
        "description": "Synthetic model for the FPGA backend tests.",
        "standard": std,
        "messages": [
            {"id": "Sample", "version": "1.0.0",
             "fields": [{"id": "t", "type": "u64"}, {"id": "iq", "type": "array", "elem": "i16", "count": 8}]},
            {"id": "Blob", "version": "1.0.0", "fields": [{"id": "data", "type": "bytes", "max_bytes": 1000}]},
        ],
        "interfaces": [
            {"id": "SamplePush", "version": "1.0.0", "style": "push", "message": "Sample"},
            {"id": "BlobPush", "version": "1.0.0", "style": "push", "message": "Blob"},
        ],
        "components": [
            {"id": "Host", "kind": "application",
             "ports": [{"id": "tx", "direction": "uses", "interface": "BlobPush"},
                       {"id": "rx", "direction": "provides", "interface": "SamplePush"}],
             "properties": [],
             "implementations": [
                 {"id": "linux_c", "target_kind": "linux", "language": "c", "memory_profile": "NO_HEAP",
                  "contexts": [{"id": "main", "priority": 10, "stack_bytes": 65536}],
                  "timers": [], "handlers": [{"port": "rx", "context": "main"}]}]},
            {"id": "Framer", "kind": "device", "description": "Every property type and two optional ports.",
             "ports": [{"id": "in", "direction": "provides", "interface": "BlobPush"},
                       {"id": "out", "direction": "uses", "interface": "SamplePush"},
                       {"id": "aux_in", "direction": "provides", "interface": "SamplePush", "optional": True},
                       {"id": "aux_out", "direction": "uses", "interface": "BlobPush", "optional": True}],
             "properties": [
                 {"id": "level", "type": "u8", "default": 7, "access": "readwrite"},
                 {"id": "offset", "type": "i16", "default": -5, "access": "readwrite"},
                 {"id": "invert", "type": "bool", "default": True, "access": "readwrite"},
                 {"id": "scale", "type": "f32", "default": 1.5, "access": "readwrite"},
                 {"id": "epoch", "type": "u64", "default": 0x123456789ABCDEF0, "access": "readwrite"},
                 {"id": "ratio", "type": "f64", "default": -2.25, "access": "readwrite"},
                 {"id": "bias", "type": "i64", "default": -1, "access": "readwrite"},
                 {"id": "width", "type": "u16", "default": 1024, "access": "readwrite"},
                 {"id": "samples", "type": "u64", "default": 0, "access": "readonly"},
                 {"id": "peak", "type": "i32", "default": 0, "access": "readonly"},
                 {"id": "locked", "type": "bool", "default": False, "access": "readonly"},
                 {"id": "errors", "type": "u16", "default": 0, "access": "readonly"}],
             "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]},
            {"id": "Mixer", "kind": "device", "description": "No properties.",
             "ports": [{"id": "a", "direction": "provides", "interface": "SamplePush"},
                       {"id": "b", "direction": "uses", "interface": "SamplePush"}],
             "properties": [],
             "implementations": [{"id": "fpga_sv", "target_kind": "fpga", "language": "sv", "memory_profile": "STATIC_ONLY"}]},
        ],
        "assembly": {
            "instances": [{"id": "host", "component": "Host"},
                          {"id": "fr", "component": "Framer", "properties": {"level": 200, "scale": 0.25}},
                          {"id": "mx1", "component": "Mixer"},
                          {"id": "mx2", "component": "Mixer"}],
            "connections": [
                {"id": "c_in", "from": "host.tx", "to": "fr.in", "class": "data", "queue_depth": 8, "overflow": "return_full"},
                {"id": "c_mid", "from": "fr.out", "to": "mx1.a", "class": "data", "queue_depth": 8, "overflow": "return_full"},
                {"id": "c_mid2", "from": "mx1.b", "to": "mx2.a", "class": "data", "queue_depth": 8, "overflow": "return_full"},
                {"id": "c_out", "from": "mx2.b", "to": "host.rx", "class": "data", "queue_depth": 8, "overflow": "return_full"}],
        },
        "deployments": [
            {"id": "sim", "board": "host_sim",
             "placements": [{"instance": "host", "domain": "apu", "implementation": "linux_c"},
                            {"instance": "fr", "domain": "pl", "implementation": "fpga_sv"},
                            {"instance": "mx1", "domain": "pl", "implementation": "fpga_sv"},
                            {"instance": "mx2", "domain": "pl", "implementation": "fpga_sv"}],
             "bindings": [{"connection": c, "transport": "axi_stream"} for c in ("c_in", "c_mid", "c_mid2", "c_out")]}],
    }


def build_twoproc(out: Path, user: Path, build: Path, standin: bool) -> subprocess.CompletedProcess:
    """Configure and build tests/fpga/twoproc (wf_<process> + cpu_side) for a generated tree."""
    generator = ["-G", "Ninja"] if shutil.which("ninja") else []
    # Only the POSIX platform is needed here: point the runtime's optional FreeRTOS kernel path at
    # nothing, so this build does not depend on whether third_party/freertos has been fetched.
    cfg = run(["cmake", "-S", TWOPROC, "-B", build, *generator, f"-DWF_OUT={out}", f"-DWF_USER_DIR={user}",
               f"-DWF_RUNTIME_DIR={REPO / 'runtime'}", f"-DWF_STANDIN={'ON' if standin else 'OFF'}",
               f"-DWF_FREERTOS_DIR={Path(build) / 'no-freertos'}"])
    if cfg.returncode != 0:
        return cfg
    return run(["cmake", "--build", build, "-j", str(os.cpu_count() or 2)], timeout=1200)
