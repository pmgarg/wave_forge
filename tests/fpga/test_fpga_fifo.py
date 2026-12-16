"""Review 05 F-13: wf_sync_fifo has a registered-read variant for deep FIFOs.

REG_READ = 0 reads the memory combinationally (LUT RAM), REG_READ = 1 through a register (the
form block RAM needs), REG_READ = -1 (default) chooses the registered read from 128 words on.
Both variants are simulated with the library testbench (order, level, full and empty, exact
first-word latency, back-to-back reads, one-cycle resets); Yosys, when installed, shows which
RAM primitive each one maps to.
"""
from __future__ import annotations

import re
import shutil

import pytest

from fpga_support import HDL, lint, needs_verilator, run

HAVE_YOSYS = shutil.which("yosys") is not None


def _summary(stdout: str, name: str) -> dict:
    lines = [ln for ln in stdout.splitlines() if re.match(rf"^(PASS|FAIL) {name}:", ln)]
    assert len(lines) == 1, f"expected one summary line for {name}:\n{stdout[-3000:]}"
    verdict, rest = lines[0].split(" ", 1)
    return {"verdict": verdict, **dict(item.split("=", 1) for item in rest.split(": ", 1)[1].split())}


@needs_verilator
@pytest.mark.parametrize("depth,reg_read", [(2, 0), (8, 0), (8, 1), (2, 1), (64, -1), (128, -1), (1024, 1)])
def test_fifo_variants_lint_clean(tmp_path, depth, reg_read):
    proc = run(["verilator", "--lint-only", "-Wall", f"-GDEPTH={depth}", f"-GREG_READ={reg_read}", "-GWIDTH=24",
                "--top-module", "wf_sync_fifo", HDL / "wf_sync_fifo.sv"])
    assert proc.returncode == 0 and proc.stderr.strip() == "", proc.stderr


def _build(tmp_path, src, depth, reg_param, tb_reg_read, name):
    params = [f"-GDEPTH={depth}", "-GWIDTH=24"] + ([f"-GREG_READ={reg_param}"] if reg_param is not None else [])
    build = run(["verilator", "--cc", "--exe", "--build", "-j", "2", "--assert", "-Wall", "-Wno-fatal", *params,
                 "--Mdir", tmp_path / name, "-CFLAGS", f"-O1 -std=c++17 -DTB_DEPTH={depth} -DTB_REG_READ={tb_reg_read} "
                 f"-DTB_NAME={name}", "--top-module", "wf_sync_fifo", src, HDL / "tb" / "tb_wf_sync_fifo.cpp"])
    assert build.returncode == 0, build.stderr[-3000:]
    return run([tmp_path / name / "Vwf_sync_fifo"])


@needs_verilator
@pytest.mark.parametrize("depth,reg_param,latency", [
    (8, 0, 1),          # combinational read, chosen by parameter
    (8, 1, 2),          # registered read, chosen by parameter
    (2, 1, 2),          # registered read at the smallest depth: full after two words
    (64, None, 1),      # automatic below the threshold: combinational
    (128, None, 2),     # automatic at the threshold: registered
])
def test_fifo_variants_pass_the_library_testbench(tmp_path, depth, reg_param, latency):
    """Order, level, full/empty flags, the exact cycle the first word is offered (so the
    automatic choice is checked too), back-to-back reads and one-cycle resets."""
    proc = _build(tmp_path, HDL / "wf_sync_fifo.sv", depth, reg_param, 1 if latency == 2 else 0, "tb_fifo")
    res = _summary(proc.stdout, "tb_fifo")
    assert proc.returncode == 0 and res["verdict"] == "PASS", proc.stdout[-3000:]
    assert res["errors"] == "0" and res["latency"] == str(latency) and res["depth"] == str(depth)
    assert int(res["full_cycles"]) > 0 and int(res["empty_cycles"]) > 0
    assert int(res["b2b_pops"]) > 10000            # one word per cycle in a stream of reads
    assert int(res["full_pop"]) > 0 and int(res["empty_push"]) > 0
    assert int(res["one_cycle_resets"]) >= 20


