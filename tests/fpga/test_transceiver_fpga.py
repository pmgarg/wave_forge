"""The FPGA implementation (fpga_sv) of the library Transceiver (package FPGA-XCVR, task 3).

library/user/Transceiver/Transceiver_core.sv is the transceiver of the C reference logic
(Transceiver_logic.h) in RTL. In examples/transceiver_loopback, deployment host_fpga puts it in the
FPGA domain: requests and replies through the AXI4-Lite command mailbox, samples, events, errors
and gain reports on AXI4-Stream with the PL time as TUSER stamp, the transceiver time from the PL
time counter.

  * generation of host_fpga: the mailbox operations, the time input and the stamped ports;
  * the core in the generated top: Verilator lint with every warning fatal, and the generated
    register testbench;
  * the differential testbench tests/fpga/xcvr: the RTL core and the C reference logic (in its
    generated unit-test harness) get the same random requests at the same times, and every output
    and counter must be identical, byte for byte; it also checks the requests that have no C
    equivalent (wrong lengths, unknown ops, packets of the wrong length) and the receive packets
    (rx_packets.set_length) against values it works out itself. A mutated core must fail;
  * end to end: `wf build --strict` and `wf test --strict` of host_fpga, with the example
    application's checks (bursts, late refusal, underflow, receive stamps, strobe, reset, time,
    receive packets).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fpga_support import HAVE_CMAKE, HAVE_VERILATOR, REPO, generate, ir_from, run

EXAMPLE = REPO / "examples" / "transceiver_loopback"
MODEL = EXAMPLE / "model.json"
CORE = REPO / "library" / "user" / "Transceiver" / "Transceiver_core.sv"
DIFF = Path(__file__).resolve().parent / "xcvr"
RUNTIME = REPO / "runtime"
RUNTIME_READY = (RUNTIME / "BUILD_READY").exists()
needs_verilator = pytest.mark.skipif(not HAVE_VERILATOR, reason="verilator is not installed")
needs_full_flow = pytest.mark.skipif(
    not (HAVE_VERILATOR and HAVE_CMAKE and RUNTIME_READY and shutil.which("ninja") and shutil.which("gcc")),
    reason="verilator, cmake, ninja, gcc and a ready runtime (runtime/BUILD_READY) are needed")

OPS = ["BURST_CREATE", "BURST_STOP", "TUNING_TUNE", "TUNING_LOCK_GAIN", "MGMT_RESET", "MGMT_SILENCE",
       "MGMT_STROBE", "TIME_CALL", "RX_PACKETS_SET_LENGTH"]
REPLIES = ["BURST_CREATE_REPLY", "BURST_STOP_REPLY", "TUNING_TUNE_REPLY", "TIME_CALL_REPLY",
           "RX_PACKETS_SET_LENGTH_REPLY"]
STAMPED = ["rx0", "events", "errors", "gain"]


def example_model() -> dict:
    return json.loads(MODEL.read_text(encoding="utf-8"))


def wf_cli(*args, timeout=1800):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-m", "wf", *map(str, args)], capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=REPO)


@pytest.fixture(scope="module")
def fpga_gen(tmp_path_factory):
    """host_fpga generated (FPGA backend) with the example's user files."""
    base = tmp_path_factory.mktemp("xcvr_fpga")
    user = base / "user"
    shutil.copytree(EXAMPLE / "user", user)
    ir = ir_from(example_model(), "host_fpga", base / "model")
    out = base / "out"
    generate(ir, out, user)
    return {"ir": ir, "out": out, "user": user, "fpga": out / "gen" / "fpga", "sim": out / "gen" / "fpga" / "sim"}


# ---- generation -------------------------------------------------------------------------------------

