"""FPGA backend: lint and Verilator simulation of the library and the generated shells."""
from __future__ import annotations

import re
import shutil

import pytest

from fpga_support import (HDL, REF_CORE, generate, host_pack, ir_from, lint, needs_verilator, ref_model, run,
                          synthetic_model, with_reference_core)

pytestmark = needs_verilator


def summary(stdout: str, name: str) -> dict:
    """Parse the one-line PASS/FAIL summary of a testbench into a dict."""
    lines = [ln for ln in stdout.splitlines() if re.match(rf"^(PASS|FAIL) {name}:", ln)]
    assert len(lines) == 1, f"expected exactly one summary line for {name}:\n{stdout}"
    verdict, rest = lines[0].split(" ", 1)
    fields = dict(item.split("=", 1) for item in rest.split(": ", 1)[1].split())
    return {"verdict": verdict, **fields}


# ---------------------------------------------------------------------------- lint
@pytest.mark.parametrize("module", ["wf_sync_fifo", "wf_axis_register_slice", "wf_time_counter",
                                    "wf_axis_time_gate",    # WINNF-XCVR: time gate
                                    "wf_cmd_mailbox", "wf_axis_stamp",   # FPGA-XCVR
                                    "wf_divu", "wf_axis_msg_out"])       # FPGA-XCVR: FPGA Transceiver
def test_library_lint_clean(module):
    proc = lint([HDL / f"{module}.sv"], module, include_dirs=[HDL])   # wf_axis_msg_out uses wf_sync_fifo
    assert proc.returncode == 0 and proc.stderr.strip() == "" and proc.stdout.strip() == "", proc.stderr + proc.stdout


def assert_lint_clean(fpga_dir, user_dir, components, top):
    rtl = fpga_dir / "rtl"
    files = []
    for comp in components:
        files += [rtl / f"{comp}_regs_pkg.sv", rtl / f"{comp}_regs.sv", rtl / f"{comp}_wrapper.sv"]
    files += [rtl / f"{top}.sv"] + [user_dir / comp / f"{comp}_core.sv" for comp in components]
    proc = lint(files, top, include_dirs=[rtl / "lib"])
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr.strip() == "" and proc.stdout.strip() == "", proc.stderr + proc.stdout
    # Each shell on its own as well (this is how the testbenches build them).
    for comp in components:
        shell = lint([rtl / f"{comp}_regs_pkg.sv", rtl / f"{comp}_regs.sv", rtl / f"{comp}_wrapper.sv",
                      user_dir / comp / f"{comp}_core.sv"], f"{comp}_wrapper", include_dirs=[rtl / "lib"])
        assert shell.returncode == 0 and shell.stderr.strip() == "", shell.stderr


def test_generated_rtl_lint_clean_with_reference_core(host_full):
    assert_lint_clean(host_full["fpga"], host_full["user"], ["PhyLoopback"], "RefWaveform_pl_top")


def test_generated_rtl_lint_clean_with_skeleton_core(zcu102):
    assert_lint_clean(zcu102["fpga"], zcu102["user"], ["PhyLoopback"], "RefWaveform_pl_top")


