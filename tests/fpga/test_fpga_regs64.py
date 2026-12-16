"""Review 05 F-10 (atomic 64-bit registers) and F-11 (register-access responses).

F-10: the generated register block makes a 64-bit property atomic: the LO write fills a shadow
register, the HI write commits both words in one cycle; the LO read captures the HI word. A
Verilator testbench (regs64/tb_regs64.cpp) watches the core side of the block on every cycle
while software writes LO and HI with gaps between them, and reads a moving 64-bit input.

F-11: a write to a read-only register answers OKAY by default; a board pack can choose SLVERR
with fpga.axi_lite_ro_write_response. Unmapped addresses answer SLVERR; the low address bits
are ignored (AXI4-Lite: the byte lanes and WSTRB carry the byte position).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from fpga_support import (HAVE_VERILATOR, compile_model, generate, host_pack, ir_from, needs_verilator, run,
                          synthetic_model)
from wf.generators.fpga import FpgaBackendError
from wf.generators.fpga import model as fpga_model

TB64 = Path(__file__).resolve().parent / "regs64" / "tb_regs64.cpp"


def _summary(stdout: str) -> dict:
    lines = [ln for ln in stdout.splitlines() if re.match(r"^(PASS|FAIL) tb_regs64:", ln)]
    assert len(lines) == 1, stdout[-3000:]
    verdict, rest = lines[0].split(" ", 1)
    return {"verdict": verdict, **dict(item.split("=", 1) for item in rest.split(": ", 1)[1].split())}


@pytest.fixture(scope="module")
def synth(tmp_path_factory):
    base = tmp_path_factory.mktemp("synth64")
    ir = ir_from(synthetic_model(), "sim", base / "model")
    out = base / "out"
    generate(ir, out, base / "user")
    return {"base": base, "fpga": out / "gen" / "fpga", "out": out}


def _build_tb(fpga: Path, regs_sv: Path, obj: Path, fatal: bool = True) -> Path:
    # The register block alone does not use the stream constants of its package (the wrapper
    # does): UNUSEDPARAM is the only warning waived for this stand-alone build.
    warn = ["-Wall", "-Wno-UNUSEDPARAM"] if fatal else ["-Wno-fatal"]
    build = run(["verilator", "--cc", "--exe", "--build", "-j", "2", "--assert", *warn, "--Mdir", obj,
                  "--top-module", "Framer_regs", "-CFLAGS", f"-O1 -std=c++17 -I{fpga / 'sim'}",
                  fpga / "rtl" / "Framer_regs_pkg.sv", regs_sv, TB64])
    assert build.returncode == 0, build.stdout[-3000:] + build.stderr[-3000:]
    return obj / "VFramer_regs"


@needs_verilator
@pytest.mark.parametrize("seed", [1, 9])
def test_core_never_sees_a_torn_64bit_value(synth, tmp_path, seed):
    binary = _build_tb(synth["fpga"], synth["fpga"] / "rtl" / "Framer_regs.sv", tmp_path / "obj")
    proc = run([binary, f"seed={seed}", "ops=3000"])
    res = _summary(proc.stdout)
    assert proc.returncode == 0 and res["verdict"] == "PASS", proc.stdout[-3000:]
    assert res["torn"] == "0" and res["errors"] == "0"
    # The test has teeth: thousands of cycles in which a LO word was written and HI was not yet.
    assert int(res["writes"]) > 1500 and int(res["exposed_cycles"]) > 20000
    assert int(res["reads"]) > 500 and int(res["reads_between"]) > 300
    # Edge cases: byte strobes on both words, HI written alone, rst_n pulse between LO and HI.
    assert int(res["strobed"]) > 200 and int(res["hi_only"]) > 100 and int(res["resets_between"]) > 100


def _non_atomic_write(text: str) -> str:
    """The register block as review 05 found it: the LO write goes straight to the core."""
    out = re.sub(r"(prop_\w+)_lo_shadow_q(\[\d+:\d+\]) <=", r"\1_q\2 <=", text)
    out = re.sub(r"\n\s*(prop_\w+)_q\[31:0\] <= \1_lo_shadow_q;", "", out)
    assert out != text
    return out


def _unlatched_read(text: str) -> str:
    """HI read of the read-only 64-bit property straight from the core (no capture on LO)."""
    old = "rd_value = prop_samples_hi_q;"
    assert old in text
    return text.replace(old, "rd_value = prop_samples_i[63:32];")


def _shadow_not_reset(text: str) -> str:
    """The LO shadow keeps a half-written word across rst_n: the next HI write commits it."""
    out = re.sub(r"\n\s*prop_epoch_lo_shadow_q <= \S+;", "", text, count=1)
    assert out != text
    return out


def _hi_strobes_ignored(text: str) -> str:
    """The HI write commits all four bytes whatever WSTRB says."""
    out = re.sub(r"if \(w_strb_q\[\d\]\) (prop_epoch_q\[(3[2-9]|[4-6]\d):)", r"\1", text)
    assert out != text
    return out


@needs_verilator
@pytest.mark.parametrize("mutant,expect", [(_non_atomic_write, "torn value of"), (_unlatched_read, "torn read of samples"),
                                           (_shadow_not_reset, "epoch: after the HI write the core sees"),
                                           (_hi_strobes_ignored, "epoch: after the HI write the core sees")])
def test_torn_value_testbench_detects_the_old_register_block(synth, tmp_path, mutant, expect):
    src = (synth["fpga"] / "rtl" / "Framer_regs.sv").read_text()
    regs = tmp_path / "Framer_regs.sv"
    regs.write_text(mutant(src))
    binary = _build_tb(synth["fpga"], regs, tmp_path / "obj", fatal=False)
    proc = run([binary, "ops=600"])
    assert proc.returncode == 1 and _summary(proc.stdout)["verdict"] == "FAIL"
    assert expect in proc.stdout


def test_register_header_documents_and_keeps_the_64bit_order(synth):
    header = (synth["fpga"] / "include" / "Framer_regs.h").read_text()
    assert "#define FRAMER_REGS_WIDE_ATOMIC    1u" in header
    assert "the HI write commits" in header and "The LO read captures the HI word" in header
    for prop in ("epoch", "ratio", "bias"):
        setter = header.split(f"Framer_regs_set_{prop}(")[1].split("\n}")[0]
        lo, hi = setter.index(f"FRAMER_REG_PROP_{prop.upper()}_LO_OFFSET"), setter.index(f"FRAMER_REG_PROP_{prop.upper()}_HI_OFFSET")
        assert lo < hi, f"set_{prop} must write LO before HI"
    for prop in ("epoch", "ratio", "bias", "samples"):
        getter = header.split(f"Framer_regs_get_{prop}(")[1].split("\n}")[0]
        assert getter.index(f"PROP_{prop.upper()}_LO_OFFSET") < getter.index(f"PROP_{prop.upper()}_HI_OFFSET")
    readme = (synth["fpga"] / "README.md").read_text()
    assert "64-bit properties are atomic only in the documented order" in readme
    regmd = (synth["fpga"] / "Framer_regs.md").read_text()
    assert "commits both words to the core in the same clock cycle" in regmd
    rtl = (synth["fpga"] / "rtl" / "Framer_regs.sv").read_text()
    assert "64-bit properties are atomic (review 05, F-10)" in rtl


@pytest.mark.skipif(shutil.which("gcc") is None, reason="gcc is not installed")
def test_c_accessors_access_lo_then_hi(synth, tmp_path):
    """The C accessors, compiled and run against a recording wf_reg_io: LO first, both ways."""
    prog = tmp_path / "order.c"
    prog.write_text(r'''
#include <stdio.h>
#include "Framer_regs.h"
static unsigned n; static char log_[64][16];
static uint32_t rd(void *ctx, uint32_t off) { (void)ctx; snprintf(log_[n++], 16, "R%03X", off); return off; }
static void wr(void *ctx, uint32_t off, uint32_t v) { (void)ctx; snprintf(log_[n++], 16, "W%03X=%08X", off, v); }
int main(void) {
    const wf_reg_io io = {rd, wr, 0};
    Framer_regs_set_epoch(&io, 0x1122334455667788ull);
    (void)Framer_regs_get_epoch(&io);
    (void)Framer_regs_get_samples(&io);
    for (unsigned i = 0; i < n; i++) printf("%s\n", log_[i]);
    return 0;
}
''')
    exe = tmp_path / "order"
    cc = run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", f"-I{synth['fpga'] / 'include'}", prog, "-o", exe])
    assert cc.returncode == 0, cc.stderr
    assert run([exe]).stdout.split() == ["W020=55667788", "W024=11223344", "R020", "R024", "R03C", "R040"]


# ---------------------------------------------------------------------------- F-11
def test_read_only_write_response_defaults_to_okay(synth):
    regmap = json.loads((synth["fpga"] / "Framer_regs.json").read_text())
    assert regmap["bus"]["read_only_write_response"] == "OKAY" and regmap["bus"]["unmapped_response"] == "SLVERR"
    assert "#define FRAMER_REGS_RO_WRITE_SLVERR 0u" in (synth["fpga"] / "include" / "Framer_regs.h").read_text()
    assert "answer\n//     OKAY" in (synth["fpga"] / "rtl" / "Framer_regs.sv").read_text()


def _slverr_tree(tmp_path: Path) -> Path:
    pack = host_pack()
    pack["fpga"]["axi_lite_ro_write_response"] = "slverr"
    ir = ir_from(synthetic_model(), "sim", tmp_path / "model", pack=pack)
    out = tmp_path / "out"
    generate(ir, out, tmp_path / "user")
    return out / "gen" / "fpga"


def test_read_only_write_response_slverr_option(tmp_path):
    fpga = _slverr_tree(tmp_path)
    regmap = json.loads((fpga / "Framer_regs.json").read_text())
    assert regmap["bus"]["read_only_write_response"] == "SLVERR"
    assert "#define FRAMER_REGS_RO_WRITE_SLVERR 1u" in (fpga / "include" / "Framer_regs.h").read_text()
    assert "SLVERR (board pack `fpga.axi_lite_ro_write_response` is `\"slverr\"`)" in (fpga / "Framer_regs.md").read_text()
    rtl = (fpga / "rtl" / "Framer_regs.sv").read_text()
    okay_list = rtl.split("case (aw_idx_q)")[1].split("wr_okay = 1'b1;")[0]
    assert "REG_PROP_EPOCH_HI_IDX" in okay_list and "REG_CONTROL_IDX" in okay_list
    for ro in ("REG_ID_IDX", "REG_VERSION_IDX", "REG_STATUS_IDX", "REG_PROP_SAMPLES_LO_IDX", "REG_PROP_PEAK_IDX"):
        assert ro not in okay_list
    if not HAVE_VERILATOR:
        pytest.skip("verilator is not installed")
    # The generated testbench expects SLVERR for every read-only register, OKAY for the others.
    proc = run(["make", "-C", fpga / "sim", "lint", "test-Framer", f"OBJ_DIR={tmp_path / 'obj'}"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    assert re.search(r"^PASS tb_Framer: .* errors=0$", proc.stdout, re.M), proc.stdout[-3000:]


@needs_verilator
def test_generated_testbench_checks_the_read_only_write_response(tmp_path):
    """Mutation check: a block generated for SLVERR but answering OKAY fails its testbench."""
    fpga = _slverr_tree(tmp_path)
    regs = fpga / "rtl" / "Framer_regs.sv"
    src = regs.read_text()
    old = "s_axi_bresp  <= wr_okay ? RESP_OKAY : RESP_SLVERR;"
    assert old in src
    regs.write_text(src.replace(old, "s_axi_bresp  <= (wr_okay || aw_idx_q < 10'd4) ? RESP_OKAY : RESP_SLVERR;"))
    proc = run(["make", "-C", fpga / "sim", "test-Framer", f"OBJ_DIR={tmp_path / 'obj'}", "VWARN=-Wno-fatal"])
    assert proc.returncode != 0 and "write to read-only register ID answered BRESP 0, expected 2" in proc.stdout


def test_read_only_write_response_rejects_other_values(tmp_path):
    with pytest.raises(FpgaBackendError, match="axi_lite_ro_write_response"):
        fpga_model.ro_write_response_of("b", {"axi_lite_ro_write_response": "decerr"})
    pack = host_pack()
    pack["fpga"]["axi_lite_ro_write_response"] = "decerr"
    ir, diags = compile_model(synthetic_model(), "sim", tmp_path / "model", pack)
    assert ir is None, "the board-pack schema must refuse an unknown response"


@needs_verilator
def test_generated_testbench_detects_a_non_atomic_64bit_register(synth, tmp_path):
    """The per-component testbench (tb_<Component>.cpp) checks F-10 through the bus as well."""
    fpga = tmp_path / "fpga"
    shutil.copytree(synth["fpga"], fpga, ignore=shutil.ignore_patterns("obj_dir"))
    regs = fpga / "rtl" / "Framer_regs.sv"
    regs.write_text(_non_atomic_write(regs.read_text()))
    proc = run(["make", "-C", fpga / "sim", "test-Framer", f"OBJ_DIR={tmp_path / 'obj'}", "VWARN=-Wno-fatal",
                f"USER_DIR={synth['base'] / 'user'}"])
    assert proc.returncode != 0 and "PROP_EPOCH_LO: a LO write alone changed the value" in proc.stdout, proc.stdout[-3000:]


@needs_verilator
def test_generated_testbench_checks_unaligned_accesses(synth, tmp_path):
    """F-11: the generated testbench writes byte lanes through unaligned addresses; a block that
    answers SLVERR for an unaligned address (not an AXI4-Lite rule) fails it."""
    fpga = tmp_path / "fpga"
    shutil.copytree(synth["fpga"], fpga, ignore=shutil.ignore_patterns("obj_dir"))
    regs = fpga / "rtl" / "Framer_regs.sv"
    src = regs.read_text()
    old = "s_axi_bresp  <= wr_okay ? RESP_OKAY : RESP_SLVERR;"
    assert old in src
    regs.write_text(src.replace(old, "s_axi_bresp  <= (wr_okay && s_axi_awaddr[1:0] == 2'b00) ? RESP_OKAY : RESP_SLVERR;"))
    proc = run(["make", "-C", fpga / "sim", "test-Framer", f"OBJ_DIR={tmp_path / 'obj'}", "VWARN=-Wno-fatal",
                f"USER_DIR={synth['base'] / 'user'}"])
    assert proc.returncode != 0 and re.search(r"write of 0x0[0-9A-F]{2} answered BRESP 2", proc.stdout), proc.stdout[-3000:]