def test_the_library_entry_and_the_example_have_the_fpga_implementation():
    entry = json.loads((REPO / "library" / "components" / "transceiver.json").read_text(encoding="utf-8"))
    impl = next(i for i in entry["component"]["implementations"] if i["target_kind"] == "fpga")
    assert impl["id"] == "fpga_sv" and impl["language"] == "sv"
    assert impl["fpga_time"] == {"input": True, "stamp_ports": STAMPED}
    dep = next(d for d in example_model()["deployments"] if d["id"] == "host_fpga")
    placements = {p["instance"]: (p["domain"], p["implementation"]) for p in dep["placements"]}
    assert placements == {"xcvr": ("pl", "fpga_sv"), "app": ("apu", "linux_c")}
    lite = {b["connection"] for b in dep["bindings"] if b["transport"] == "axi_lite"}
    assert lite == {"c_burst", "c_tuning", "c_mgmt", "c_time", "c_rx_packets"}
    assert (EXAMPLE / "user" / "Transceiver" / "Transceiver_core.sv").read_bytes() == CORE.read_bytes()


def test_register_package_has_one_mailbox_op_per_request(fpga_gen):
    pkg = (fpga_gen["fpga"] / "rtl" / "Transceiver_regs_pkg.sv").read_text()
    ops = dict(re.findall(r"MBOX_OP_(\w+) = 8'd(\d+);", pkg))
    reps = dict(re.findall(r"MBOX_REP_(\w+) = 8'd(\d+);", pkg))
    assert ops == {name: str(i) for i, name in enumerate(OPS)}
    assert reps == {name: str(i) for i, name in enumerate(REPLIES)}
    # the largest request (XcvrTuneReq, 32 bytes) and reply (XcvrTuneAck, 34 bytes): 9 words
    assert re.search(r"MBOX_WORDS\s*=\s*9;", pkg)


def test_wrapper_stamps_every_stream_output_and_takes_the_pl_time(fpga_gen):
    wrapper = (fpga_gen["fpga"] / "rtl" / "Transceiver_wrapper.sv").read_text()
    for port in STAMPED:
        assert f"wf_axis_stamp u_stamp_m_{port} (" in wrapper, port
    assert "u_stamp_s_tx0" not in wrapper, "a provides port is not stamped"
    assert re.search(r"input\s+wire\s+logic\s+\[63:0\]\s+time_ns", wrapper)
    top = (fpga_gen["fpga"] / "rtl" / "TransceiverLoopback_pl_top.sv").read_text()
    assert "wf_axil_time_counter" in top


@needs_verilator
def test_core_lints_clean_in_the_generated_top(fpga_gen):
    proc = run(["make", "-C", fpga_gen["sim"], "lint"])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    assert "%Warning" not in proc.stdout + proc.stderr


@needs_verilator
def test_generated_register_testbench_passes(fpga_gen):
    proc = run(["make", "-C", fpga_gen["sim"], "test"], timeout=900)
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-4000:]
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("PASS tb_Transceiver"))
    assert "errors=0" in line and "registers=43" in line   # rx_packet_length is the 43rd


# ---- differential testbench: RTL against the C reference logic ------------------------------------

