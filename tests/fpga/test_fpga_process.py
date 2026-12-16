"""FPGA backend, milestone 2: the Verilated FPGA process and its bridge to the CPU side.

Two builds of tests/fpga/twoproc:
  * with the test stand-in for the runtime (always, when verilator and cmake exist), and
  * with the real runtime library, when runtime/BUILD_READY says it is usable.
In both, cpu_side plays the software end of the two connections of the reference waveform and
wf_pl_sim (generated) runs the Verilated PhyLoopback.
"""
from __future__ import annotations

import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from fpga_support import (HAVE_CMAKE, HAVE_VERILATOR, REF_MODEL, REPO, build_twoproc, env_with, generate, ir_from, needs_cmake,
                          result_line, run, synthetic_model)

pytestmark = needs_cmake

RUNTIME_READY = (REPO / "runtime" / "BUILD_READY").exists()


def burst_args(ir: dict, count: int) -> list[str]:
    burst = next(m for m in ir["messages"] if m["id"] == "Burst")
    depth = {c["id"]: c["queue_depth"] for c in ir["connections"]}
    return [ir["model_id"], "c_mac_phy", "c_phy_mac", str(burst["type_hash32"]), str(burst["max_wire_bytes"]),
            f"{depth['c_mac_phy']}:{depth['c_phy_mac']}", str(count)]


