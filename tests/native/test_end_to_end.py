"""Generate, build, run and test real deployments on this machine.

These tests link the runtime library, so they skip (with the reason) until the runtime
package has put its marker at runtime/BUILD_READY, and the FreeRTOS-simulator ones until
runtime/FREERTOS_READY. Host simulation proves function, not timing: nothing here
asserts on deadline misses.
"""
from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from native_support import (REF_MODEL, REF_USER, RELAY_MODEL, RELAY_USER, RUNTIME, generate, need_freertos, need_runtime,
                            need_tools, run_json, tree_digest, wf)


def prepare(tmp: Path, model: Path, deployment: str, user_src: Path | None, strict: bool = True,
            backends: str = "native") -> tuple[Path, Path]:
    """Generate into tmp and build. Returns (output directory, user directory)."""
    out, user = tmp / deployment / "out", tmp / "user"
    if user_src is not None and not user.exists():
        shutil.copytree(user_src, user)
    generate(model, deployment, out, user, backends=backends)
    proc = wf("build", out, *(["--strict"] if strict else []))
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    return out, user


def assert_clean_run(report: dict, strict: bool = True) -> None:
    assert report["ok"], json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    assert not report["timed_out"]
    summary = report["summary"]
    assert summary["heap_violations"] == (0 if strict else None), "without the heap guard nothing is measured"
    assert summary["heap_guard"] is strict
    assert summary["dropped"] == 0
    for pid, proc in report["processes"].items():
        assert proc["ok"] and proc["exit_code"] == 0, f"process {pid}: {proc['problem']}"
        assert proc["result"]["status"] == "ok"
        assert proc["result"]["heap_violations"] == (0 if strict else None)
        if strict:
            assert proc["result"]["heap_guard"] is True
    for cid, conn in summary["connections"].items():
        assert conn["dropped"] == 0 and conn["full"] == 0, f"connection {cid}: {conn}"
        assert conn["sent"] == conn["delivered"], f"connection {cid}: sent {conn['sent']}, delivered {conn['delivered']}"
    for iid, inst in summary["instances"].items():
        assert inst["state"] == "RELEASED", f"instance {iid} ended in state {inst['state']}"
    assert report["leftover_shm_removed"] == [], "a process left shared memory objects behind"


def props(report: dict, instance: str) -> dict:
    return report["summary"]["instances"][instance]["properties"]


# --------------------------------------------------------------------------- reference waveform, host_linux

@pytest.fixture(scope="module")
def ref_linux(tmp_path_factory):
    need_runtime()
    tmp = tmp_path_factory.mktemp("ref")
    out, user = prepare(tmp, REF_MODEL, "host_linux", REF_USER)
    return {"tmp": tmp, "out": out, "user": user, "user_digest": tree_digest(user)}


def test_host_linux_strict_build_products(ref_linux):
    out = ref_linux["out"]
    state = json.loads((out / "build" / "wf-build.json").read_text())
    assert state["strict"] is True and state["exit_code"] == 0
    assert [u["status"] for u in state["units"]] == ["built"]
    exe = out / "build" / "wf_apu_main"
    assert exe.is_file()
    log = (out / "build" / "wf-build-host.log").read_text()
    assert "warning:" not in log, "the strict build must be warning free:\n" + "\n".join(
        line for line in log.splitlines() if "warning:" in line)


def test_executable_does_not_contain_build_machine_paths(ref_linux):
    """Review 04 m12: the generated CMake maps the build, gen, runtime and user directories
    (-ffile-prefix-map), so neither __FILE__ nor the debug information carries absolute paths."""
    need_tools("strings")
    exe = ref_linux["out"] / "build" / "wf_apu_main"
    text = subprocess.run(["strings", "-a", str(exe)], capture_output=True, text=True, check=True).stdout
    for path in {ref_linux["tmp"].resolve(), ref_linux["out"].resolve(), RUNTIME.parent.resolve(),
                 ref_linux["tmp"], RUNTIME.parent}:
        hits = [line for line in text.splitlines() if str(path) in line]
        assert not hits, f"{exe.name} contains {path}: {hits[:5]}"
    assert "wf_runtime/" in text, "the runtime's source names are expected under their mapped prefix"