@pytest.fixture(scope="module")
def reference_build(tmp_path_factory):
    """The C reference logic built (host_linux, native backend): its harness and libraries."""
    base = tmp_path_factory.mktemp("xcvr_ref")
    user = base / "user"
    shutil.copytree(EXAMPLE / "user", user)
    out = base / "out"
    proc = wf_cli("generate", MODEL, "--deployment", "host_linux", "--out", out, "--user-dir", user,
                  "--backends", "native")
    assert proc.returncode == 0, proc.stderr
    proc = wf_cli("build", out, "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    return {"out": out, "user": user}


def build_differential(ref: dict, fpga: Path, core: Path, obj: Path) -> Path:
    nat, build = ref["out"], ref["out"] / "build"
    obj.mkdir(parents=True, exist_ok=True)
    inc = [f"-I{d}" for d in (DIFF, nat / "gen" / "tests" / "Transceiver", nat / "gen" / "components" / "Transceiver",
                              ref["user"] / "Transceiver", nat / "gen" / "common", RUNTIME / "include",
                              nat / "gen" / "tests")]
    for src, flags in ((DIFF / "xcvr_ref.c", ["-Wall", "-Wextra", "-Werror"]),
                       (nat / "gen" / "tests" / "Transceiver" / "Transceiver_harness.c", [])):
        proc = run(["gcc", "-std=c11", "-O1", *flags, *inc, "-c", src, "-o", obj / (src.stem + ".o")])
        assert proc.returncode == 0, proc.stderr[-4000:]
    osal = next(build.rglob("wf_osal_posix.c.o"))
    libs = [build / "libwf_component_Transceiver_linux_c.a", build / "libwf_gen_test.a",
            build / "libwf_gen_common.a", build / "wf_runtime" / "libwf_runtime.a", osal]
    # -Wno-UNUSEDPARAM: the generated register package also serves the wrapper, which is not built here.
    cmd = ["verilator", "--cc", "--exe", "--build", "-j", "2", "-Wall", "-Wno-UNUSEDPARAM", "--assert",
           "-CFLAGS", f"-O1 -std=c++17 -I{DIFF}", "-LDFLAGS", "-lrt -lpthread", "--Mdir", obj / "v",
           "--top-module", "Transceiver_core", "-y", fpga / "rtl" / "lib", "-y", core.parent,
           fpga / "rtl" / "Transceiver_regs_pkg.sv", core, DIFF / "tb_xcvr_diff.cpp",
           obj / "xcvr_ref.o", obj / "Transceiver_harness.o", *libs]
    proc = run(cmd, timeout=1200)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-6000:]
    return obj / "v" / "VTransceiver_core"


def diff_summary(stdout: str) -> dict:
    line = next(ln for ln in stdout.splitlines() if " tb_xcvr_diff: " in ln)
    verdict, _, rest = line.partition(" tb_xcvr_diff: ")
    return {"verdict": verdict, **{k: int(v) for k, v in (kv.split("=") for kv in rest.split())}}


@pytest.fixture(scope="module")
def differential_tb(reference_build, fpga_gen, tmp_path_factory):
    return build_differential(reference_build, fpga_gen["fpga"], CORE, tmp_path_factory.mktemp("xcvr_diff"))


@needs_full_flow
@pytest.mark.parametrize("seed,config", [(1, 0), (2, 0), (3, 1), (4, 1), (5, 1), (6, 1)])
def test_rtl_core_matches_the_c_reference_logic(differential_tb, seed, config):
    """config 0: the component defaults; config 1: random channel counts, lead time, loopback delay,
    reset and strobe timing, error policy and AGC settings per seed."""
    proc = run([differential_tb, f"seed={seed}", "steps=3000", f"config={config}"], timeout=900)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-6000:]
    s = diff_summary(proc.stdout)
    assert s["verdict"] == "PASS" and s["failures"] == 0
    assert s["steps"] >= 3000 and s["resets"] == 1 and s["stalls"] > 20
    assert s["replies"] > 1000 and s["events"] > 300 and s["errors"] > 1000 and s["gain"] > 20


@needs_full_flow
def test_differential_testbench_reaches_every_outcome(differential_tb):
    # seed 7: its random properties reach every outcome below (error 10 and 11 depend on them)
    proc = run([differential_tb, "seed=7", "steps=4000", "config=1", "-v"], timeout=900)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-6000:]
    hist = {}
    for name in ("error codes", "event kinds", "create status (negated)", "set_length", "rx0 packets"):
        line = next(ln for ln in proc.stdout.splitlines() if ln.strip().startswith(name + ":"))
        body = line.split(":", 1)[1]
        if name in ("set_length", "rx0 packets"):   # "label count" pairs
            words = body.split()
            hist[name] = {words[i]: int(words[i + 1]) for i in range(0, len(words), 2)}
            continue
        hist[name] = {int(k): int(v) for k, v in (kv.split(":") for kv in body.split())}
    # every error code the C model reports (7, unsupported, it never reports)
    assert all(hist["error codes"][c] > 0 for c in (1, 2, 3, 4, 5, 6, 8, 9, 10, 11)), hist["error codes"]
    assert all(hist["event kinds"][k] > 0 for k in range(1, 11)), hist["event kinds"]
    # create: ok, bad parameter, late, overlap, silenced, no room, busy
    assert all(hist["create status (negated)"][st] > 0 for st in (0, 1, 2, 3, 4, 7, 8)), hist
    # set_length: refused, short and long lengths in force; blocks split into several packets
    assert all(v > 0 for v in hist["set_length"].values()) and len(hist["set_length"]) == 4, hist["set_length"]
    assert hist["rx0 packets"]["earlier"] > 20 and hist["rx0 packets"]["last"] > 20, hist["rx0 packets"]