@needs_verilator
@pytest.mark.parametrize("old,new,expect", [
    # a fetch only when the output register is empty: a bubble between back-to-back reads
    ("assign fetch   = (wr_ptr_q != rd_ptr_q) && (!out_valid_q || pop);",
     "assign fetch   = (wr_ptr_q != rd_ptr_q) && !out_valid_q;", "m_valid low although a word is due"),
    # a fetch from an empty memory: a word offered that was never written
    ("assign fetch   = (wr_ptr_q != rd_ptr_q) && (!out_valid_q || pop);",
     "assign fetch   = (!out_valid_q || pop);", "m_valid high before the word is due"),
    # the full flag of the combinational variant used for the registered one (level misses out_q)
    ("assign level   = (wr_ptr_q - rd_ptr_q) + {{ADDR_W{1'b0}}, out_valid_q};",
     "assign level   = (wr_ptr_q - rd_ptr_q);", "level differs from the model"),
])
def test_fifo_testbench_detects_a_broken_registered_read(tmp_path, old, new, expect):
    src = (HDL / "wf_sync_fifo.sv").read_text()
    assert old in src
    mutant = tmp_path / "wf_sync_fifo.sv"
    mutant.write_text(src.replace(old, new))
    proc = _build(tmp_path, mutant, 8, 1, 1, "tb_fifo_mut")
    assert proc.returncode == 1 and _summary(proc.stdout, "tb_fifo_mut")["verdict"] == "FAIL"
    assert expect in proc.stdout


@needs_verilator
def test_library_makefile_runs_both_fifo_variants(tmp_path):
    proc = run(["make", "-C", HDL / "tb", f"OBJ_DIR={tmp_path / 'obj'}", f"{tmp_path / 'obj'}/wf_sync_fifo_reg/Vwf_sync_fifo",
                f"{tmp_path / 'obj'}/wf_sync_fifo_auto/Vwf_sync_fifo"])
    assert proc.returncode == 0, proc.stderr[-3000:]
    for sub, name, depth in (("wf_sync_fifo_reg", "tb_wf_sync_fifo_reg", "8"), ("wf_sync_fifo_auto", "tb_wf_sync_fifo_auto", "128")):
        out = run([tmp_path / "obj" / sub / "Vwf_sync_fifo"])
        res = _summary(out.stdout, name)
        assert out.returncode == 0 and res["verdict"] == "PASS" and res["latency"] == "2" and res["depth"] == depth


@pytest.mark.skipif(not HAVE_YOSYS, reason="yosys is not installed")
@pytest.mark.parametrize("depth,reg_read,primitive", [
    (16, None, "RAM32M"),      # automatic, shallow: distributed (LUT) RAM
    (64, None, "RAM64M"),
    (128, None, "RAMB18E2"),   # automatic, deep: block RAM
    (512, 1, "RAMB18E2"),
    (2048, 1, "RAMB36E2"),
])
def test_fifo_ram_mapping_with_yosys(tmp_path, depth, reg_read, primitive):
    """Open-source synthesis for an UltraScale+ part: which RAM primitive each choice maps to.
    (Evidence of the RAM style only; WaveForge does not run vendor synthesis or timing.)"""
    params = f"-set WIDTH 32 -set DEPTH {depth}" + (f" -set REG_READ {reg_read}" if reg_read is not None else "")
    stat = tmp_path / "stat.txt"
    proc = run(["yosys", "-q", "-p", f"read_verilog -sv {HDL / 'wf_sync_fifo.sv'}; chparam {params} wf_sync_fifo; "
                                     f"synth_xilinx -family xcup -top wf_sync_fifo; tee -q -o {stat} stat"], timeout=300)
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    cells = stat.read_text()
    assert primitive in cells, cells
    if primitive.startswith("RAMB"):
        assert not re.search(r"RAM(32|64|128|256)[MX]", cells), cells


@pytest.mark.parametrize("tool", ["verilator", "iverilog", "yosys"])
def test_fifo_reg_read_guard_stops_every_tool(tmp_path, tool):
    """REG_READ other than -1, 0 or 1 is refused by every tool (same guard style as DEPTH, review 05 F-05)."""
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed")
    src = HDL / "wf_sync_fifo.sv"
    for value in (-1, 0, 1, 2, -2, 7):
        if tool == "verilator":
            proc = run(["verilator", "--lint-only", "-Wall", f"-GREG_READ={value}", "--top-module", "wf_sync_fifo", src])
        elif tool == "iverilog":
            proc = run(["iverilog", "-g2012", "-o", tmp_path / "a.out", "-s", "wf_sync_fifo", f"-Pwf_sync_fifo.REG_READ={value}", src])
        else:
            # Yosys chparam cannot decode a negative literal: -1 is the default (left unset), -2 is skipped.
            if value < -1:
                continue
            setp = f"chparam -set REG_READ {value} wf_sync_fifo; " if value >= 0 else ""
            proc = run(["yosys", "-q", "-p", f"read_verilog -sv {src}; {setp}hierarchy -check -top wf_sync_fifo"])
        ok = value in (-1, 0, 1)
        assert (proc.returncode == 0) == ok, f"{tool} REG_READ={value}: {proc.stdout[-500:]}{proc.stderr[-500:]}"
        if tool == "verilator" and not ok:
            assert "REG_READ must be -1 (automatic), 0 (combinational) or 1 (registered)" in proc.stderr
