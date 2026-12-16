"""FPGA backend: the AXI4-Lite command mailbox and the PL time (package FPGA-XCVR, tasks 1 and 2).

The fixture tests/fpga/mbox (model MboxDemo) puts EchoCore in the FPGA domain and EchoApp on
Linux. The operations port ctl is bound to axi_lite, so its two commands (echo, poke) and the
echo reply travel through the command mailbox of EchoCore's register block. EchoCore takes the
PL time (`fpga_time.input`) and its stream port ticks leaves the core with a TUSER time stamp
(`fpga_time.stamp_ports`).

  * generation: register map, package constants, shell ports, PL top (no tools needed);
  * the C accessors of the generated header against a software model of the mailbox (gcc);
  * rule and backend errors: W-LINK-02 for a message too large for the mailbox, E-EXEC-08,
    inconsistent instances, PL clocks the time counter cannot count;
  * end to end on Verilator: `wf build --strict` and `wf test --strict`, and a mutated core
    and stamp module that the run must catch.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fpga_support import (HAVE_CMAKE, HAVE_VERILATOR, REPO, build_twoproc, compile_model, env_with, generate, ir_from,
                          result_line, run)

from wf.generators.fpga import model as fpga_model

MBOX = Path(__file__).resolve().parent / "mbox"
RUNTIME_READY = (REPO / "runtime" / "BUILD_READY").exists()
HAVE_GCC = shutil.which("gcc") is not None
needs_full_flow = pytest.mark.skipif(
    not (HAVE_VERILATOR and HAVE_CMAKE and RUNTIME_READY and shutil.which("ninja")),
    reason="verilator, cmake, ninja and a ready runtime (runtime/BUILD_READY) are needed")


def mbox_model() -> dict:
    return json.loads((MBOX / "model.json").read_text(encoding="utf-8"))


def rule_ids(diags) -> list[str]:
    return [d.rule_id for d in diags.items if d.severity in ("error", "warning")]


@pytest.fixture(scope="module")
def mbox(tmp_path_factory):
    """The fixture generated once (FPGA backend) with its hand-written core."""
    base = tmp_path_factory.mktemp("mbox")
    user = base / "user"
    shutil.copytree(MBOX / "user", user)
    ir = ir_from(mbox_model(), "host_full", base / "model")
    out = base / "out"
    generate(ir, out, user)
    return {"ir": ir, "out": out, "user": user, "fpga": out / "gen" / "fpga", "sim": out / "gen" / "fpga" / "sim"}


# ---- generation ---------------------------------------------------------------------------------

def test_register_map_has_the_mailbox_after_the_properties(mbox):
    regs = json.loads((mbox["fpga"] / "EchoCore_regs.json").read_text())
    entries = regs["registers"] if isinstance(regs, dict) else regs
    names = [r["name"] for r in entries]
    want = ["MBOX_STATUS", "MBOX_DOORBELL", "MBOX_IRQ_EN", "MBOX_CMD_OP", "MBOX_CMD_LEN", "MBOX_REP_OP",
            "MBOX_REP_LEN", "MBOX_COUNT"] + [f"MBOX_CMD_ARG{i}" for i in range(5)] + [f"MBOX_REP_DATA{i}" for i in range(5)]
    assert names[-len(want):] == want, names
    offsets = [int(str(r["offset"]), 0) for r in entries]
    assert offsets == sorted(offsets) and len(set(offsets)) == len(offsets)
    assert offsets[-len(want)] % 4 == 0 and offsets[-1] == offsets[-len(want)] + 4 * (len(want) - 1)


def test_package_numbers_commands_and_replies(mbox):
    pkg = (mbox["fpga"] / "rtl" / "EchoCore_regs_pkg.sv").read_text()
    consts = dict(re.findall(r"localparam\s+(?:int\s+unsigned|logic\s*\[7:0\])\s+(MBOX_\w+)\s*=\s*([^;]+);", pkg))
    assert consts["MBOX_WORDS"].strip() == "5"                 # largest message: EchoRep, 20 bytes
    assert consts["MBOX_BASE_IDX"].strip() == "8"              # after the 8 property and fixed registers
    assert consts["MBOX_OP_CTL_ECHO"] == "8'd0" and consts["MBOX_OP_CTL_POKE"] == "8'd1"
    assert consts["MBOX_REP_CTL_ECHO_REPLY"] == "8'd0"


def test_shell_has_no_stream_for_mailbox_ports_and_a_tuser_on_the_stamped_port(mbox):
    wrapper = (mbox["fpga"] / "rtl" / "EchoCore_wrapper.sv").read_text()
    assert "s_ctl_echo_tdata" not in wrapper and "m_ctl_echo_reply_tdata" not in wrapper
    assert re.search(r"output\s+(wire\s+)?logic\s*\[63:0\]\s*m_ticks_tuser", wrapper), "stamped port has a TUSER"
    assert "wf_axis_stamp" in wrapper and re.search(r"output\s+(wire\s+)?logic\s+irq", wrapper)
    regs = (mbox["fpga"] / "rtl" / "EchoCore_regs.sv").read_text()
    assert "wf_cmd_mailbox" in regs
    top = (mbox["fpga"] / "rtl" / "MboxDemo_pl_top.sv").read_text()
    assert "wf_axil_time_counter" in top and "time_adv_ns" in top and "core_irq" in top
    assert "HOST_COUPLED" in top


def test_reference_waveform_has_no_mailbox_and_no_time_counter(host_full):
    # Nothing changes for a model that does not ask for the mailbox or the PL time.
    top = (host_full["fpga"] / "rtl" / "RefWaveform_pl_top.sv").read_text()
    assert "wf_axil_time_counter" not in top and "_irq" not in top
    assert "wf_cmd_mailbox" not in (host_full["fpga"] / "rtl" / "PhyLoopback_regs.sv").read_text()


@pytest.mark.skipif(not HAVE_GCC, reason="gcc is not installed")
def test_header_accessors_against_a_mailbox_model(mbox, tmp_path):
    exe = tmp_path / "mbox_header_test"
    proc = run(["gcc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic", "-I", mbox["fpga"] / "include",
                MBOX / "mbox_header_test.c", "-o", exe])
    assert proc.returncode == 0, proc.stderr
    proc = run([exe])
    assert proc.returncode == 0 and proc.stdout.startswith("PASS mbox_header"), proc.stdout


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator is not installed")
def test_generated_top_lints_and_register_testbench_passes(mbox):
    proc = run(["make", "-C", mbox["sim"], "lint"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    proc = run(["make", "-C", mbox["sim"], "test"], timeout=900)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    assert "PASS tb_EchoCore" in proc.stdout


@pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator is not installed")
@pytest.mark.parametrize("coupled", [0, 1])
def test_time_counter_slave_lint_clean(coupled):
    proc = run(["verilator", "--lint-only", "-Wall", f"-GHOST_COUPLED={coupled}", "--top-module", "wf_axil_time_counter",
                REPO / "hdl" / "wf_axil_time_counter.sv", REPO / "hdl" / "wf_time_counter.sv"])
    assert proc.returncode == 0 and proc.stderr.strip() == "", proc.stderr


# ---- rules and backend errors -------------------------------------------------------------------

def test_fixture_validates_without_warnings(tmp_path):
    ir, diags = compile_model(mbox_model(), "host_full", tmp_path)
    assert ir is not None and rule_ids(diags) == []


def test_message_too_large_for_the_mailbox_falls_back_to_a_stream(tmp_path):
    model = mbox_model()
    poke = next(m for m in model["messages"] if m["id"] == "Poke")
    poke["fields"].append({"id": "pad", "type": "array", "elem": "u8", "count": 300})
    ir, diags = compile_model(model, "host_full", tmp_path / "m")
    assert ir is not None and rule_ids(diags) == ["W-LINK-02"]
    warning = next(d for d in diags.items if d.rule_id == "W-LINK-02")
    assert "Poke" in warning.message and "256" in warning.message
    design = fpga_model.build(ir)
    assert [c["id"] for c in design["mbox_in"]] == ["c_ctl__echo"]
    assert [c["id"] for c in design["mbox_out"]] == ["c_ctl__echo_reply"]
    assert [c["id"] for c in design["ext_in"]] == ["c_ctl__poke"]
    comp = next(c for c in design["components"] if c["id"] == "EchoCore")
    assert [p["id"] for p in comp["mbox"]["cmds"]] == ["ctl_echo"]
    assert "ctl_poke" in [p["id"] for p in comp["ports"]]


def test_a_message_of_exactly_256_bytes_still_uses_the_mailbox(tmp_path):
    model = mbox_model()
    poke = next(m for m in model["messages"] if m["id"] == "Poke")
    poke["fields"].append({"id": "pad", "type": "array", "elem": "u8", "count": 254})   # 2 + 254
    ir, diags = compile_model(model, "host_full", tmp_path / "m")
    assert ir is not None and rule_ids(diags) == []
    design = fpga_model.build(ir)
    assert {c["id"] for c in design["mbox_in"]} == {"c_ctl__echo", "c_ctl__poke"}
    comp = next(c for c in design["components"] if c["id"] == "EchoCore")
    assert comp["mbox"]["words"] == 64


def two_core_model() -> dict:
    model = mbox_model()
    model["assembly"]["instances"] += [{"id": "core2", "component": "EchoCore"}, {"id": "app2", "component": "EchoApp"}]
    model["assembly"]["connections"] += [
        {"id": "c_ctl2", "from": "app2.ctl", "to": "core2.ctl", "class": "control", "queue_depth": 8,
         "overflow": "return_full"},
        {"id": "c_ticks2", "from": "core2.ticks", "to": "app2.ticks", "class": "data", "queue_depth": 32,
         "overflow": "return_full"}]
    dep = model["deployments"][0]
    dep["placements"] += [{"instance": "core2", "domain": "pl", "implementation": "fpga_sv"},
                          {"instance": "app2", "domain": "apu", "implementation": "linux_c"}]
    dep["bindings"] += [{"connection": "c_ctl2", "transport": "axi_lite"},
                        {"connection": "c_ticks2", "transport": "axi_stream"}]
    return model


def test_two_instances_share_one_mailbox_shell(tmp_path):
    ir = ir_from(two_core_model(), "host_full", tmp_path)
    design = fpga_model.build(ir)
    assert sorted(c["instance"] for c in design["mbox_in"]) == ["core", "core", "core2", "core2"]
    bases = {c["instance"]: c["mbox_base"] for c in design["mbox_in"]}
    assert bases["core"] == bases["core2"]                # relative to each instance's window
    assert {i["irq"] for i in design["instances"]} == {"core_irq", "core2_irq"}


def test_instances_bound_differently_are_refused(tmp_path):
    ir = ir_from(two_core_model(), "host_full", tmp_path)
    bad = copy.deepcopy(ir)
    conn = next(c for c in bad["connections"] if c["id"] == "c_ctl2__echo")
    conn["transport"] = dict(conn["transport"], id="axi_stream")
    with pytest.raises(fpga_model.FpgaBackendError, match="mailbox in one instance"):
        fpga_model.build(bad)


def test_instances_with_different_time_settings_are_refused(tmp_path):
    ir = ir_from(two_core_model(), "host_full", tmp_path)
    bad = copy.deepcopy(ir)
    next(i for i in bad["instances"] if i["id"] == "core2")["fpga_time"] = None
    with pytest.raises(fpga_model.FpgaBackendError, match="fpga_time"):
        fpga_model.build(bad)


@pytest.mark.parametrize("where, stamp_ports", [
    ("app", ["ticks"]),          # fpga_time on a Linux implementation
    ("core", ["ctl"]),           # a provides port of an operations interface
    ("core", ["nope"]),          # no such port
])
def test_bad_fpga_time_is_e_exec_08(tmp_path, where, stamp_ports):
    model = mbox_model()
    comp = next(c for c in model["components"] if c["id"] == ("EchoApp" if where == "app" else "EchoCore"))
    comp["implementations"][0]["fpga_time"] = {"input": True, "stamp_ports": stamp_ports}
    ir, diags = compile_model(model, "host_full", tmp_path)
    assert ir is None and "E-EXEC-08" in rule_ids(diags)


@pytest.mark.parametrize("hz, incr", [(None, 0x0400_0000), (250_000_000, 0x0400_0000), (100_000_000, 0x0A00_0000),
                                      (125_000_000, 0x0800_0000), (4_000_000, round(250 * (1 << 24)))])
def test_time_increment_from_the_pl_clock(hz, incr):
    assert fpga_model.time_increment("b", {"clock_hz": hz} if hz else {}) == incr


@pytest.mark.parametrize("hz", [3_000_000, 1])
def test_pl_clock_too_slow_for_the_time_counter_is_refused(hz):
    with pytest.raises(fpga_model.FpgaBackendError, match="clock_hz"):
        fpga_model.time_increment("b", {"clock_hz": hz})


# ---- the terminal time the Verilated process couples to ---------------------------------------------

@pytest.fixture(scope="module")
def mbox_standin(mbox, tmp_path_factory):
    """The fixture's Verilated process built against the stand-in runtime (tests/fpga/twoproc)."""
    if not (HAVE_VERILATOR and HAVE_CMAKE):
        pytest.skip("verilator and cmake are both needed")
    build = tmp_path_factory.mktemp("mbox_standin")
    proc = build_twoproc(mbox["out"], mbox["user"], build, standin=True)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-6000:]
    return build


