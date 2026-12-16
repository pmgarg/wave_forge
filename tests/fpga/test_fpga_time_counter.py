"""FPGA-XCVR: the PL time counter's PPS_CAP / STROBE_CAP pairs are atomic (review 05 F-10 convention).

The library testbenches (`make -C hdl/tb`, run by test_fpga_sim.py) check that a capture landing
between the LO and the HI read does not tear a pair. Here the same testbenches run against mutants
of hdl/wf_time_counter.sv that return the live capture's high word, as version 1 did, and must
FAIL; the generated software header must compile on its own and agree with the RTL.
"""
from __future__ import annotations

import re
import shutil
import subprocess

import pytest

from fpga_support import HDL, REPO, needs_verilator, run

pytestmark = needs_verilator

TPL = REPO / "host" / "wf" / "generators" / "fpga" / "templates"
RTL = HDL / "wf_time_counter.sv"

PPS_HI = "A_PPS_HI:   reg_rdata = pps_hi_q;"
STB_HI = "A_STB_HI:   reg_rdata = stb_hi_q;"
MUTANTS = {
    # version 1: the HI read returns the live capture
    "pps_live_hi": [(PPS_HI, "A_PPS_HI:   reg_rdata = pps_cap_q[63:32];")],
    "strobe_live_hi": [(STB_HI, "A_STB_HI:   reg_rdata = stb_cap_q[63:32];")],
    # the LO reads of the captures latch nothing
    "no_capture_latch": [("A_PPS_LO:  pps_hi_q   <= pps_cap_q[63:32];", ""),
                         ("A_STB_LO:  stb_hi_q   <= stb_cap_q[63:32];", "")],
}
VFLAGS = ["--cc", "--exe", "--build", "-Wall", "-Wno-fatal", "--assert", "-j", "2"]


def mutant(tmp_path, name: str):
    text = RTL.read_text(encoding="utf-8")
    for old, new in MUTANTS[name]:
        assert text.count(old) == 1, f"mutation target not found (RTL changed?): {old}"
        text = text.replace(old, new)
    path = tmp_path / name / "wf_time_counter.sv"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return path


def headers(tmp_path):
    inc = tmp_path / "include"
    inc.mkdir(exist_ok=True)
    shutil.copy(TPL / "wf_reg_io.h.tmpl", inc / "wf_reg_io.h")
    shutil.copy(TPL / "wf_pl_time_regs.h.tmpl", inc / "wf_pl_time_regs.h")
    return inc


def build_and_run(tmp_path, tag: str, counter_rtl, axil: bool) -> subprocess.CompletedProcess:
    mdir = tmp_path / f"obj_{tag}"
    if axil:
        inc = headers(tmp_path)
        cmd = ["verilator", *VFLAGS, "-GHOST_COUPLED=0", "-GRESET_INCR=32'h0A000000",
               "-CFLAGS", f"-O1 -std=c++17 -I{inc} -DTB_COUPLED=0 -DTB_RESET_INCR=0x0A000000u -DTB_NAME=tb_{tag}",
               "--Mdir", str(mdir), "--top-module", "wf_axil_time_counter",
               str(HDL / "wf_axil_time_counter.sv"), str(counter_rtl), str(HDL / "tb" / "tb_wf_axil_time_counter.cpp")]
        exe = mdir / "Vwf_axil_time_counter"
    else:
        cmd = ["verilator", *VFLAGS, "-CFLAGS", "-O1 -std=c++17", "--Mdir", str(mdir), "--top-module", "wf_time_counter",
               str(counter_rtl), str(HDL / "tb" / "tb_wf_time_counter.cpp")]
        exe = mdir / "Vwf_time_counter"
    built = run(cmd, timeout=900)
    assert built.returncode == 0, built.stdout[-3000:] + built.stderr[-3000:]
    return run([exe], timeout=300)


@pytest.mark.parametrize("name,torn", [("pps_live_hi", "PPS_CAP pair torn"),
                                       ("strobe_live_hi", "STROBE_CAP pair torn"),
                                       # fails the older capture checks first (only 10 errors are printed)
                                       ("no_capture_latch", "capture is not the count")])