def run_pair(build, ir, count, mode=None, pl_args=(), cpu_delay_s=0.0, cpu_args=None):
    """Start wf_pl_sim, run cpu_side against it, stop wf_pl_sim with SIGTERM. Returns both results."""
    run_id = "t" + uuid.uuid4().hex[:12]
    env = env_with(WF_RUN_ID=run_id)
    pl = subprocess.Popen([str(build / "wf_pl_sim"), *pl_args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        time.sleep(cpu_delay_s)
        cpu = run([build / "cpu_side", *(cpu_args or burst_args(ir, count)), *([mode] if mode else [])], timeout=120, env=env)
        time.sleep(0.2)
        assert pl.poll() is None, f"wf_pl_sim exited early with {pl.returncode}: {pl.stderr.read()}"
        pl.send_signal(signal.SIGTERM)
        out, err = pl.communicate(timeout=30)
    finally:
        if pl.poll() is None:
            pl.kill()
            pl.communicate()
    return {"cpu": cpu, "cpu_result": result_line(cpu.stdout, "CPU_RESULT"), "pl_rc": pl.returncode, "pl_out": out,
            "pl_err": err, "pl_result": result_line(out, "WF_RESULT"), "run_id": run_id}


def check_clean_round_trip(res, count):
    cpu, pl = res["cpu_result"], res["pl_result"]
    assert res["cpu"].returncode == 0 and cpu["status"] == "ok", res["cpu"].stdout + res["pl_err"]
    assert cpu["sent"] == count and cpu["received"] == count and cpu["mismatches"] == 0 and cpu["header_errors"] == 0
    assert res["pl_rc"] == 0 and pl["status"] == "ok", res["pl_out"] + res["pl_err"]
    assert pl["process"] == "pl_sim" and pl["run_id"] == res["run_id"]
    assert pl["model"] == "RefWaveform" and pl["deployment"] == "host_full"
    assert pl["heap_violations"] == 0
    rx, tx = pl["connections"]["c_mac_phy"], pl["connections"]["c_phy_mac"]
    assert rx["role"] == "rx" and rx["received"] == count and rx["delivered"] == count
    assert rx["link"] == "up" and tx["link"] == "up"
    assert rx["malformed"] == 0 and rx["version_mismatch"] == 0 and rx["seq_gaps"] == 0 and rx["dropped"] == 0
    assert tx["role"] == "tx" and tx["sent"] == count and tx["dropped"] == 0 and tx["errors"] == 0 and tx["unsent"] == 0
    for key in ("sent", "delivered", "full", "dropped", "unsent", "partial", "abandoned"):
        assert key in tx
    assert "deadline_miss" not in tx            # counted by the receiving process, not as a constant 0 here
    for key in ("delivered", "dropped", "deadline_miss", "undelivered", "ring_left", "abandoned"):
        assert key in rx
    # Reconciled at stop: nothing taken on was left behind.
    assert rx["abandoned"] == 0 and tx["abandoned"] == 0 and pl["sim"]["abandoned"] == 0
    phy = pl["instances"]["phy"]
    assert phy["component"] == "PhyLoopback" and phy["state"] == "RELEASED"
    assert phy["properties"] == {"gain": 1, "loop_count": count}        # model value written, status read back
    assert pl["sim"]["protocol_errors"] == 0 and pl["sim"]["cycles"] > count
    assert len([ln for ln in res["pl_out"].splitlines() if ln.startswith("WF_RESULT ")]) == 1


# ---------------------------------------------------------------------------- stand-in runtime
@pytest.fixture(scope="session")
def standin_build(host_full, tmp_path_factory):
    if not (HAVE_VERILATOR and HAVE_CMAKE):
        pytest.skip("verilator and cmake are both needed")
    build = tmp_path_factory.mktemp("twoproc_standin")
    proc = build_twoproc(host_full["out"], host_full["user"], build, standin=True)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-6000:]
    assert (build / "wf_pl_sim").is_file() and (build / "cpu_side").is_file()
    return build


def test_cmake_defines_the_process_target_and_enables_cxx_itself(host_full, standin_build):
    cmake = (host_full["sim"] / "CMakeLists.txt").read_text()
    assert "add_executable(wf_pl_sim " in cmake and "enable_language(CXX)" in cmake
    assert "target_link_libraries(wf_pl_sim PRIVATE wf_runtime)" in cmake
    assert "TOP_MODULE RefWaveform_pl_top" in cmake
    # The test project is C only; the executable sits next to the other process executables.
    assert "LANGUAGES C)" in (REPO / "tests" / "fpga" / "twoproc" / "CMakeLists.txt").read_text()
    assert os.access(standin_build / "wf_pl_sim", os.X_OK)


def test_bridge_round_trip_1000_bursts_standin(host_full, standin_build):
    res = run_pair(standin_build, host_full["ir"], 1000)
    check_clean_round_trip(res, 1000)


def test_bridge_backpressure_when_the_return_ring_is_full_standin(host_full, standin_build):
    """The CPU side stops reading: the return ring fills, TREADY drops, nothing is lost."""
    res = run_pair(standin_build, host_full["ir"], 600, mode="slowrx")
    check_clean_round_trip(res, 600)
    assert res["cpu_result"]["slow_rx"] is True
    assert res["pl_result"]["connections"]["c_phy_mac"]["full"] > 0, "the return ring never filled: backpressure was not exercised"
    assert res["cpu_result"]["full"] > 0, "the forward ring never filled although the FPGA was stalled"


def test_bridge_counts_and_drops_bad_frames_standin(host_full, standin_build):
    res = run_pair(standin_build, host_full["ir"], 50, mode="bad")
    assert res["cpu"].returncode == 0 and res["cpu_result"]["received"] == 50
    pl = res["pl_result"]
    assert res["pl_rc"] == 1 and pl["status"] == "failed" and pl["failed_step"] == "link"
    rx = pl["connections"]["c_mac_phy"]
    assert rx["received"] == 52 and rx["delivered"] == 50
    assert rx["version_mismatch"] == 1 and rx["malformed"] == 1 and rx["dropped"] == 2
    assert pl["connections"]["c_phy_mac"]["sent"] == 50
    assert pl["instances"]["phy"]["properties"]["loop_count"] == 50


def test_frames_abandoned_at_stop_are_reconciled_and_not_ok_standin(host_full, standin_build):
    """Review 05 F-03: SIGTERM while frames are stranded (the CPU side stopped reading the return
    ring) must not end "ok". Every frame is accounted for: read or left in the ring, accepted by the
    RTL or not, sent or still pending, and the result is failed at step "stop"."""
    run_id = "a" + uuid.uuid4().hex[:12]
    env = env_with(WF_RUN_ID=run_id)
    pl = subprocess.Popen([str(standin_build / "wf_pl_sim")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    cpu = None
    try:
        cpu = subprocess.Popen([str(standin_build / "cpu_side"), *burst_args(host_full["ir"], 200), "noread"],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        time.sleep(1.5)            # the CPU side has filled both rings and stopped sending; it keeps them open
        assert pl.poll() is None and cpu.poll() is None
        pl.send_signal(signal.SIGTERM)
        out, err = pl.communicate(timeout=30)
        cpu_out, _ = cpu.communicate(timeout=30)
    finally:
        for proc in (pl, cpu):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.communicate()
    sent = result_line(cpu_out, "CPU_RESULT")["sent"]
    res = result_line(out, "WF_RESULT")
    rx, tx = res["connections"]["c_mac_phy"], res["connections"]["c_phy_mac"]
    assert pl.returncode == 1 and res["status"] == "failed" and res["failed_step"] == "stop", out + err
    assert "abandoned at stop" in res["error"] and "c_mac_phy" in res["error"] and "c_phy_mac" in res["error"]
    # Reconciliation of the forward link: what the CPU sent was read or left in the ring; what was
    # read was accepted by the RTL or is counted as undelivered.
    assert rx["received"] + rx["ring_left"] == sent
    assert rx["received"] == rx["delivered"] + rx["undelivered"] + rx["dropped"]
    assert rx["ring_left"] > 0 and rx["abandoned"] == rx["ring_left"] + rx["undelivered"]
    # Return link: the ring is full (nobody reads it), one framed packet waits for room.
    assert tx["sent"] == 32 and tx["unsent"] == 1 and tx["abandoned"] == tx["unsent"] + tx["partial"]
    loop_count = res["instances"]["phy"]["properties"]["loop_count"]
    assert tx["sent"] + tx["unsent"] <= loop_count <= tx["sent"] + tx["unsent"] + 1    # one more may sit in the output slice
    assert res["sim"]["abandoned"] == rx["abandoned"] + tx["abandoned"] > 0


def test_two_runs_in_parallel_do_not_collide_standin(host_full, standin_build):
    """WF_RUN_ID is part of every endpoint name."""
    ids = ["p" + uuid.uuid4().hex[:10] for _ in range(2)]
    pls = [subprocess.Popen([str(standin_build / "wf_pl_sim"), "--quiet"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=env_with(WF_RUN_ID=i)) for i in ids]
    try:
        cpus = [subprocess.Popen([str(standin_build / "cpu_side"), *burst_args(host_full["ir"], 300)], stdout=subprocess.PIPE,
                                 text=True, env=env_with(WF_RUN_ID=i)) for i in ids]
        outs = [c.communicate(timeout=120)[0] for c in cpus]
        time.sleep(0.2)
        for p in pls:
            p.send_signal(signal.SIGTERM)
        results = [p.communicate(timeout=30)[0] for p in pls]
    finally:
        for p in pls:
            if p.poll() is None:
                p.kill()
    for out, cpu, pl_out, run_id in zip(outs, cpus, results, ids):
        assert cpu.returncode == 0 and result_line(out, "CPU_RESULT")["received"] == 300
        pl = result_line(pl_out, "WF_RESULT")
        assert pl["status"] == "ok" and pl["run_id"] == run_id
        assert pl["connections"]["c_phy_mac"]["sent"] == 300


def test_process_contract_duration_idle_and_overrides_standin(host_full, standin_build):
    """--duration-ms ends the run, an idle process does not spin, --set overrides a read-write property."""
    env = env_with(WF_RUN_ID="d" + uuid.uuid4().hex[:10])
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    t0 = time.monotonic()
    proc = run([standin_build / "wf_pl_sim", "--duration-ms", "2000", "--quiet", "--set", "phy.gain=77",
                "--set", "app.total_pdus=5"], env=env, timeout=60)
    wall = time.monotonic() - t0
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stderr == "", "--quiet must silence the diagnostics"
    pl = result_line(proc.stdout, "WF_RESULT")
    assert pl["status"] == "ok" and 1.9 <= wall < 6.0
    assert pl["instances"]["phy"]["properties"] == {"gain": 77, "loop_count": 0}    # app.* belongs to another process
    assert pl["sim"]["idle_sleeps"] > 100
    assert cpu < 0.5 * wall, f"idle FPGA process used {cpu:.2f}s CPU in {wall:.2f}s"
    # A read-only property, a bad value and an unknown property are configuration errors.
    for spec in ("phy.loop_count=3", "phy.gain=-1", "phy.gain=4294967296", "phy.nothing=1", "phy.gain"):
        bad = run([standin_build / "wf_pl_sim", "--duration-ms", "50", "--quiet", "--set", spec], env=env, timeout=60)
        res = result_line(bad.stdout, "WF_RESULT")
        assert bad.returncode == 1 and res["status"] == "failed" and res["failed_step"] == "configure", spec
    # Unknown arguments fail fast, still with one result line.
    bogus = run([standin_build / "wf_pl_sim", "--bogus"], env=env, timeout=60)
    assert bogus.returncode == 1 and result_line(bogus.stdout, "WF_RESULT")["failed_step"] == "arguments"


def test_sigterm_without_traffic_gives_a_clean_result_standin(standin_build):
    env = env_with(WF_RUN_ID="s" + uuid.uuid4().hex[:10])
    pl = subprocess.Popen([str(standin_build / "wf_pl_sim")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        time.sleep(0.5)
        assert pl.poll() is None
        pl.send_signal(signal.SIGTERM)
        out, err = pl.communicate(timeout=30)
    finally:
        if pl.poll() is None:
            pl.kill()
    res = result_line(out, "WF_RESULT")
    assert pl.returncode == 0 and res["status"] == "ok"
    assert res["connections"]["c_mac_phy"]["received"] == 0 and res["connections"]["c_phy_mac"]["sent"] == 0
    assert "Verilated RefWaveform_pl_top" in err


def test_synthetic_model_process_configures_every_property_type_standin(tmp_path):
    """Three instances, every property type: values go through the RTL registers and come back in the result.
    A test core drives the read-only properties, including a moving 64-bit value whose two halves must
    be read consistently (LO read captures HI)."""
    ir = ir_from(synthetic_model(), "sim", tmp_path / "model")
    out, user = tmp_path / "out", tmp_path / "user"
    generate(ir, out, user)
    core = user / "Framer" / "Framer_core.sv"
    text = core.read_text()
    replacements = {
        "    assign status = 32'd0;": "    logic [31:0] ticks_q;\n"
                                      "    always_ff @(posedge clk) ticks_q <= !rst_n ? 32'd0 : ticks_q + 32'd1;\n"
                                      "    assign status = 32'hCAFE0001;",
        "    assign prop_samples = '0;": "    assign prop_samples = {ticks_q, ticks_q};   // both halves always equal",
        "    assign prop_peak = '0;": "    assign prop_peak = -32'sd7;",
        "    assign prop_locked = '0;": "    assign prop_locked = 1'b1;",
        "    assign prop_errors = '0;": "    assign prop_errors = 16'hBEEF;",
        "&{1'b0, clk, rst_n, enable,": "&{1'b0, enable,",
    }
    for old, new in replacements.items():
        assert old in text, old
        text = text.replace(old, new)
    core.write_text(text)
    build = tmp_path / "build"
    proc = build_twoproc(out, user, build, standin=True)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-6000:]
    env = env_with(WF_RUN_ID="y" + uuid.uuid4().hex[:10])
    res = run([build / "wf_pl_sim", "--duration-ms", "300", "--quiet", "--set", "fr.bias=-123456789012", "--set", "fr.invert=false",
               "--set", "fr.ratio=0.5", "--set", "fr.width=0xFFFF"], env=env, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    pl = result_line(res.stdout, "WF_RESULT")
    assert pl["status"] == "ok" and set(pl["instances"]) == {"fr", "mx1", "mx2"}
    props = pl["instances"]["fr"]["properties"]
    assert props["level"] == 200 and props["offset"] == -5 and props["invert"] is False
    assert props["scale"] == 0.25 and props["epoch"] == 0x123456789ABCDEF0 and props["ratio"] == 0.5
    assert props["bias"] == -123456789012 and props["width"] == 65535
    assert props["peak"] == -7 and props["locked"] is True and props["errors"] == 0xBEEF
    assert props["samples"] > 0 and (props["samples"] >> 32) == (props["samples"] & 0xFFFFFFFF), hex(props["samples"])
    assert pl["instances"]["fr"]["status_register"] == 0xCAFE0001
    assert pl["instances"]["mx1"]["properties"] == {} and pl["instances"]["mx2"]["state"] == "RELEASED"
    assert set(pl["connections"]) == {"c_in", "c_out"}                # FPGA-to-FPGA links are not bridged
    assert pl["connections"]["c_in"]["role"] == "rx" and pl["connections"]["c_out"]["role"] == "tx"


# ---------------------------------------------------------------------------- real runtime
@pytest.fixture(scope="session")
def runtime_build(host_full, tmp_path_factory):
    if not RUNTIME_READY:
        pytest.skip("runtime/BUILD_READY does not exist: the runtime library is not ready; "
                    "the bridge was tested with the stand-in only")
    if not (HAVE_VERILATOR and HAVE_CMAKE):
        pytest.skip("verilator and cmake are both needed")
    build = tmp_path_factory.mktemp("twoproc_runtime")
    proc = build_twoproc(host_full["out"], host_full["user"], build, standin=False)
    assert proc.returncode == 0, proc.stdout[-6000:] + proc.stderr[-6000:]
    return build


def test_bridge_round_trip_1000_bursts_real_runtime(host_full, runtime_build):
    res = run_pair(runtime_build, host_full["ir"], 1000)
    check_clean_round_trip(res, 1000)


def test_bridge_backpressure_real_runtime(host_full, runtime_build):
    res = run_pair(runtime_build, host_full["ir"], 600, mode="slowrx")
    check_clean_round_trip(res, 600)
    assert res["pl_result"]["connections"]["c_phy_mac"]["full"] > 0


def test_bridge_bad_frames_real_runtime(host_full, runtime_build):
    res = run_pair(runtime_build, host_full["ir"], 50, mode="bad")
    pl = res["pl_result"]
    assert pl["status"] == "failed" and pl["connections"]["c_mac_phy"]["delivered"] == 50
    assert pl["connections"]["c_mac_phy"]["version_mismatch"] == 1 and pl["connections"]["c_mac_phy"]["malformed"] == 1


def test_peer_that_starts_late_is_picked_up_real_runtime(host_full, runtime_build):
    """wf_pl_sim is already idle (sleeping between clock bursts) when the software side creates its ring."""
    res = run_pair(runtime_build, host_full["ir"], 200, cpu_delay_s=1.0)
    check_clean_round_trip(res, 200)
    assert res["pl_result"]["sim"]["idle_sleeps"] > 0


def test_fpga_process_started_second_real_runtime(host_full, runtime_build):
    """The other start order: the software side is up first and waits for the FPGA process."""
    run_id = "t" + uuid.uuid4().hex[:12]
    env = env_with(WF_RUN_ID=run_id)
    cpu = subprocess.Popen([str(runtime_build / "cpu_side"), *burst_args(host_full["ir"], 200)], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, env=env)
    time.sleep(0.5)
    pl = subprocess.Popen([str(runtime_build / "wf_pl_sim")], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        cpu_out, _ = cpu.communicate(timeout=120)
        time.sleep(0.2)
        pl.send_signal(signal.SIGTERM)
        pl_out, pl_err = pl.communicate(timeout=30)
    finally:
        for proc in (cpu, pl):
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    cpu_result, pl_result = result_line(cpu_out, "CPU_RESULT"), result_line(pl_out, "WF_RESULT")
    assert cpu.returncode == 0 and cpu_result["status"] == "ok" and cpu_result["received"] == 200, cpu_out + pl_err
    assert pl.returncode == 0 and pl_result["status"] == "ok", pl_out + pl_err
    assert pl_result["instances"]["phy"]["properties"]["loop_count"] == 200


def test_ring_made_with_another_geometry_is_reported_real_runtime(host_full, runtime_build):
    """A software side generated from another model (here: other queue depths) must not be talked to."""
    args = burst_args(host_full["ir"], 10)
    args[5] = "4:8"
    assert args[5] != burst_args(host_full["ir"], 10)[5]
    res = run_pair(runtime_build, host_full["ir"], 10, cpu_args=args)
    assert res["cpu"].returncode == 1 and res["cpu_result"]["geometry_mismatch"] is True
    pl = res["pl_result"]
    assert res["pl_rc"] == 1 and pl["status"] == "failed" and pl["failed_step"] == "link"
    assert pl["connections"]["c_mac_phy"]["link"] == "mismatch" and pl["connections"]["c_mac_phy"]["received"] == 0
    assert "does not match" in res["pl_err"]


def test_no_shared_memory_object_is_left_behind_real_runtime(host_full, runtime_build):
    res = run_pair(runtime_build, host_full["ir"], 20)
    check_clean_round_trip(res, 20)
    shm = Path("/dev/shm")
    if not shm.is_dir():
        pytest.skip("/dev/shm is not visible here")
    assert [p.name for p in shm.iterdir() if res["run_id"] in p.name] == []


# ---------------------------------------------------------------------------- whole waveform
def test_reference_waveform_runs_end_to_end_with_the_verilated_fpga(tmp_path):
    """`wf generate`, `wf build`, `wf run` of the reference waveform in host_full: Linux process,
    RTOS-domain process and the Verilated FPGA process exchange every PDU. This also exercises the
    native generator, the build driver and the runtime, which other packages own."""
    if not RUNTIME_READY:
        pytest.skip("runtime/BUILD_READY does not exist: the runtime library is not ready")
    if not (HAVE_VERILATOR and HAVE_CMAKE and shutil.which("ninja")):
        pytest.skip("verilator, cmake and ninja are needed")
    user = tmp_path / "user"
    shutil.copytree(REF_MODEL.parent / "user", user)       # never generate into the example itself
    out = tmp_path / "out"
    wf = [sys.executable, "-m", "wf"]
    env = env_with(PYTHONPATH=os.pathsep.join(filter(None, [str(REPO / "host"), os.environ.get("PYTHONPATH", "")])))
    gen = run([*wf, "generate", REF_MODEL, "--deployment", "host_full", "--out", out, "--user-dir", user], env=env, cwd=REPO)
    assert gen.returncode == 0, gen.stdout + gen.stderr
    build = run([*wf, "build", out], env=env, cwd=REPO, timeout=1200)
    assert build.returncode == 0, build.stdout[-6000:] + build.stderr[-6000:]
    assert (out / "build" / "wf_pl_sim").is_file()
    # (wf_pl_sim itself takes --set for its instances, see the stand-in tests; `wf run` does not
    # pass overrides for FPGA instances, so the register keeps the value from the model here.)
    res = run([*wf, "run", out, "--set", "app.total_pdus=300", "--json"], env=env, cwd=REPO, timeout=300)
    assert res.returncode == 0, res.stdout[-6000:] + res.stderr[-6000:]
    report = json.loads(res.stdout)
    assert report["ok"] is True
    pl = report["processes"]["pl_sim"]
    assert pl["ok"] and pl["exit_code"] == 0 and pl["result"]["status"] == "ok"
    assert pl["result"]["instances"]["phy"]["properties"] == {"gain": 1, "loop_count": 300}
    assert pl["result"]["sim"]["protocol_errors"] == 0
    conns = pl["result"]["connections"]
    assert conns["c_mac_phy"]["link"] == "up" and conns["c_mac_phy"]["delivered"] == 300 and conns["c_mac_phy"]["seq_gaps"] == 0
    assert conns["c_phy_mac"]["link"] == "up" and conns["c_phy_mac"]["sent"] == 300 and conns["c_phy_mac"]["unsent"] == 0
    summary = report["summary"]
    assert summary["instances"]["app"]["properties"]["pdus_ok"] == 300      # every PDU came back through the FPGA
    # Review 05 F-03: wf run reports what the FPGA bridge abandoned at stop; an orderly stop leaves nothing.
    assert summary["abandoned_at_stop"] == 0
    for cid in ("c_mac_phy", "c_phy_mac"):
        assert summary["connections"][cid]["sent"] == 300 and summary["connections"][cid]["delivered"] == 300
        assert summary["connections"][cid]["dropped"] == 0 and summary["connections"][cid]["abandoned"] == 0