def test_make_lint_target_and_file_list(host_full):
    proc = run(["make", "-C", host_full["sim"], "lint"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "-Wall" in proc.stdout and "-F" in proc.stdout and "%Warning" not in proc.stderr + proc.stdout
    # files.f on its own names every generated and library source (user cores are added by the caller).
    listed = [ln.strip() for ln in (host_full["fpga"] / "files.f").read_text().splitlines()
              if ln.strip() and not ln.startswith("//")]
    library = sorted(f"rtl/lib/{p.name}" for p in HDL.glob("*.sv"))   # every library module (WINNF-TIME added one)
    assert listed == library + ["rtl/PhyLoopback_regs_pkg.sv",
                                "rtl/PhyLoopback_regs.sv", "rtl/PhyLoopback_wrapper.sv", "rtl/RefWaveform_pl_top.sv"]
    assert all((host_full["fpga"] / rel).is_file() for rel in listed)


def test_waivers_are_narrow_and_justified(host_full):
    """The only lint waivers are UNUSEDPARAM around exported constants of the register package."""
    for path in sorted((host_full["fpga"] / "rtl").rglob("*.sv")) + [REF_CORE]:
        text = path.read_text()
        offs = re.findall(r"verilator\s+lint_off\s+(\w+)", text)
        if path.name == "PhyLoopback_regs_pkg.sv":
            assert offs == ["UNUSEDPARAM", "UNUSEDPARAM"]
            assert text.count("lint_on UNUSEDPARAM") == 2 and "UNUSEDPARAM is waived for" in text
        else:
            assert offs == [], f"unexpected lint waiver in {path.name}"
        assert "verilator lint_off" not in text.replace("lint_off UNUSEDPARAM", "")


# ---------------------------------------------------------------------------- library testbenches
def test_library_testbenches_pass(tmp_path):
    proc = run(["make", "-C", HDL / "tb", f"OBJ_DIR={tmp_path / 'obj'}"])
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    fifo = summary(proc.stdout, "tb_wf_sync_fifo")
    rs = summary(proc.stdout, "tb_wf_axis_register_slice")
    assert fifo["verdict"] == "PASS" and int(fifo["errors"]) == 0
    assert int(fifo["pushed"]) > 10000 and int(fifo["full_cycles"]) > 0 and int(fifo["empty_cycles"]) > 0
    assert rs["verdict"] == "PASS" and int(rs["errors"]) == 0 and int(rs["received"]) > 10000
    # Review 05 F-01/F-04: both run through many one-cycle resets, checking nothing is taken or offered in them.
    assert int(fifo["one_cycle_resets"]) >= 20 and int(rs["one_cycle_resets"]) >= 20
    # WINNF-TIME: the time-stamp counter (count model, LO/HI latch, PPS, strobe, alarm)
    tc = summary(proc.stdout, "tb_wf_time_counter")
    assert tc["verdict"] == "PASS" and int(tc["errors"]) == 0
    assert int(tc["latch_pairs"]) >= 400 and int(tc["pps"]) >= 20 and int(tc["alarms"]) >= 20
    assert int(tc["capture_tear_checks"]) >= 120     # FPGA-XCVR: PPS/STROBE pairs with a capture between LO and HI
    # WINNF-XCVR: the time gate (on time, start 0, late forwarded/dropped, underflow, back-pressure, reset)
    tg = summary(proc.stdout, "tb_wf_axis_time_gate")
    assert tg["verdict"] == "PASS" and int(tg["errors"]) == 0
    assert int(tg["packets_out"]) >= 400 and int(tg["late_pulses"]) == 2
    # FPGA-XCVR: command mailbox, TUSER stamp, PL time counter behind AXI4-Lite (coupled and counting)
    mb = summary(proc.stdout, "tb_wf_cmd_mailbox")
    assert mb["verdict"] == "PASS" and int(mb["errors"]) == 0 and int(mb["replies"]) >= 200
    st = summary(proc.stdout, "tb_wf_axis_stamp")
    assert st["verdict"] == "PASS" and int(st["errors"]) == 0 and int(st["packets"]) > 10000
    assert int(st["back_to_back"]) > 0 and int(st["gap_checks"]) > 0 and int(st["resets"]) > 0
    for name in ("tb_wf_axil_time_counter_coupled", "tb_wf_axil_time_counter_incr"):
        at = summary(proc.stdout, name)
        assert at["verdict"] == "PASS" and int(at["errors"]) == 0, name
        assert int(at["latch_checks"]) >= 400 and int(at["read_stalls"]) > 0, name
        assert int(at["capture_tear_checks"]) == 40, name
    # FPGA-XCVR: the divider and the message queues of the FPGA Transceiver
    dv = summary(proc.stdout, "tb_wf_divu")
    assert dv["verdict"] == "PASS" and int(dv["errors"]) == 0
    assert int(dv["divisions"]) > 10000 and int(dv["zero_divs"]) > 0 and int(dv["ignored_starts"]) > 0
    mo = summary(proc.stdout, "tb_wf_axis_msg_out")
    assert mo["verdict"] == "PASS" and int(mo["errors"]) == 0
    assert int(mo["sent"]) > 5000 and int(mo["full_cycles"]) > 0 and int(mo["resets"]) > 0


@pytest.mark.parametrize("old,new,expect", [
    ("(time_ns >= s_tuser)", "1'b1", "a beat left before the start time"),
    ("({1'b0, time_ns} > deadline)", "1'b0", "late forwarded: counters"),
])
def test_time_gate_testbench_detects_a_broken_gate(tmp_path, old, new, expect):
    """WINNF-XCVR mutation check: a gate that opens early or never sees lateness fails its testbench."""
    src = (HDL / "wf_axis_time_gate.sv").read_text()
    assert old in src
    (tmp_path / "wf_axis_time_gate.sv").write_text(src.replace(old, new))
    build = run(["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-GDATA_W=32", "--Mdir", tmp_path / "obj",
                 "--top-module", "wf_axis_time_gate", tmp_path / "wf_axis_time_gate.sv",
                 HDL / "tb" / "tb_wf_axis_time_gate.cpp"])
    assert build.returncode == 0, build.stderr[-3000:]
    proc = run([tmp_path / "obj" / "Vwf_axis_time_gate"])
    assert proc.returncode == 1 and summary(proc.stdout, "tb_wf_axis_time_gate")["verdict"] == "FAIL"
    assert expect in proc.stdout


@pytest.mark.parametrize("module,old,new,expect", [
    ("wf_sync_fifo", "assign s_ready = rst_n && !level[ADDR_W];", "assign s_ready = !level[ADDR_W];",
     "s_ready high while rst_n is low"),
    ("wf_axis_register_slice", "assign s_tready     = rst_n && !skid_valid_q;", "assign s_tready     = !skid_valid_q;",
     "s_tready high while rst_n is low"),
])
def test_library_testbench_detects_a_beat_accepted_in_reset(tmp_path, module, old, new, expect):
    """Mutation check (review 05 F-04): READY high during a one-cycle reset must fail the library testbench."""
    src = (HDL / f"{module}.sv").read_text()
    assert old in src
    (tmp_path / f"{module}.sv").write_text(src.replace(old, new))
    params = ["-GWIDTH=24", "-GDEPTH=8"] if module == "wf_sync_fifo" else ["-GDATA_W=32"]
    build = run(["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal", *params, "--Mdir", tmp_path / "obj",
                 "--top-module", module, tmp_path / f"{module}.sv", HDL / "tb" / f"tb_{module}.cpp"])
    assert build.returncode == 0, build.stderr[-3000:]
    proc = run([tmp_path / "obj" / f"V{module}"])
    assert proc.returncode == 1 and summary(proc.stdout, f"tb_{module}")["verdict"] == "FAIL"
    assert expect in proc.stdout


def test_library_testbench_detects_a_broken_skid_buffer(tmp_path):
    """Mutation check: a register slice that forgets the skid register must fail its testbench."""
    src = (HDL / "wf_axis_register_slice.sv").read_text()
    broken = src.replace("out_q <= skid_valid_q ? skid_q : s_beat;", "out_q <= s_beat;")
    assert broken != src
    work = tmp_path / "hdl"
    (work / "tb").mkdir(parents=True)
    (work / "wf_axis_register_slice.sv").write_text(broken)
    shutil.copyfile(HDL / "tb" / "tb_wf_axis_register_slice.cpp", work / "tb" / "tb_wf_axis_register_slice.cpp")
    build = run(["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "-GDATA_W=32", "--Mdir", tmp_path / "obj",
                 "--top-module", "wf_axis_register_slice", work / "wf_axis_register_slice.sv",
                 work / "tb" / "tb_wf_axis_register_slice.cpp"])
    assert build.returncode == 0, build.stderr[-3000:]
    proc = run([tmp_path / "obj" / "Vwf_axis_register_slice"])
    assert proc.returncode == 1 and summary(proc.stdout, "tb_wf_axis_register_slice")["verdict"] == "FAIL"


# ---------------------------------------------------------------------------- generated testbench, reference core
def test_register_block_testbench_passes(host_full_tb):
    """Registers only (stream-model=none): reset values, ID/VERSION, read-write walk, strobes, SLVERR."""
    assert host_full_tb["proc"].returncode == 0, host_full_tb["proc"].stdout[-4000:] + host_full_tb["proc"].stderr[-4000:]
    proc = run([host_full_tb["binary"], "seed=7", "stream-model=none"])
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert proc.returncode == 0 and res["verdict"] == "PASS", proc.stdout
    assert res["registers"] == "6" and res["errors"] == "0" and res["stream_model"] == "none"
    assert int(res["register_checks"]) > 150 and int(res["axil_writes"]) > 80 and int(res["axil_reads"]) > 60
    assert res["packets"] == "0" and res["beats"] == "0"


def test_stream_loopback_testbench_passes(host_full_tb):
    """`make test`: the directive in the reference core selects the loopback model and the packet counter."""
    proc = host_full_tb["proc"]
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    assert "stream-model=loopback packet-counter=loop_count" in proc.stdout       # taken from the core's wf:tb line
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert res["verdict"] == "PASS" and res["errors"] == "0" and res["stream_model"] == "loopback"
    assert res["packets"] == "216"            # 200 + 16 after the soft reset
    assert int(res["beats"]) > 2000
    # Review 05 F-01: one check of a one-cycle reset, then 24 rounds of traffic cut by a single-cycle
    # (some two-cycle) rst_n pulse, each followed by fresh packets that must come back alone and intact.
    assert res["short_resets"] == "25"
    assert res["soft_resets"] == "16"        # review 05 F-02: soft resets during traffic, see below


def _old_reset_wrapper(text: str) -> str:
    """The shell as review 05 found it: core reset registered one cycle late, nothing gated at the
    core boundary, soft reset applied at once (not at a packet boundary)."""
    for old, new in (("assign core_rst_n = core_rst_n_q && rst_n && !soft_hold_q;", "assign core_rst_n = core_rst_n_q;"),
                     ("if (!rst_n || soft_hold_q) begin", "if (!rst_n || ctrl_soft_reset) begin")):
        assert old in text
        text = text.replace(old, new)
    text, n = re.subn(r"assign pass_(\w+) = core_rst_n && .*?;", r"assign pass_\1 = 1'b1;", text)
    assert n == 2
    return text


def _immediate_soft_reset_wrapper(text: str) -> str:
    """Only the soft reset as review 05 found it: applied at once, mid-packet."""
    old = "if (!rst_n || soft_hold_q) begin"
    assert old in text
    text = text.replace(old, "if (!rst_n || ctrl_soft_reset) begin")
    text = text.replace("assign core_rst_n = core_rst_n_q && rst_n && !soft_hold_q;", "assign core_rst_n = core_rst_n_q && rst_n;")
    text, n = re.subn(r"assign pass_(\w+) = core_rst_n && .*?;", r"assign pass_\1 = core_rst_n;", text)
    assert n == 2
    return text


def _run_mutant(host_full, tmp_path, wrapper_fn, old_library: bool):
    fpga = tmp_path / "fpga"
    shutil.copytree(host_full["fpga"], fpga, ignore=shutil.ignore_patterns("obj_dir"))
    wrapper = fpga / "rtl" / "PhyLoopback_wrapper.sv"
    wrapper.write_text(wrapper_fn(wrapper.read_text()))
    if old_library:
        for name, pairs in (("wf_sync_fifo.sv", [("rst_n && !level", "!level"), ("rst_n && (level", "(level")]),
                            ("wf_axis_register_slice.sv", [("rst_n && !skid_valid_q", "!skid_valid_q"),
                                                           ("rst_n && out_valid_q", "out_valid_q")])):
            lib = fpga / "rtl" / "lib" / name
            src = lib.read_text()
            for old, new in pairs:
                assert old in src
                src = src.replace(old, new)
            lib.write_text(src)
    proc = run(["make", "-C", fpga / "sim", "test", f"USER_DIR={host_full['user']}", f"OBJ_DIR={tmp_path / 'obj'}"])
    assert proc.returncode != 0, "the mutant passed the testbench"
    assert summary(proc.stdout, "tb_PhyLoopback")["verdict"] == "FAIL"
    return proc.stdout


def test_one_cycle_reset_bug_of_review_05_is_detected(host_full, tmp_path):
    """Mutation check (review 05 F-01): the original shell and a library without READY/VALID gating
    in reset. The one-cycle reset rounds of the testbench must see a stale beat come out after a reset."""
    out = _run_mutant(host_full, tmp_path, _old_reset_wrapper, old_library=True)
    assert "tready is high while rst_n is low" in out
    assert re.search(r"packet \d+ differs|that nobody sent", out), out[-3000:]


def test_soft_reset_splice_of_review_05_is_detected(host_full, tmp_path):
    """Mutation check (review 05 F-02): a soft reset applied at once, in the middle of a packet, must
    be caught by the soft-reset rounds of the testbench as a spliced or truncated packet."""
    out = _run_mutant(host_full, tmp_path, _immediate_soft_reset_wrapper, old_library=False)
    assert "is not one that was sent (spliced or truncated)" in out, out[-3000:]


@pytest.mark.parametrize("seed", [4, 17, 23])
def test_soft_reset_during_traffic_never_splices_or_truncates(host_full_tb, seed):
    """Review 05 F-02: 16 rounds of CONTROL.SOFT_RESET set and released at random moments during
    traffic; every packet that comes out is one that was sent, whole; those sent after it all return."""
    proc = run([host_full_tb["binary"], f"seed={seed}", "packets=60", "stream-model=loopback", "packet-counter=loop_count"])
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert proc.returncode == 0 and res["verdict"] == "PASS" and res["soft_resets"] == "16", proc.stdout


def test_testbench_rejects_unknown_arguments(host_full_tb):
    for arg in ("stream-model=bogus", "nonsense=1"):
        proc = run([host_full_tb["binary"], arg])
        assert proc.returncode == 1 and proc.stdout.startswith("FAIL tb_PhyLoopback:")
    proc = run([host_full_tb["binary"], "stream-model=loopback", "packet-counter=gain", "packets=4"])
    assert proc.returncode == 1 and "does not name a read-only property" in proc.stdout


MUTATIONS = {
    # name: (text in the reference core, replacement, text expected in the testbench output)
    "corrupts_data": (".s_data  ({s_tx_tlast, s_tx_tkeep, s_tx_tdata}),",
                      ".s_data  ({s_tx_tlast, s_tx_tkeep, s_tx_tdata ^ {{(DATA_W-1){1'b0}}, fifo_level[3]}}),",
                      "differs"),
    "ignores_enable": ("assign accept      = enable || in_packet_q;", "assign accept      = 1'b1;",
                       "while CONTROL.ENABLE was 0"),
    "counts_beats": ("if (m_fire && m_rx_tlast) begin", "if (m_fire) begin", "property loop_count is"),
    "ignores_backpressure": (".m_ready (m_rx_tready),", ".m_ready (1'b1),", "error"),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_testbench_detects_a_broken_core(host_full, tmp_path, name):
    """Mutation check: the generated testbench must fail for cores that are wrong in different ways."""
    old, new, expect = MUTATIONS[name]
    src = REF_CORE.read_text()
    assert old in src
    user = tmp_path / "user"
    (user / "PhyLoopback").mkdir(parents=True)
    (user / "PhyLoopback" / "PhyLoopback_core.sv").write_text(src.replace(old, new))
    proc = run(["make", "-C", host_full["sim"], "test", f"USER_DIR={user}", f"OBJ_DIR={tmp_path / 'obj'}"])
    assert proc.returncode != 0, "a broken core passed the testbench"
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert res["verdict"] == "FAIL" and int(res["errors"]) > 0
    assert expect in proc.stdout


def test_testbench_detects_a_broken_register_block(host_full, tmp_path):
    """Mutation check on generated RTL: a register block that answers OKAY everywhere, and one that ignores WSTRB."""
    rtl = host_full["fpga"] / "rtl"
    good = (rtl / "PhyLoopback_regs.sv").read_text()
    cases = {
        "no_slverr": ("s_axi_rresp  <= rd_mapped ? RESP_OKAY : RESP_SLVERR;", "s_axi_rresp  <= RESP_OKAY;", "expected SLVERR"),
        "no_strobe": ("if (w_strb_q[1]) prop_gain_q[15:8] <= w_data_q[15:8];", "prop_gain_q[15:8] <= w_data_q[15:8];", "WSTRB"),
    }
    for name, (old, new, expect) in cases.items():
        assert old in good
        work = tmp_path / name
        work.mkdir()
        (work / "PhyLoopback_regs.sv").write_text(good.replace(old, new))
        build = run(["verilator", "--cc", "--exe", "--build", "-j", "0", "-Wno-fatal", "--Mdir", work / "obj",
                     "--top-module", "PhyLoopback_wrapper", "-y", rtl / "lib", "-CFLAGS", f"-std=c++17 -I{host_full['sim']}",
                     rtl / "PhyLoopback_regs_pkg.sv", work / "PhyLoopback_regs.sv", rtl / "PhyLoopback_wrapper.sv",
                     REF_CORE, host_full["sim"] / "tb_PhyLoopback.cpp"])
        assert build.returncode == 0, build.stderr[-3000:]
        proc = run([work / "obj" / "VPhyLoopback_wrapper", "stream-model=none"])
        assert proc.returncode == 1 and expect in proc.stdout, proc.stdout


def test_skeleton_core_builds_and_passes_the_register_tests(zcu102):
    """A freshly generated project (skeleton core, stream-model=none) simulates out of the box."""
    proc = run(["make", "-C", zcu102["sim"], "test"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert res["verdict"] == "PASS" and res["stream_model"] == "none" and res["beats"] == "0"


# ---------------------------------------------------------------------------- other bus widths and shapes
@pytest.mark.parametrize("data_bits,addr_bits", [(8, 5), (64, 12), (128, 16), (512, 32)])
def test_loopback_with_other_stream_and_address_widths(tmp_path, data_bits, addr_bits):
    """The same reference core under other board packs: TDATA of 8..512 bits, other register windows."""
    ir = ir_from(ref_model(), "host_full", tmp_path / "model", pack=host_pack(data_bits=data_bits, addr_bits=addr_bits))
    assert ir["board"]["fpga"]["axi_stream_data_bits"] == data_bits
    out, user = tmp_path / "out", with_reference_core(tmp_path / "user")
    generate(ir, out, user)
    assert_lint_clean(out / "gen" / "fpga", user, ["PhyLoopback"], "RefWaveform_pl_top")
    proc = run(["make", "-C", out / "gen" / "fpga" / "sim", "test", "PACKETS=120"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    res = summary(proc.stdout, "tb_PhyLoopback")
    assert res["verdict"] == "PASS" and res["stream_model"] == "loopback" and res["packets"] == "136"


def test_synthetic_model_lints_and_simulates(tmp_path):
    """Two components, three instances, every property type, open ports, an FPGA-to-FPGA chain."""
    ir = ir_from(synthetic_model(), "sim", tmp_path / "model")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(ir, out, user)
    assert_lint_clean(out / "gen" / "fpga", user, ["Framer", "Mixer"], "Synth_pl_top")
    proc = run(["make", "-C", out / "gen" / "fpga" / "sim", "lint", "test"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    framer = summary(proc.stdout, "tb_Framer")
    mixer = summary(proc.stdout, "tb_Mixer")
    assert framer["verdict"] == "PASS" and framer["registers"] == "20" and int(framer["register_checks"]) > 400
    assert mixer["verdict"] == "PASS" and mixer["registers"] == "4"


def test_wire_through_core_passes_loopback_in_a_chain_component(tmp_path):
    """A user core written from the skeleton (a plain wire-through) passes the loopback model."""
    ir = ir_from(synthetic_model(), "sim", tmp_path / "model")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(ir, out, user)
    core = user / "Mixer" / "Mixer_core.sv"
    text = core.read_text()
    body_start = text.index("    assign status = 32'd0;")
    body_end = text.index("endmodule")
    body = ("    assign status      = {31'd0, enable};\n"
            "    assign m_b_tdata   = s_a_tdata;\n"
            "    assign m_b_tkeep   = s_a_tkeep;\n"
            "    assign m_b_tlast   = s_a_tlast;\n"
            "    assign m_b_tvalid  = s_a_tvalid && enable;\n"
            "    assign s_a_tready  = m_b_tready && enable;\n"
            "    logic unused_ok;\n"
            "    assign unused_ok = &{1'b0, clk, rst_n};\n\n")
    core.write_text((text[:body_start] + body + text[body_end:]).replace("// wf:tb stream-model=none",
                                                                         "// wf:tb stream-model=loopback"))
    assert_lint_clean(out / "gen" / "fpga", user, ["Framer", "Mixer"], "Synth_pl_top")
    proc = run(["make", "-C", out / "gen" / "fpga" / "sim", "test-Mixer"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    res = summary(proc.stdout, "tb_Mixer")
    assert res["verdict"] == "PASS" and res["stream_model"] == "loopback" and res["packets"] == "216"
