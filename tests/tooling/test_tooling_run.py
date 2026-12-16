"""`wf build`, `wf run` and `wf test` as a user meets them: interrupts, the stop order of a
multi-process run, one acceptance rule, exit codes, option checks and reports
(review 01: F-02, F-05, F-13, F-23, F-24, F-25, F-34; claims audit M4)."""
from __future__ import annotations

import io
import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tooling_support import (REF_MODEL, REF_USER, RELAY_MODEL, RELAY_USER, REPO, generate, need_freertos, need_runtime,
                             need_tools, tacnet_copy, wf, wf_env, wf_popen)

KEEP_RUNNING = ("--set", "app.total_pdus=400000000", "--timeout-s", "600")


def built(tmp: Path, model: Path, deployment: str, user: Path, backends: str = "native", strict: bool = True) -> Path:
    out = tmp / f"out_{deployment}"
    proc = generate(model, deployment, out, user, backends=backends)
    assert proc.returncode == 0, proc.stderr
    args = ["build", out] + (["--strict"] if strict else [])
    proc = wf(*args)
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stderr[-6000:]}"
    return out


@pytest.fixture(scope="module")
def ref_full(tmp_path_factory):
    """The reference waveform as three processes: Linux, the RTOS simulator and the Verilated FPGA part."""
    need_freertos()
    need_tools("verilator")
    tmp = tmp_path_factory.mktemp("ref_full")
    shutil.copytree(REF_USER, tmp / "user")
    return built(tmp, REF_MODEL, "host_full", tmp / "user", backends="native,fpga")


@pytest.fixture(scope="module")
def relay(tmp_path_factory):
    need_runtime()
    tmp = tmp_path_factory.mktemp("relay")
    shutil.copytree(RELAY_USER, tmp / "user")
    return built(tmp, RELAY_MODEL, "split", tmp / "user")


# --------------------------------------------------------------------------- interrupts (F-05)

def _children(pid: int) -> list[int]:
    proc = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    return [int(x) for x in proc.stdout.split()]


def _alive(pids: list[int]) -> list[int]:
    alive = []
    for pid in pids:
        try:
            with open(f"/proc/{pid}/stat") as stream:
                if stream.read().rsplit(")", 1)[1].split()[0] != "Z":
                    alive.append(pid)
        except OSError:
            pass
    return alive


def _start_long_run(out: Path, command: str = "run", extra: tuple = ()) -> tuple[subprocess.Popen, list[int], str]:
    """Start a run that would take minutes; return once its three processes exchange data."""
    known = {p.name for p in (out / "run").iterdir()} if (out / "run").is_dir() else set()
    tool = wf_popen(command, out, *KEEP_RUNNING, *extra)
    deadline = time.monotonic() + 300
    run_id, kids = "", []
    while time.monotonic() < deadline:
        assert tool.poll() is None, f"wf {command} ended early:\n{tool.stdout.read()}\n{tool.stderr.read()}"
        new = {p.name for p in (out / "run").iterdir()} - known if (out / "run").is_dir() else set()
        kids = _children(tool.pid)
        if new and len(kids) == 3:
            run_id = sorted(new)[0]
            if any(run_id in name for name in os.listdir("/dev/shm")):
                break
        time.sleep(0.05)
    else:
        tool.kill()
        pytest.fail("the three processes of the run did not come up")
    time.sleep(1.0)        # let them run for a while
    assert len(_alive(kids)) == 3
    return tool, kids, run_id