def test_host_linux_run_returns_every_pdu(ref_linux):
    code, report = run_json(ref_linux["out"])
    assert code == 0
    assert_clean_run(report)
    app = props(report, "app")
    assert app["total_pdus"] == 2000
    assert app["pdus_ok"] == app["total_pdus"]
    assert props(report, "phy")["loop_count"] == app["total_pdus"]
    assert set(report["summary"]["connections"]) == {"c_app_mac", "c_mac_phy", "c_phy_mac", "c_mac_app"}
    for conn in report["summary"]["connections"].values():
        assert conn["sent"] == conn["delivered"] == app["total_pdus"]
    # Exactly one WF_RESULT line per process, and it is the last line of stdout.
    stdout = Path(report["processes"]["apu_main"]["stdout_file"]).read_text().splitlines()
    assert sum(line.startswith("WF_RESULT ") for line in stdout) == 1
    assert stdout[-1].startswith("WF_RESULT ")
    assert json.loads(stdout[-1][len("WF_RESULT "):])["process"] == "apu_main"
    saved = json.loads((ref_linux["out"] / "run" / report["run_id"] / "report.json").read_text())
    assert saved["summary"] == report["summary"]
    # Requested against effective scheduling is reported per context (it depends on the host what was applied).
    assert len(report["summary"]["contexts"]) == 4
    for name, ctx in report["summary"]["contexts"].items():
        assert ctx["sched"].startswith(name.split(":", 1)[1] + ": requested "), ctx
        assert isinstance(ctx["sched_as_requested"], bool)


def test_host_linux_property_overrides(ref_linux):
    code, report = run_json(ref_linux["out"], "--set", "app.total_pdus=300", "--set", "app.payload_len=200",
                            "--set", "mac.slot_budget=4")
    assert code == 0
    assert_clean_run(report)
    assert props(report, "app") == {"total_pdus": 300, "payload_len": 200, "pdus_ok": 300}
    assert props(report, "mac")["slot_budget"] == 4
    assert props(report, "phy")["loop_count"] == 300


def test_host_linux_rejected_configuration_fails_the_run(ref_linux):
    code, report = run_json(ref_linux["out"], "--set", "phy.gain=0")
    assert code == 1 and report["ok"] is False
    result = report["processes"]["apu_main"]["result"]
    assert result["status"] == "failed" and result["failed_step"] == "overrides"
    assert result["heap_violations"] == 0
    assert props(report, "app")["pdus_ok"] == 0



def test_override_that_names_nothing_is_refused_before_launch(ref_linux):
    runs = set((ref_linux["out"] / "run").iterdir())
    for spec, why in (("app.pdus_ok=5", "read-only"), ("nobody.gain=1", "no instance"), ("app.nosuch=1", "no property"),
                      ("app.total_pdus", "expected"), ("=3", "expected")):
        proc = wf("run", ref_linux["out"], "--set", spec)
        assert proc.returncode == 2, f"--set {spec}: exit {proc.returncode}"
        assert why in proc.stderr, proc.stderr
    assert set((ref_linux["out"] / "run").iterdir()) == runs, "nothing may be launched for a bad --set"

    # The process checks the same things itself when it is started by hand.
    exe = ref_linux["out"] / "build" / "wf_apu_main"
    for spec in ("app.pdus_ok=5", "app.nosuch=1", "app.total_pdus", "app.total_pdus=-1", "app.total_pdus=4294967296"):
        proc = subprocess.run([str(exe), "--set", spec], capture_output=True, text=True, timeout=30)
        assert proc.returncode == 1, f"--set {spec} accepted by the process"
        result = json.loads(proc.stdout.splitlines()[-1][len("WF_RESULT "):])
        assert result["status"] == "failed" and result["failed_step"] in ("arguments", "overrides")