@pytest.mark.parametrize("no_time,source", [("0", "terminal"), ("1", "wf_now_us")])
def test_pl_time_couples_to_the_terminal_time_or_falls_back(mbox_standin, no_time, source):
    """The PL counter is loaded from the terminal time and follows it. A runtime that cannot read the
    terminal time (the stand-in with WF_STANDIN_NO_TIME=1) leaves wf_now_us(): also monotonic, in
    microsecond steps; the run still couples and says which source it used."""
    env = env_with(WF_RUN_ID="tm" + os.urandom(5).hex(), WF_STANDIN_NO_TIME=no_time)
    res = run([mbox_standin / "wf_pl_sim", "--duration-ms", "300", "--quiet"], env=env, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    pl = result_line(res.stdout, "WF_RESULT")
    assert pl["status"] == "ok", pl
    sim = pl["sim"]
    assert sim["time_coupling"] == "host_terminal" and sim["time_source"] == source
    # read right after the load: the counter is behind the terminal time by less than 50 ms, never ahead
    assert 0 <= sim["time_offset_ns"] < 50_000_000


# ---- end to end on Verilator --------------------------------------------------------------------

def wf_cli(*args, timeout=1800):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "wf", *map(str, args)], capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=REPO)


def full_run(base: Path, mutate=None) -> tuple[subprocess.CompletedProcess, dict]:
    user = base / "user"
    shutil.copytree(MBOX / "user", user)
    out = base / "out"
    proc = wf_cli("generate", MBOX / "model.json", "--deployment", "host_full", "--out", out, "--user-dir", user,
                  "--backends", "native,fpga")
    assert proc.returncode == 0, proc.stderr
    if mutate is not None:
        mutate(out, user)
    proc = wf_cli("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    proc = wf_cli("test", out, "--strict", "--json")
    return proc, json.loads(proc.stdout)


@pytest.fixture(scope="module")
def mbox_run(tmp_path_factory):
    proc, report = full_run(tmp_path_factory.mktemp("mbox_run"))
    assert proc.returncode == 0, json.dumps(report)[:6000]
    return report


@needs_full_flow
def test_wf_test_strict_passes_with_no_heap_use(mbox_run):
    assert mbox_run["verdict"] == "PASS" and mbox_run["heap_violations"] == 0
    tests = mbox_run["component_tests"]
    assert tests["failed"] == 0 and tests["passed"] == 1 and tests["heap_violations"] == 0
    procs = mbox_run["system"]["run"]["processes"]
    assert set(procs) == {"apu_main", "pl_sim"}
    assert procs["pl_sim"]["execution"] == "verilated_process" and procs["pl_sim"]["result"]["heap_violations"] == 0


@needs_full_flow
def test_commands_and_replies_cross_the_mailbox(mbox_run):
    pl = mbox_run["system"]["run"]["processes"]["pl_sim"]["result"]
    conns = pl["connections"]
    echo, poke, reply = conns["c_ctl__echo"], conns["c_ctl__poke"], conns["c_ctl__echo_reply"]
    for c in (echo, poke, reply):
        assert c["via"] == "axi_lite_mailbox" and c["beats"] == 0 and c["abandoned"] == 0
    assert echo["delivered"] == 60 and poke["delivered"] == 3 and reply["delivered"] == 60
    assert echo["busy_retries"] > 0, "the core delays every command, so the bridge must have met a busy mailbox"
    assert echo["malformed"] == 0 and echo["seq_gaps"] == 0 and reply["errors"] == 0
    core = pl["instances"]["core"]["properties"]
    assert core["echoes"] == 60 and core["ticks_sent"] == 12
    assert pl["instances"]["core"]["status_register"] >> 16 == 0, "the core counted no malformed command"


@needs_full_flow
def test_pl_time_and_stamps(mbox_run):
    pl = mbox_run["system"]["run"]["processes"]["pl_sim"]["result"]
    assert pl["sim"]["time_coupling"] == "host_terminal"
    ticks = pl["connections"]["c_ticks"]
    assert ticks["stamps"] == 12 and ticks["stamp_errors"] == 0
    app = mbox_run["system"]["run"]["processes"]["apu_main"]["result"]["instances"]["app"]["properties"]
    assert app["done"] is True and app["errors"] == 0
    assert app["replies"] == 60 and app["ticks_seen"] == 12
    assert app["max_time_skew_us"] < 5_000_000


def _break_core_and_stamp(out: Path, user: Path) -> None:
    core = user / "EchoCore" / "EchoCore_core.sv"
    text = core.read_text()
    assert "rep_data_q  <= {time_ns," in text
    core.write_text(text.replace("rep_data_q  <= {time_ns,", "rep_data_q  <= {64'd1,"))
    stamp = out / "gen" / "fpga" / "rtl" / "lib" / "wf_axis_stamp.sv"
    text = stamp.read_text()
    assert "held_q ? stamp_q : time_ns" in text
    stamp.write_text(text.replace("held_q ? stamp_q : time_ns", "time_ns"))


@needs_full_flow
def test_a_wrong_pl_time_and_an_unheld_stamp_are_caught(tmp_path):
    proc, report = full_run(tmp_path, _break_core_and_stamp)
    assert proc.returncode != 0 and report["verdict"] != "PASS"
    procs = report["system"]["run"]["processes"]
    app = procs["apu_main"]["result"]["instances"]["app"]["properties"]
    assert app["errors"] >= 60, "every reply carries a PL time far from the host time"
    assert procs["pl_sim"]["result"]["connections"]["c_ticks"]["stamp_errors"] > 0