def test_counter_testbench_catches_a_torn_capture_pair(tmp_path, name, torn):
    proc = build_and_run(tmp_path, name, mutant(tmp_path, name), axil=False)
    assert proc.returncode != 0, proc.stdout
    assert re.search(r"^FAIL tb_wf_time_counter:", proc.stdout, re.M), proc.stdout
    assert torn in proc.stdout, proc.stdout
    if name == "pps_live_hi":
        assert "STROBE_CAP pair torn" not in proc.stdout, proc.stdout
    if name == "strobe_live_hi":
        assert "PPS_CAP pair torn" not in proc.stdout, proc.stdout


def test_axi_testbench_catches_the_version_1_capture_registers(tmp_path):
    """Through AXI4-Lite and the wf_pl_time_regs.h accessors: the version 1 behaviour (both HI words
    live) fails every capture tear round, and only those."""
    rtl = tmp_path / "v1" / "wf_time_counter.sv"
    rtl.parent.mkdir()
    text = RTL.read_text(encoding="utf-8")
    for old, new in MUTANTS["pps_live_hi"] + MUTANTS["strobe_live_hi"]:
        text = text.replace(old, new)
    rtl.write_text(text, encoding="utf-8")
    proc = build_and_run(tmp_path, "v1", rtl, axil=True)
    assert proc.returncode != 0, proc.stdout
    m = re.search(r"^FAIL tb_v1: (\d+) errors", proc.stdout, re.M)
    assert m and int(m.group(1)) == 40, proc.stdout
    errors = [ln for ln in proc.stdout.splitlines() if ln.strip().startswith("error at cycle")]
    assert errors and all("pair torn by a capture" in ln for ln in errors), proc.stdout


def test_axi_testbench_passes_on_the_library_counter(tmp_path):
    proc = build_and_run(tmp_path, "lib", RTL, axil=True)
    assert proc.returncode == 0, proc.stdout
    assert re.search(r"^PASS tb_lib: .*capture_tear_checks=40 .*errors=0", proc.stdout, re.M), proc.stdout


def test_software_header_matches_the_rtl(tmp_path):
    """wf_pl_time_regs.h compiles alone as C99 and C++17 (-Wall -Wextra -Werror) and its version
    and register indices are the RTL's."""
    inc = headers(tmp_path)
    src = tmp_path / "use.c"
    src.write_text('#include "wf_pl_time_regs.h"\nint main(void) { return (int)WF_PL_TIME_REG_COUNT - 14; }\n')
    for compiler, std in (("gcc", "-std=c99"), ("g++", "-std=c++17")):
        if shutil.which(compiler) is None:
            pytest.skip(f"{compiler} not found")
        lang = ["-x", "c++"] if compiler == "g++" else []
        proc = run([compiler, std, "-Wall", "-Wextra", "-Werror", "-pedantic", f"-I{inc}", *lang, str(src),
                    "-o", str(tmp_path / f"use_{compiler}")])
        assert proc.returncode == 0, proc.stderr
        assert run([tmp_path / f"use_{compiler}"]).returncode == 0
    rtl = RTL.read_text(encoding="utf-8")
    hdr = (inc / "wf_pl_time_regs.h").read_text(encoding="utf-8")
    version = re.search(r"localparam logic \[31:0\] VERSION = 32'h([0-9A-Fa-f_]+);", rtl).group(1).replace("_", "")
    assert f"WF_PL_TIME_VERSION_VALUE   0x{version.upper()}u" in hdr
    rtl_idx = {name: int(i) for name, i in re.findall(r"localparam logic \[3:0\] A_(\w+)\s*=\s*4'd(\d+);", rtl)}
    names = {"TIME_LO": "TIME_LO", "TIME_HI": "TIME_HI", "INCR": "INCR", "CTRL": "CTRL", "LOAD_LO": "LOAD_LO",
             "LOAD_HI": "LOAD_HI", "PPS_LO": "PPS_CAP_LO", "PPS_HI": "PPS_CAP_HI", "STB_LO": "STROBE_CAP_LO",
             "STB_HI": "STROBE_CAP_HI", "ALARM_LO": "ALARM_LO", "ALARM_HI": "ALARM_HI", "STATUS": "STATUS",
             "VERSION": "VERSION"}
    assert set(rtl_idx) == set(names)
    for rtl_name, c_name in names.items():
        m = re.search(rf"#define WF_PL_TIME_REG_{c_name}\s+0x([0-9A-F]+)u", hdr)
        assert m and int(m.group(1), 16) == 4 * rtl_idx[rtl_name], c_name