def test_host_linux_incomplete_run_is_a_failure(ref_linux):
    """Stopped after 100 ms the application has not got its PDUs back: that must not look like success."""
    code, report = run_json(ref_linux["out"], "--duration-ms", "100")
    assert code == 1 and report["ok"] is False
    app = props(report, "app")
    assert 0 < app["pdus_ok"] < app["total_pdus"]
    assert report["summary"]["heap_violations"] == 0


def test_wf_test_reports_component_tests_and_system_run(ref_linux):
    proc = wf("test", ref_linux["out"], "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["ok"] is True and report["verdict"] == "PASS" and report["strict"] is True
    tests = report["component_tests"]
    assert set(tests["tests"]) == {"test_AppSource", "test_MacScheduler", "test_PhyLoopback"}
    assert tests["passed"] == 3 and tests["failed"] == 0
    for name, test in tests["tests"].items():
        result = test["result"]
        assert result["failed"] == 0 and result["heap_violations"] == 0, name
        assert result["tests"] >= 6 and result["checks"] > 50, f"{name}: suspiciously few checks: {result}"
        assert result["user_tests"] >= 3, f"{name}: the behavioural tests of the user directory did not run"
    assert report["system"]["ok"] is True
    assert report["system"]["acceptance"] == {"processes_ok": True, "no_drops": True, "no_heap_violations": True}
    assert props(report["system"]["run"], "app")["pdus_ok"] == 2000
    assert report["heap_violations"] == 0

    table = wf("test", ref_linux["out"], "--strict")
    assert table.returncode == 0
    assert "WaveForge test summary: RefWaveform / host_linux (strict)" in table.stdout
    for needle in ("test_AppSource", "test_MacScheduler", "test_PhyLoopback", "3 passed, 0 failed",
                   "system acceptance", "heap violations", "RESULT: PASS"):
        assert needle in table.stdout, table.stdout


def test_user_code_was_not_touched(ref_linux):
    assert tree_digest(ref_linux["user"]) == ref_linux["user_digest"]


# --------------------------------------------------------------------------- remapping

def test_remap_same_user_code_on_host_split(ref_linux):
    """The same user directory, mapped to a Linux process and a FreeRTOS-simulator process."""
    need_freertos()
    generate(REF_MODEL, "host_split", ref_linux["tmp"] / "host_split" / "out", ref_linux["user"])
    assert tree_digest(ref_linux["user"]) == ref_linux["user_digest"], "remapping must not need a user code change"
    out, _ = prepare(ref_linux["tmp"], REF_MODEL, "host_split", None)
    assert (out / "build" / "wf_apu_main").is_file() and (out / "build" / "wf_rpu_main").is_file()
    code, report = run_json(out)
    assert code == 0
    assert_clean_run(report)
    assert set(report["processes"]) == {"apu_main", "rpu_main"}
    assert report["processes"]["rpu_main"]["execution"] == "freertos_posix_sim"
    app = props(report, "app")
    assert app["pdus_ok"] == app["total_pdus"] == 2000
    assert report["summary"]["instances"]["mac"]["process"] == "rpu_main"
    for cid, conn in report["summary"]["connections"].items():
        assert set(conn["sides"]) == {"tx", "rx"}, f"{cid} should cross a process boundary"
        assert conn["sent"] == conn["delivered"] == 2000
    assert tree_digest(ref_linux["user"]) == ref_linux["user_digest"]


def test_host_split_component_tests(ref_linux):
    need_freertos()
    out, _ = prepare(ref_linux["tmp"], REF_MODEL, "host_split", None)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0
    assert set(report["component_tests"]["tests"]) == {"test_AppSource", "test_MacScheduler", "test_PhyLoopback"}
    assert report["system"]["ok"] is True


def test_host_split_without_simulator_is_reported_not_faked(tmp_path):
    """While the FreeRTOS simulator is not available `wf build` must say so and `wf run` must refuse."""
    need_runtime()
    if (RUNTIME / "FREERTOS_READY").is_file():
        pytest.skip("the FreeRTOS simulator is available; the missing-simulator path cannot be shown here")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(REF_USER, user)
    generate(REF_MODEL, "host_split", out, user)
    build = wf("build", out, "--strict")
    assert build.returncode in (3, 5), build.stdout + build.stderr
    run = wf("run", out, "--json")
    assert run.returncode == 3
    assert "wf_" not in run.stdout or "no executable" in run.stderr


# --------------------------------------------------------------------------- templates straight from the generator

def test_fresh_templates_build_and_pass_their_tests(tmp_path):
    """What a new user gets: empty logic that builds warning free, with passing generated tests."""
    need_runtime()
    out, user = prepare(tmp_path, REF_MODEL, "host_linux", None)
    assert (user / "AppSource" / "test_AppSource.c").is_file()
    proc = wf("test", out, "--strict", "--duration-ms", "300", "--json")
    # Empty logic sends nothing. The tool reports that as INCOMPLETE (exit code 3: nothing to judge yet),
    # not as a pass and not as a failure.
    assert proc.returncode in (0, 3), proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["component_tests"]["passed"] == 3 and report["component_tests"]["failed"] == 0
    run = report["system"]["run"]                  # nothing is sent, nothing is lost, nothing allocates
    assert all(p["ok"] for p in run["processes"].values()) and all(run["acceptance"].values())
    if proc.returncode == 3:
        assert report["verdict"].startswith("INCOMPLETE") and run["nothing_moved"] is True
    assert props(report["system"]["run"], "app")["pdus_ok"] == 0
    log = (out / "build" / "wf-build-host.log").read_text()
    assert "warning:" not in log


def test_build_without_strict_has_no_heap_guard(tmp_path):
    need_runtime()
    out, _ = prepare(tmp_path, RELAY_MODEL, "one", RELAY_USER, strict=False)
    code, report = run_json(out)
    assert code == 0
    assert_clean_run(report, strict=False)
    assert report["processes"]["apu_main"]["result"]["heap_guard"] is False


# --------------------------------------------------------------------------- relay fixture: two instances of one component

RELAY_EXPECT = {"count": 200, "expect_delta": 11, "level": 7, "trim": -3, "span": 4096, "shift": -300,
                "big": 1099511627776, "offset": -5, "enabled": True, "gain": 1.5, "fine": 0.125,
                "ok": 200, "ratio": 1, "done": True}


@pytest.mark.parametrize("deployment,processes,tests", [
    ("one", {"apu_main"}, {"test_Source", "test_Relay"}),
    ("split", {"apu_main", "apu_aux"}, {"test_Source", "test_Relay"}),
    ("cpp", {"apu_main", "apu_aux"}, {"test_Source", "test_Relay_linux_c", "test_Relay_linux_cpp"}),
])
def test_relay_chain(deployment, processes, tests, tmp_path):
    need_runtime()
    if deployment == "cpp":
        need_tools("g++")
    out, user = prepare(tmp_path, RELAY_MODEL, deployment, RELAY_USER)
    before = tree_digest(user)
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert set(report["component_tests"]["tests"]) == tests
    assert report["component_tests"]["failed"] == 0
    run = report["system"]["run"]
    assert_clean_run(run)
    assert set(run["processes"]) == processes
    assert props(run, "src") == RELAY_EXPECT          # one property of every scalar type, as reported by the process
    assert props(run, "r1") == {"delta": 1, "forwarded": 200}
    assert props(run, "r2") == {"delta": 10, "forwarded": 200}
    if deployment != "one":
        assert run["summary"]["instances"]["r2"]["process"] == "apu_aux"
        assert run["processes"]["apu_aux"]["stopped_by"] == "sigterm", "a service process runs until wf run stops it"
        assert run["processes"]["apu_main"]["stopped_by"] == "self"
        assert set(run["summary"]["connections"]["c_r1_r2"]["sides"]) == {"tx", "rx"}
    assert tree_digest(user) == before


def test_relay_overrides_reach_the_right_process(tmp_path):
    need_runtime()
    out, _ = prepare(tmp_path, RELAY_MODEL, "split", RELAY_USER)
    code, report = run_json(out, "--set", "src.count=50", "--set", "r2.delta=-4", "--set", "src.expect_delta=-3",
                            "--set", "src.gain=-0.25", "--set", "src.big=18446744073709551615", "--set", "src.shift=-32768")
    assert code == 0, json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    assert_clean_run(report)
    src = props(report, "src")
    assert (src["count"], src["ok"], src["gain"], src["big"], src["shift"]) == (50, 50, -0.25, 2**64 - 1, -32768)
    assert props(report, "r2") == {"delta": -4, "forwarded": 50}

    code, report = run_json(out, "--set", "src.enabled=false", "--set", "src.count=0")
    assert code == 0 and props(report, "src")["enabled"] is False and props(report, "r1")["forwarded"] == 0

    # The chain now adds 1 + 3 while the source still expects 11: the application reports the mismatch.
    code, report = run_json(out, "--set", "r2.delta=3")
    assert code == 1 and report["ok"] is False
    assert report["processes"]["apu_main"]["result"]["failed_step"] == "stop"
    assert props(report, "src")["ok"] == 0
    # A value the component itself refuses (on_configure) ends the run at once, in the process.
    for value in ("src.level=101",):
        code, report = run_json(out, "--set", value)
        assert code == 1, f"--set {value} must be rejected"
        assert report["processes"]["apu_main"]["result"]["failed_step"] == "overrides"
        assert report["elapsed_s"] < 5, "a rejected value must end the run at once"
    # A value that is not of the property type is refused by `wf run` before anything starts (exit code 2).
    for value in ("src.level=256", "src.trim=-129", "src.count=abc", "src.enabled=2", "src.gain=x"):
        proc = wf("run", out, "--json", "--set", value)
        assert proc.returncode == 2 and proc.stdout == "", f"--set {value} must be rejected before the start"


def test_heap_guard_catches_allocation_in_a_handler(tmp_path):
    """The strict run is only worth something if a real malloc in a handler fails it."""
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    text = source.read_text()
    marker = "    Relay_state *s = Relay_state_of(self);\n    Sample *out = NULL;\n"
    assert marker in text
    source.write_text(text.replace("#include <string.h>", "#include <stdlib.h>\n#include <string.h>").replace(
        marker, marker + "    void *volatile leak_probe = malloc(24);\n    free(leak_probe);\n"))
    out, _ = prepare(tmp_path, RELAY_MODEL, "one", None)

    code, report = run_json(out)
    assert code == 1 and report["ok"] is False
    assert report["summary"]["heap_violations"] >= 200, "every handled sample allocates once and frees once"
    assert "heap violation" in report["processes"]["apu_main"]["problem"]
    assert props(report, "src")["ok"] == 200, "the function still works; only the heap rule is broken"

    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 1
    result = json.loads(proc.stdout)
    assert result["ok"] is False and result["verdict"] == "FAIL"
    assert result["component_tests"]["tests"]["test_Relay"]["status"] == "failed"
    assert result["component_tests"]["tests"]["test_Source"]["status"] == "passed"
    assert result["heap_violations"] > 0

    # Without the guard the same code passes, which is why --strict exists.
    assert wf("build", out).returncode == 0
    code, report = run_json(out)
    assert code == 0 and report["summary"]["heap_guard"] is False


def test_failing_user_test_fails_wf_test(tmp_path):
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    text = source.read_text()
    assert "out->value = msg->value + Relay_get_delta(self);" in text
    source.write_text(text.replace("out->value = msg->value + Relay_get_delta(self);",
                                   "out->value = msg->value - Relay_get_delta(self);"))
    out, _ = prepare(tmp_path, RELAY_MODEL, "one", None)
    proc = wf("test", out, "--strict")
    assert proc.returncode == 1
    assert "RESULT: FAIL" in proc.stdout
    assert "test_Relay" in proc.stdout and "failed" in proc.stdout


def test_user_compile_error_is_a_tool_failure(tmp_path):
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    (user / "Relay" / "Relay_linux_c.c").write_text("#include \"Relay.h\"\nthis is not C\n")
    out = tmp_path / "out"
    generate(RELAY_MODEL, "one", out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 6, "exit code 6: the build failed in user or generated code"
    assert "Relay_linux_c.c" in proc.stdout + proc.stderr
    assert wf("run", out).returncode == 3, "nothing to run after a failed build"
    test = wf("test", out, "--strict")
    assert test.returncode == 6 and "RESULT: FAIL" in test.stdout


# --------------------------------------------------------------------------- deployments that do not (fully) run here

def test_commands_need_a_generated_output(tmp_path):
    for command in ("build", "run", "test"):
        proc = wf(command, tmp_path)
        assert proc.returncode == 3
        assert "wf generate" in proc.stderr


def test_zcu102_is_cross_built_and_not_run(tmp_path):
    need_runtime()
    need_tools("aarch64-linux-gnu-gcc", "arm-none-eabi-gcc")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(REF_USER, user)
    generate(REF_MODEL, "zcu102", out, user)
    proc = wf("build", out, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-6000:]
    units = {u["unit"]: u for u in json.loads(proc.stdout)["units"]}
    assert units["apu"]["status"] == "built" and units["rpu"]["status"] == "checked" and units["pl"]["status"] == "skipped"
    assert "nothing was linked or run" in units["rpu"]["message"]
    header = (out / "build" / "apu" / "wf_apu_main").read_bytes()[:20]
    assert header[:4] == b"\x7fELF" and struct.unpack_from("<H", header, 18)[0] == 183, "not an AArch64 executable"
    objects = sorted((out / "build" / "rpu" / "check").glob("*.o"))
    assert objects and all(struct.unpack_from("<H", o.read_bytes()[:20], 18)[0] == 40 for o in objects), "not ARM objects"

    run = wf("run", out)
    assert run.returncode == 3 and "hardware" in run.stderr
    test = wf("test", out, "--strict", "--json")
    assert test.returncode == 0
    report = json.loads(test.stdout)
    assert report["system"] is None and report["executed"] == {"component_tests": 0, "system_run": False}
    assert report["verdict"].startswith("BUILD ONLY"), "a target deployment that was only built is not a pass"


def test_host_full_without_fpga_model_is_reported(tmp_path):
    """Only the native backend ran, so there is no Verilated PHY: build, run and test must say so."""
    need_freertos()
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(REF_USER, user)
    generate(REF_MODEL, "host_full", out, user)
    proc = wf("build", out, "--strict")
    text = proc.stdout + proc.stderr
    assert proc.returncode == 3, text
    assert "pl_sim" in text and "gen/fpga/sim" in text
    run = wf("run", out)
    assert run.returncode == 3 and "no executable" in run.stderr and "pl_sim" in run.stderr
    test = wf("test", out, "--strict", "--json")
    assert test.returncode == 3
    report = json.loads(test.stdout)
    assert report["system"] is None and report["verdict"].startswith("INCOMPLETE")
    assert report["component_tests"]["failed"] == 0 and report["component_tests"]["passed"] == 2


def test_host_full_three_processes(tmp_path):
    """Linux application, FreeRTOS-simulator MAC and the Verilated PHY of the FPGA backend,
    with the user code of the reference waveform unchanged."""
    need_freertos()
    need_tools("verilator", "g++")
    user = tmp_path / "user"
    shutil.copytree(REF_USER, user)
    before = tree_digest(user)
    out, _ = prepare(tmp_path, REF_MODEL, "host_full", None, backends="native,fpga")
    assert tree_digest(user) == before
    code, report = run_json(out, timeout=180)
    assert code == 0, json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    assert set(report["processes"]) == {"apu_main", "rpu_main", "pl_sim"}
    assert report["processes"]["pl_sim"]["execution"] == "verilated_process"
    assert report["ok"] and report["summary"]["heap_violations"] == 0 and report["summary"]["dropped"] == 0
    app = props(report, "app")
    assert app["pdus_ok"] == app["total_pdus"] == 2000
    assert report["summary"]["instances"]["phy"]["process"] == "pl_sim"
    assert props(report, "phy")["loop_count"] == 2000
    for cid, conn in report["summary"]["connections"].items():
        assert conn["sent"] == conn["delivered"] == 2000, f"{cid}: {conn}"
        assert conn["full"] == 0 and conn["dropped"] == 0
    assert report["leftover_shm_removed"] == []