def _assert_nothing_left(kids: list[int], run_id: str) -> None:
    deadline = time.monotonic() + 30
    while _alive(kids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _alive(kids) == [], "processes of the waveform outlived wf"
    deadline = time.monotonic() + 10
    while any(run_id in n for n in os.listdir("/dev/shm")) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert [n for n in os.listdir("/dev/shm") if run_id in n] == [], "shared memory of the run was left behind"


@pytest.mark.parametrize("sig, code", [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_interrupted_run_stops_everything_and_reports(ref_full, sig, code):
    tool, kids, run_id = _start_long_run(ref_full)
    tool.send_signal(sig)
    stdout, stderr = tool.communicate(timeout=120)
    assert tool.returncode == code, stderr
    assert "Traceback" not in stderr and "KeyboardInterrupt" not in stderr
    assert f"INTERRUPTED by {sig.name}" in stdout and "process apu_main" in stdout, stdout
    assert "interrupted" in stderr
    _assert_nothing_left(kids, run_id)
    report = json.loads((ref_full / "run" / run_id / "report.json").read_text())
    assert report["interrupted"] == sig.name and report["ok"] is False
    assert 0 < report["summary"]["instances"]["app"]["properties"]["pdus_ok"] < 400000000, "the partial result is kept"
    assert not [p for p in (ref_full / "run" / run_id).iterdir() if p.is_socket()]


def test_children_do_not_outlive_a_killed_wf(ref_full):
    tool, kids, run_id = _start_long_run(ref_full)
    tool.send_signal(signal.SIGKILL)
    tool.communicate(timeout=60)
    assert tool.returncode == -signal.SIGKILL
    _assert_nothing_left(kids, run_id)      # the kernel tells them (PR_SET_PDEATHSIG); they clean up themselves


def test_interrupted_wf_test_says_so(ref_full):
    tool, kids, run_id = _start_long_run(ref_full, "test", ("--strict",))
    tool.send_signal(signal.SIGINT)
    stdout, stderr = tool.communicate(timeout=120)
    assert tool.returncode == 130 and "Traceback" not in stderr
    assert "RESULT: INTERRUPTED" in stdout
    _assert_nothing_left(kids, run_id)


def test_interrupted_build_stops_the_compiler(tmp_path):
    need_runtime()
    shutil.copytree(RELAY_USER, tmp_path / "user")
    out = tmp_path / "out"
    assert generate(RELAY_MODEL, "one", out, tmp_path / "user").returncode == 0
    tool = wf_popen("build", out, "--strict", "-j", "1")
    deadline = time.monotonic() + 120
    while not _children(tool.pid) and tool.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)
    kids = _children(tool.pid)
    tool.send_signal(signal.SIGTERM)
    _, stderr = tool.communicate(timeout=60)
    if tool.returncode == 0:
        pytest.skip("the build finished before the signal arrived")
    assert tool.returncode == 143 and "Traceback" not in stderr and "interrupted" in stderr
    deadline = time.monotonic() + 20
    while _alive(kids) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _alive(kids) == [], "cmake or ninja kept running"


def test_a_process_that_ignores_the_stop_request_is_ended_and_cleaned_up(tmp_path):
    """SIGTERM, a second SIGTERM after the grace period (the runtime then ends without clean-up),
    SIGKILL as the last resort; the shared memory of the run is removed by wf in every case."""
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    text = source.read_text()
    marker = "wf_status Relay_on_stop(Relay *self)\n{\n"
    assert marker in text
    source.write_text(text.replace(marker, marker + "    for (volatile int spin = 1; spin != 0;) { }\n", 1))
    out = built(tmp_path, RELAY_MODEL, "split", user)
    started = time.monotonic()
    proc = wf("run", out, "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1 and report["ok"] is False
    stuck = [p for p in report["processes"].values() if p["problem"] and "second" in p["problem"]]
    assert stuck and all(p["stopped_by"] == "sigterm" for p in stuck), json.dumps(
        {k: v["problem"] for k, v in report["processes"].items()})
    assert time.monotonic() - started < 60
    assert [n for n in os.listdir("/dev/shm") if report["run_id"] in n] == []
    assert subprocess.run(["pgrep", "-f", str(out / "build")], capture_output=True).stdout == b""


# --------------------------------------------------------------------------- stop order and acceptance (F-02)

def test_reference_three_process_run_stays_clean(ref_full):
    for _ in range(2):
        proc = wf("run", ref_full, "--json")
        report = json.loads(proc.stdout)
        assert proc.returncode == 0 and report["ok"], proc.stdout[-3000:]
        assert report["stop_requested_by"] == ["apu_main"]
        assert report["processes"]["apu_main"]["stopped_by"] == "self"
        assert report["processes"]["rpu_main"]["stopped_by"] == "sigterm"
        assert report["summary"]["dropped"] == 0
        for conn in report["summary"]["connections"].values():
            assert conn["sent"] == conn["delivered"] == 2000 and conn["full"] == 0
        assert report["leftover_shm_removed"] == []
    proc = wf("test", ref_full, "--strict")
    assert proc.returncode == 0 and "RESULT: PASS" in proc.stdout, proc.stdout


@pytest.mark.parametrize("deployment, backends", [("two_proc", "native"), ("linux_rtos", "native"),
                                                  ("three_dom", "native,fpga")])
def test_tacnet_split_deployments_pass_every_time(tmp_path, deployment, backends):
    """The reviewer's waveform has lossy links between processes: `wf test` failed it 6 times of 6."""
    need_freertos()
    if "fpga" in backends:
        need_tools("verilator")
    model, user = tacnet_copy(tmp_path)
    out = built(tmp_path, model, deployment, user, backends=backends)
    for attempt in range(5):
        proc = wf("test", out, "--strict", "--json")
        report = json.loads(proc.stdout)
        run = report["system"]["run"]
        assert proc.returncode == 0 and report["verdict"] == "PASS", \
            f"attempt {attempt}: {json.dumps(run['summary']['connections'], indent=1)}"
        assert report["system"]["acceptance"] == {"processes_ok": True, "no_drops": True, "no_heap_violations": True}
        assert run["summary"]["dropped_reliable"] == 0
        assert run["summary"]["instances"]["sink"]["properties"]["frames_ok"] == 400
        # `wf run` judges the same run the same way
        again = wf("run", out, "--json")
        assert again.returncode == 0 and json.loads(again.stdout)["ok"] is True


def test_drops_are_judged_by_the_declared_policy():
    from wf import buildsys
    ir = {"connections": [{"id": "lossy", "overflow": "drop_new", "scope": "x", "transport": {"id": "shm_ring"}},
                          {"id": "latest", "overflow": "keep_latest", "scope": "x", "transport": {"id": "shm_ring"}},
                          {"id": "strict", "overflow": "return_full", "scope": "x", "transport": {"id": "shm_ring"}}]}

    def report(dropped: dict) -> dict:
        conns = {cid: {"role": "local", "sent": 10, "delivered": 10 - n, "full": 0, "dropped": n}
                 for cid, n in dropped.items()}
        procs = {"p": {"ok": True, "result": {"heap_guard": True, "heap_violations": 0, "connections": conns}}}
        return {"processes": procs, "summary": buildsys._merge_summary(ir, procs)}

    lossy = report({"lossy": 4, "latest": 9, "strict": 0})
    assert lossy["summary"]["dropped"] == 13 and lossy["summary"]["dropped_lossy"] == 13
    assert buildsys.acceptance_of(lossy) == {"processes_ok": True, "no_drops": True, "no_heap_violations": True}
    strict = report({"lossy": 0, "latest": 0, "strict": 1})
    assert strict["summary"]["dropped_reliable"] == 1
    assert buildsys.acceptance_of(strict)["no_drops"] is False


def test_cross_process_links_are_reconciled_sent_against_delivered():
    """F-03 (review 05): the sender's `sent` is compared with the other process's `delivered`."""
    from wf import buildsys
    ir = {"connections": [{"id": "rel", "overflow": "return_full", "scope": "x", "transport": {"id": "shm_ring"}},
                          {"id": "lossy", "overflow": "drop_oldest", "scope": "x", "transport": {"id": "shm_ring"}},
                          {"id": "ok", "overflow": "return_full", "scope": "x", "transport": {"id": "shm_ring"}}]}

    def report(missing: int, clean: bool) -> dict:
        def tx(sent):
            return {"role": "tx", "sent": sent, "delivered": sent, "full": 0, "dropped": 0, "errors": 0}

        def rx(delivered, dropped=0):
            return {"role": "rx", "received": delivered + dropped, "delivered": delivered, "dropped": dropped,
                    "malformed": 0, "version_mismatch": 0}
        procs = {"a": {"ok": True, "result": {"heap_guard": True, "heap_violations": 0,
                                              "connections": {"rel": tx(10), "lossy": tx(10), "ok": tx(5)}}},
                 "b": {"ok": True, "result": {"heap_guard": True, "heap_violations": 0,
                                              "connections": {"rel": rx(10 - missing), "lossy": rx(10 - missing - 2, 2),
                                                              "ok": rx(5)}}}}
        summary = buildsys._merge_summary(ir, procs)
        buildsys.judge_link_balances(summary, clean_stop=clean)
        return {"processes": procs, "summary": summary}

    balanced = report(0, clean=True)
    assert {c["reconciliation"]["status"] for c in balanced["summary"]["connections"].values()} == {"balanced"}
    assert buildsys.acceptance_of(balanced)["no_drops"] is True

    lost = report(3, clean=True)
    conns = lost["summary"]["connections"]
    assert conns["rel"]["reconciliation"] == {"sender": "a", "receiver": "b", "sent": 10, "delivered": 7,
                                              "dropped": 0, "rejected": 0, "gap": 3, "status": "unaccounted"}
    assert conns["lossy"]["reconciliation"]["status"] == "unaccounted"     # reported ...
    assert lost["summary"]["unaccounted_reliable"] == 3 and lost["summary"]["unaccounted_lossy"] == 3
    assert buildsys.acceptance_of(lost)["no_drops"] is False                # ... only the reliable link fails
    text = io.StringIO()
    buildsys.print_run({**lost, "ok": False, "run_id": "r", "model": "m", "deployment": "d", "elapsed_s": 0,
                        "timed_out": False, "processes": {}}, text)
    assert "unaccounted: 3 message(s) on return_full connections" in text.getvalue()
    assert "rel (a sent 10, b delivered 7" in text.getvalue()

    stopped = report(3, clean=False)       # a timer stop: messages can be in a ring at that moment
    assert stopped["summary"]["connections"]["rel"]["reconciliation"]["status"] == "in_flight_at_stop"
    assert stopped["summary"]["in_flight_at_stop"] == 6 and stopped["summary"]["unaccounted_reliable"] == 0
    assert buildsys.acceptance_of(stopped)["no_drops"] is True


# --------------------------------------------------------------------------- options and exit codes (F-13, F-23)

@pytest.mark.parametrize("option, value", [("--duration-ms", "-5"), ("--duration-ms", "99999999999999999999"),
                                           ("--duration-ms", "1.5"), ("--duration-ms", "nan"),
                                           ("--timeout-s", "0"), ("--timeout-s", "-1"), ("--timeout-s", "nan"),
                                           ("--timeout-s", "inf"), ("--timeout-s", "soon")])
def test_out_of_range_options_are_refused_by_the_parser(tmp_path, option, value):
    for command in ("run", "test"):
        proc = wf(command, tmp_path, f"{option}={value}")
        assert proc.returncode == 2, f"{command} {option} {value}: {proc.returncode}\n{proc.stderr}"
        assert option in proc.stderr and "Traceback" not in proc.stderr


@pytest.mark.parametrize("spec, why", [
    ("src.count=-1", "unsigned"), ("src.count=4294967296", "range of u32"), ("src.count=1.5", "integer"),
    ("src.count= 12", "integer"), ("src.count=12abc", "integer"), ("src.level=256", "range of u8"),
    ("src.trim=-129", "range of i8"), ("src.enabled=maybe", "bool"), ("src.enabled=2", "bool"),
    ("src.gain=nan", "finite"), ("src.gain=1e39", "range of f32"), ("src.gain=x", "finite"),
    ("src.fine=inf", "finite"), ("src.offset=9223372036854775808", "range of i64")])
def test_bad_set_values_are_refused_before_anything_starts(relay, spec, why):
    runs = set((relay / "run").iterdir()) if (relay / "run").is_dir() else set()
    proc = wf("run", relay, "--set", spec)
    assert proc.returncode == 2, f"--set {spec}: exit {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    assert why in proc.stderr and "Traceback" not in proc.stderr, proc.stderr
    assert (set((relay / "run").iterdir()) if (relay / "run").is_dir() else set()) == runs, "a process was started"


def test_good_set_values_still_reach_the_processes(relay):
    proc = wf("run", relay, "--json", "--set", "src.count=0x20", "--set", "src.enabled=1", "--set", "src.gain=-2.5e-1",
              "--set", "src.big=18446744073709551615", "--set", "src.shift=-32768", "--set", "src.trim=+5",
              "--set", "r2.delta=-4", "--set", "src.expect_delta=-3")
    report = json.loads(proc.stdout)
    assert proc.returncode == 0, json.dumps({p: r["problem"] for p, r in report["processes"].items()})
    src = report["summary"]["instances"]["src"]["properties"]
    assert (src["count"], src["ok"], src["gain"], src["big"], src["shift"], src["trim"]) == \
        (32, 32, -0.25, 2**64 - 1, -32768, 5)


def test_value_rules_match_the_generated_parser():
    from wf.buildsys import value_problem
    ok = [("u8", "0"), ("u8", "255"), ("u16", "0x10"), ("u32", "017"), ("u8", "08"), ("i8", "-128"), ("i8", "+127"),
          ("i64", "-0x10"), ("bool", "true"), ("bool", "0"), ("f32", "1e38"), ("f32", "-.5"), ("f64", "1e308"),
          ("f64", "0x1p3"), ("string", "anything goes"), ("struct", "{}"), ("sequence", "[1]")]
    bad = [("u8", "256"), ("u8", "-1"), ("u8", "+1"), ("u8", ""), ("u8", "1 "), ("i8", "128"),
           ("i16", "1.0"), ("bool", "True"), ("bool", "yes"), ("f32", "1e39"), ("f64", "1e309"), ("f64", "nan"),
           ("f64", "infinity"), ("f64", "1,5")]
    for kind, text in ok:
        assert value_problem({"type": kind}, text) is None, (kind, text)
    for kind, text in bad:
        assert value_problem({"type": kind}, text), (kind, text)
    assert value_problem({"type": "string", "max_length": 3}, "abcd")


def test_compile_error_in_user_code_is_exit_6_with_a_hint(tmp_path):
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    source.write_text(source.read_text() + "\nint broken(void) { return undeclared_thing; }\n")
    out = tmp_path / "out"
    assert generate(RELAY_MODEL, "one", out, user).returncode == 0
    proc = wf("build", out, "--strict")
    assert proc.returncode == 6, proc.stderr
    assert "Relay_linux_c.c" in proc.stderr and "undeclared_thing" in proc.stderr
    assert "the error is in your code" in proc.stderr and "exit code 6" in proc.stderr
    assert len(proc.stderr.splitlines()) < 30, "the first errors, not the whole log"
    state = json.loads(wf("build", out, "--json").stdout)
    assert state["exit_code"] == 6 and state["units"][0]["diagnosis"]["where"] == ["user"]
    test = wf("test", out, "--strict")
    assert test.returncode == 6 and "RESULT: FAIL" in test.stdout and "your code" in test.stdout


def test_link_error_and_generated_code_error_are_told_apart(tmp_path):
    from wf import buildsys
    out = buildsys.Output(out=tmp_path, manifest={}, ir={}, user_dir=tmp_path / "user")
    gen = buildsys.diagnose_build(out, f"{tmp_path}/gen/processes/p/assembly.c:40:17: error: conflicting types for 'x'\n")
    assert gen["where"] == ["generated"] and "do not edit" in gen["hints"][0]
    link = buildsys.diagnose_build(out, "/usr/bin/ld: Mac_gen.c:151: undefined reference to `Mac_on_control'\n"
                                        "collect2: error: ld returned 1 exit status\n")
    assert link["where"] == ["link"] and "hook" in link["hints"][0]
    cmake = buildsys.diagnose_build(out, "CMake Error at CMakeLists.txt:80 (add_executable):\n  add_executable cannot "
                                         "create target \"wf_runtime\"\n")
    assert cmake["where"] == ["cmake"]


def test_exit_code_table_is_complete():
    from wf import buildsys
    assert (buildsys.EXIT_OK, buildsys.EXIT_FAILED, buildsys.EXIT_USAGE, buildsys.EXIT_MISSING, buildsys.EXIT_CONFLICT,
            buildsys.EXIT_INTERNAL, buildsys.EXIT_BUILD) == (0, 1, 2, 3, 4, 5, 6)
    assert sorted(buildsys.EXIT_CODES) == [0, 1, 2, 3, 4, 5, 6]


# --------------------------------------------------------------------------- reports (F-24, F-25, M4, L-4)

def test_untouched_templates_are_not_a_pass(tmp_path):
    """A waveform of generated templates moves no message: that must not read as success (F-25)."""
    need_runtime()
    out = tmp_path / "out"
    assert generate(RELAY_MODEL, "one", out, tmp_path / "user").returncode == 0
    proc = wf("test", out, "--strict", "--duration-ms", "300")
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "RESULT: INCOMPLETE" in proc.stdout and "no message crossed any connection" in proc.stdout
    assert "RESULT: PASS" not in proc.stdout
    run = wf("run", out, "--duration-ms", "200")
    assert run.returncode == 0 and "no message crossed any connection" in run.stdout


def test_heap_is_not_reported_when_it_was_not_measured(tmp_path):
    need_runtime()
    shutil.copytree(RELAY_USER, tmp_path / "user")
    out = built(tmp_path, RELAY_MODEL, "one", tmp_path / "user", strict=False)
    run = wf("run", out)
    assert run.returncode == 0 and "heap guard off: heap use not measured" in run.stdout
    assert "heap violations 0" not in run.stdout
    report = json.loads(wf("run", out, "--json").stdout)
    assert report["summary"]["heap_guard"] is False and report["summary"]["heap_violations"] is None
    assert all(p["result"]["heap_violations"] is None for p in report["processes"].values())
    assert json.loads((out / "run" / report["run_id"] / "report.json").read_text())["summary"]["heap_violations"] is None

    test = wf("test", out)
    assert test.returncode == 0 and "RESULT: PASS" in test.stdout
    assert "heap use was not measured" in test.stdout and "heap violations 0" not in test.stdout
    data = json.loads(wf("test", out, "--json").stdout)
    assert data["heap_violations"] is None and data["component_tests"]["heap_violations"] is None

    strict = wf("test", out, "--strict", "--json")
    data = json.loads(strict.stdout)
    assert strict.returncode == 0 and data["heap_violations"] == 0
    assert data["system"]["run"]["summary"]["heap_violations"] == 0


def test_a_component_can_declare_the_verdict_without_failing_its_lifecycle_test(tmp_path):
    """F-24: `<Component>_report_result(self, false, why)` fails the run; on_stop still returns WF_OK."""
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    text = source.read_text()
    marker = "wf_status Relay_on_stop(Relay *self)\n{\n"
    assert marker in text
    source.write_text(text.replace(marker, marker + '    Relay_report_result(self, false, "relay says no");\n', 1))
    out = built(tmp_path, RELAY_MODEL, "one", user)
    proc = wf("test", out, "--strict", "--json")
    report = json.loads(proc.stdout)
    assert proc.returncode == 1 and report["verdict"] == "FAIL"
    assert report["component_tests"]["failed"] == 0, "the generated life-cycle test must not mind"
    run = report["system"]["run"]["processes"]["apu_main"]
    assert run["result"]["status"] == "failed" and run["result"]["result"] == "failed"
    assert "relay says no" in run["problem"]


def test_process_output_in_the_report_is_capped(tmp_path):
    from wf import buildsys
    lines = [f"line {i} " + "x" * 8000 for i in range(50)]
    kept, cut = buildsys._capped_lines(lines, tmp_path / "p.stdout")
    assert cut and "output truncated" in kept[0] and str(tmp_path / "p.stdout") in kept[0]
    assert sum(len(k) + 1 for k in kept) <= buildsys.REPORT_LOG_BYTES + 512
    assert kept[-1] == lines[-1]
    small, cut = buildsys._capped_lines(["a", "b"], tmp_path / "p.stdout")
    assert small == ["a", "b"] and not cut
    huge, cut = buildsys._capped_lines(["y" * (2 * buildsys.REPORT_LOG_BYTES)], tmp_path / "p.stdout")
    assert cut and len("".join(huge)) < buildsys.REPORT_LOG_BYTES + 512


def test_run_report_stays_bounded_when_a_process_floods_its_output(tmp_path):
    """REV-S6 (security review L-4): a process that writes far more than REPORT_LOG_BYTES to stdout and stderr
    gives a report.json whose captured output is capped per stream and says that it was truncated; the full
    output stays in the run directory."""
    from wf import buildsys
    need_runtime()
    user = tmp_path / "user"
    shutil.copytree(RELAY_USER, user)
    source = user / "Relay" / "Relay_linux_c.c"
    text = source.read_text()
    marker = "wf_status Relay_on_stop(Relay *self)\n{\n"
    assert marker in text
    flood = ("    {\n"
             "        static char big[8193];\n"
             "        memset(big, 'x', sizeof big - 1u);\n"
             "        for (int i = 0; i < 160; i++) {\n"
             "            fputs(big, stdout); fputc('\\n', stdout);\n"
             "            fputs(big, stderr); fputc('\\n', stderr);\n"
             "        }\n"
             "        fflush(stdout);\n"
             "    }\n")
    text = text.replace("#include <string.h>\n", "#include <stdio.h>\n#include <string.h>\n", 1)
    source.write_text(text.replace(marker, marker + flood, 1))
    out = built(tmp_path, RELAY_MODEL, "one", user, strict=False)
    proc = wf("run", out, "--json")
    report = json.loads(proc.stdout)
    written = 160 * 8193
    assert written > 4 * buildsys.REPORT_LOG_BYTES
    stored = json.loads((out / "run" / report["run_id"] / "report.json").read_text())
    flooded = [p for p in stored["processes"].values() if Path(p["stdout_file"]).stat().st_size >= written]
    assert flooded, "the flooding process was not found"
    for p in flooded:
        assert p["log_truncated"] is True
        for stream in ("log", "stderr"):
            assert sum(len(line.encode()) + 1 for line in p[stream]) <= buildsys.REPORT_LOG_BYTES + 512
            assert p[stream][0].startswith("[output truncated")
        assert Path(p["stderr_file"]).stat().st_size >= written     # the full text stays on disk
    assert len((out / "run" / report["run_id"] / "report.json").read_bytes()) < 4 * buildsys.REPORT_LOG_BYTES * len(
        stored["processes"])


# --------------------------------------------------------------------------- demo script (F-34)

def test_demo_script_leaves_no_temporary_directory(tmp_path):
    need_runtime()
    wrapper = tmp_path / "bin"
    wrapper.mkdir()
    (wrapper / "wf").write_text(f'#!/bin/sh\nexec python3 -m wf "$@"\n')
    (wrapper / "wf").chmod(0o755)
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    env = wf_env({"TMPDIR": str(scratch), "PATH": f"{wrapper}{os.pathsep}{os.environ['PATH']}"})
    proc = subprocess.run(["bash", str(REPO / "scripts" / "demo.sh")], capture_output=True, text=True, env=env,
                          timeout=1200, cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    assert "RESULT: PASS" in proc.stdout
    assert list(scratch.iterdir()) == [], "scripts/demo.sh left its temporary directory behind"
    kept = tmp_path / "kept"
    proc = subprocess.run(["bash", str(REPO / "scripts" / "demo.sh"), "host_linux", str(kept)], capture_output=True,
                          text=True, env=env, timeout=1200, cwd=tmp_path)
    assert proc.returncode == 0 and (kept / "wf-manifest.json").is_file(), "an output directory that was asked for stays"