@needs_full_flow
def test_differential_testbench_catches_a_wrong_core(reference_build, fpga_gen, tmp_path):
    """The underflow error's detail off by one nanosecond: the comparison must fail."""
    text = CORE.read_text()
    old = "er_msg  <= mk_error(ER_UNDERFLOW, chm, hd_id, now_q, now_q - tx_air);"
    assert text.count(old) == 1
    core = tmp_path / "mut" / "Transceiver_core.sv"
    core.parent.mkdir()
    core.write_text(text.replace(old, old.replace("now_q - tx_air", "now_q - tx_air + 64'd1")))
    tb = build_differential(reference_build, fpga_gen["fpga"], core, tmp_path / "obj")
    proc = run([tb, "seed=1", "steps=3000", "config=0"], timeout=900)
    assert proc.returncode != 0
    assert diff_summary(proc.stdout)["verdict"] == "FAIL"
    assert "errors #" in proc.stderr and "differs" in proc.stderr


@needs_full_flow
def test_differential_testbench_catches_a_wrong_packet_stamp(reference_build, fpga_gen, tmp_path):
    """The stamp of a block's second and later packets one nanosecond late: the testbench must fail."""
    text = CORE.read_text()
    old = "h_base[eg_slot] + (h_rate[eg_slot] == 32'd0 ? 64'd0 : ed_q)"
    assert text.count(old) == 1
    core = tmp_path / "mut" / "Transceiver_core.sv"
    core.parent.mkdir()
    core.write_text(text.replace(old, old.replace("ed_q)", "ed_q + 64'd1)")))
    tb = build_differential(reference_build, fpga_gen["fpga"], core, tmp_path / "obj")
    proc = run([tb, "seed=1", "steps=3000", "config=0"], timeout=900)
    assert proc.returncode != 0
    assert diff_summary(proc.stdout)["verdict"] == "FAIL"
    assert "packets of 100 from a block of 256: packet 1" in proc.stderr


# ---- end to end: wf build --strict / wf test --strict of host_fpga ---------------------------------

@pytest.fixture(scope="module")
def host_fpga_report(tmp_path_factory):
    base = tmp_path_factory.mktemp("xcvr_host_fpga")
    user = base / "user"
    shutil.copytree(EXAMPLE / "user", user)
    out = base / "out"
    proc = wf_cli("generate", MODEL, "--deployment", "host_fpga", "--out", out, "--user-dir", user,
                  "--backends", "native,fpga")
    assert proc.returncode == 0, proc.stderr
    proc = wf_cli("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, proc.stderr[-6000:]
    proc = wf_cli("test", out, "--strict", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, json.dumps(report)[:6000]
    return report


@needs_full_flow
def test_host_fpga_passes_strict_with_no_heap_use(host_fpga_report):
    report = host_fpga_report
    assert report["verdict"] == "PASS" and report["heap_violations"] == 0
    tests = report["component_tests"]
    assert tests["failed"] == 0 and tests["passed"] == 1 and tests["heap_violations"] == 0   # the application
    procs = report["system"]["run"]["processes"]
    assert set(procs) == {"apu_main", "pl_sim"}
    assert procs["pl_sim"]["execution"] == "verilated_process" and procs["pl_sim"]["result"]["heap_violations"] == 0
    assert procs["apu_main"]["result"]["heap_violations"] == 0


@needs_full_flow
def test_requests_and_replies_cross_the_mailbox(host_fpga_report):
    procs = host_fpga_report["system"]["run"]["processes"]
    pl = procs["pl_sim"]["result"]["connections"]
    apu = procs["apu_main"]["result"]["connections"]
    for conn in ("c_burst__create", "c_burst__stop", "c_tuning__tune", "c_tuning__lock_gain", "c_mgmt__reset",
                 "c_mgmt__silence", "c_mgmt__strobe", "c_time__call", "c_rx_packets__set_length"):
        c = pl[conn]
        assert c["via"] == "axi_lite_mailbox" and c["beats"] == 0, conn
        assert c["delivered"] == apu[conn]["sent"] > 0 and c["malformed"] == 0 and c["abandoned"] == 0, conn
    for conn in ("c_burst__create_reply", "c_burst__stop_reply", "c_tuning__tune_reply", "c_time__call_reply",
                 "c_rx_packets__set_length_reply"):
        c = pl[conn]
        assert c["via"] == "axi_lite_mailbox" and c["errors"] == 0, conn
        assert c["delivered"] == apu[conn]["delivered"] > 0, conn
    status = procs["pl_sim"]["result"]["instances"]["xcvr"]["status_register"]
    assert status >> 16 == 0, "the core counted no malformed command"


@needs_full_flow
def test_streams_carry_pl_time_stamps(host_fpga_report):
    pl = host_fpga_report["system"]["run"]["processes"]["pl_sim"]["result"]
    assert pl["sim"]["time_coupling"] == "host_terminal"
    for port in STAMPED:
        c = pl["connections"][f"c_{port}"]
        assert c["sent"] == c["delivered"] == c["stamps"] > 0 and c["stamp_errors"] == 0, port
    tx0 = pl["connections"]["c_tx0"]
    assert tx0["received"] == tx0["delivered"] > 0 and tx0["beats"] == 263 * tx0["received"]


@needs_full_flow
def test_application_checks_pass_on_the_fpga_transceiver(host_fpga_report):
    procs = host_fpga_report["system"]["run"]["processes"]
    app = procs["apu_main"]["result"]["instances"]["app"]["properties"]
    xcvr = procs["pl_sim"]["result"]["instances"]["xcvr"]["properties"]
    assert app["done"] is True
    assert app["accepted"] == app["bursts"], "every absolute burst is accepted"
    assert app["refused_late"] == 1 and xcvr["late_requests"] == 1, "the request in the past is refused as late"
    assert app["underflows_seen"] >= 1 and xcvr["tx_underflows"] >= 1, "the late block is an underflow"
    assert app["stamp_errors"] == 0, "every receive stamp is planned start + index / rate + loopback delay"
    assert app["rx_blocks"] >= 2 * (app["bursts"] + 1) and xcvr["rx_overflows"] == 0
    assert app["strobed_ok"] is True and xcvr["strobes"] == 1 and xcvr["strobe_timeouts"] == 0
    assert app["state_events_seen"] > 0 and xcvr["policy_actions"] == 0 and xcvr["agc_changes"] == 0
    assert xcvr["tx_state"] == 0 and xcvr["rx_state"] == 0 and xcvr["channel_states"] == 0, "all idle at the end"
    assert xcvr["time_coupling"] == 2 and xcvr["tx_blocks"] >= xcvr["rx_blocks"] == app["rx_blocks"]
    # receive packets: set_length(100) accepted, 0 refused, then a block of 256 comes back as 100 + 100 + 56
    assert app["packets_ok"] is True and xcvr["rx_packet_length"] == 100
    assert app["rx_packets"] == app["rx_blocks"] + 4, "two blocks of three packets, the others whole"
