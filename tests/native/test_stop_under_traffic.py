"""Stopping a waveform while its traffic is still running (STOP-BUG).

Symptoms that were reported as "stop timeout": a timed run (`wf run --duration-ms 100`), an
interrupted run (Ctrl+C) and `--cycle-component mac` of the reference waveform, and a timed run
of the showcase, all ended with "status failed at step stop (timeout)". The stop gate never
timed out: the reference components returned their verdict ("not every PDU came back") from
on_stop, which the manager rightly takes as "this stop failed, the component stays started".

What must hold now:
- stopping while traffic runs succeeds: no process fails at step "stop" and every instance ends
  RELEASED;
- an incomplete run is still not a success: the application component says so through its
  verdict (`<Component>_report_result`), and the report shows that reason;
- a stop that a component's on_stop really refuses, and a stop whose drain times out, are
  reported as such, with the instance and the cause, and the instance is released all the same.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from native_support import (REF_MODEL, REF_USER, REPO, SHOW_MODEL, SHOW_USER, generate, need_freertos, need_runtime,
                            run_json, wf)


def build(tmp: Path, model: Path, user_src: Path, deployment: str, patch=None) -> Path:
    out, user = tmp / deployment / "out", tmp / deployment / "user"
    shutil.copytree(user_src, user)
    if patch is not None:
        patch(user)
    generate(model, deployment, out, user)
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, f"wf build failed ({proc.returncode}):\n{proc.stdout[-3000:]}\n{proc.stderr[-6000:]}"
    return out


@pytest.fixture(scope="module")
def ref_linux(tmp_path_factory):
    need_runtime()
    return build(tmp_path_factory.mktemp("stop_ref_linux"), REF_MODEL, REF_USER, "host_linux")


@pytest.fixture(scope="module")
def ref_split(tmp_path_factory):
    need_freertos()
    return build(tmp_path_factory.mktemp("stop_ref_split"), REF_MODEL, REF_USER, "host_split")


@pytest.fixture(scope="module")
def show_split(tmp_path_factory):
    need_freertos()
    return build(tmp_path_factory.mktemp("stop_show_split"), SHOW_MODEL, SHOW_USER, "host_split")


def no_stop_failure(report: dict) -> None:
    """No process failed a life-cycle step; every instance of every process was released."""
    for pid, proc in report["processes"].items():
        result = proc.get("result") or {}
        assert "failed_step" not in result, (pid, proc.get("problem"), result.get("failed_detail"))
        assert "at step" not in (proc.get("problem") or ""), (pid, proc.get("problem"))
    states = {iid: inst.get("state") for iid, inst in report["summary"]["instances"].items()}
    assert states and all(s == "RELEASED" for s in states.values()), states
    assert report["summary"]["heap_violations"] == 0


def verdict_reasons(report: dict) -> list[str]:
    return [str((p.get("result") or {}).get("result_reason", "")) for p in report["processes"].values()
            if (p.get("result") or {}).get("result") == "failed"]


# --------------------------------------------------------------------------- symptom 2: timed runs

@pytest.mark.parametrize("which", ["ref_linux", "ref_split"])
def test_timed_run_of_the_reference_stops_cleanly_and_reports_an_incomplete_run(request, which):
    out = request.getfixturevalue(which)
    code, report = run_json(out, "--duration-ms", "100")
    no_stop_failure(report)
    # 2000 PDUs need at least 500 ms (4 per 1 ms tick): after 100 ms the run is incomplete,
    # which the application says through its verdict, not through a failed stop.
    assert code == 1 and report["ok"] is False
    app = report["summary"]["instances"]["app"]["properties"]
    assert app["pdus_ok"] < app["total_pdus"]
    reasons = verdict_reasons(report)
    assert any("incomplete" in r and f"of {app['total_pdus']} PDUs" in r for r in reasons), reasons
    problem = report["processes"]["apu_main"]["problem"]
    assert problem.startswith("a component declared the run failed") and "incomplete" in problem, problem


def test_timed_run_of_the_showcase_stops_cleanly(show_split):
    code, report = run_json(show_split, "--duration-ms", "100")
    no_stop_failure(report)
    # Stopped this early the modem may not have been switched on yet; if it was, the run is
    # incomplete and only its verdict says so.
    if not report["ok"]:
        assert code == 1
        reasons = verdict_reasons(report)
        assert reasons and all("incomplete" in r for r in reasons), reasons


# --------------------------------------------------------------------------- symptom 3: Ctrl+C

@pytest.mark.parametrize("which", ["ref_linux", "ref_split"])
def test_interrupted_run_stops_cleanly(request, which):
    out = request.getfixturevalue(which)
    env = dict(os.environ, PYTHONPATH=str(REPO / "host") + os.pathsep + os.environ.get("PYTHONPATH", ""))
    proc = subprocess.Popen([sys.executable, "-m", "wf", "run", str(out), "--json", "--set", "app.total_pdus=1000000"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=REPO)
    try:
        time.sleep(1.5)                       # traffic is running: a million PDUs take minutes
        proc.send_signal(signal.SIGINT)
        stdout, stderr = proc.communicate(timeout=120)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 130, stdout[-3000:] + stderr[-3000:]
    report = json.loads(stdout)
    no_stop_failure(report)
    assert any("incomplete" in r for r in verdict_reasons(report)), verdict_reasons(report)


# --------------------------------------------------------------------------- symptom 4: --cycle-component mac

def test_cycle_component_mac_fails_only_through_the_verdict(ref_linux):
    """The stop/start rounds of the MAC pass. PDUs sent to the stopped MAC are refused by its gate
    (documented) and AppSource does not send them again, so the run may end as a failed verdict
    (PDUs lost, or the window stalled until AppSource's own deadline), never as a failed stop."""
    code, report = run_json(ref_linux, "--cycle-component", "mac", "--set", "app.total_pdus=200", timeout=180)
    test = report["summary"]["component_test"]
    assert test["instance"] == "mac" and test["passed"] is True, test
    assert test["stops"] == 3 and test["stops_refused"] == 0 and test["calls_while_stopped"] == 0
    no_stop_failure(report)
    if not report["ok"]:
        reasons = verdict_reasons(report)
        assert reasons and all(("lost" in r or "timed out" in r or "incomplete" in r) for r in reasons), reasons


# --------------------------------------------------------------------------- diagnostics of a stop that fails

REFUSING_STOP = """
wf_status AppSource_on_stop(AppSource *self)
{
    (void)self;
    return WF_IO;   /* test: this component refuses every stop */
}
"""


def refuse_every_stop(user: Path) -> None:
    """AppSource_on_stop of the copy returns WF_IO; PhyLoopback's user test simulates a stuck call."""
    src = user / "AppSource" / "AppSource_linux_c.c"
    text = src.read_text()
    start = text.index("wf_status AppSource_on_stop(AppSource *self)")
    end = text.index("\n}\n", start) + 3
    src.write_text(text[:start] + REFUSING_STOP.lstrip("\n") + text[end:])
    test = user / "PhyLoopback" / "test_PhyLoopback.c"
    text = test.read_text()
    text = text.replace('#include "PhyLoopback_harness.h"',
                        '#include "PhyLoopback_harness.h"\n#include "PhyLoopback_internal.h"   /* test: a stuck call */', 1)
    text = text.replace("void PhyLoopback_user_tests(void)\n{", DRAIN_TEST + "\nvoid PhyLoopback_user_tests(void)\n{\n"
                        '    PhyLoopback_harness_run("stop_drain_timeout_is_reported", test_stop_drain_timeout);', 1)
    test.write_text(text)


DRAIN_TEST = """
/* test: a call into the instance that does not return (as if a handler were blocked). The stop
 * waits for it, gives up after the drain timeout, counts that, and leaves the instance working. */
static void test_stop_drain_timeout(void)
{
    PhyLoopback *self = PhyLoopback_harness_self();
    uint64_t begin;

    if (!WF_TEST_STATUS(PhyLoopback_harness_bring_up(), WF_OK)) {
        return;
    }
    atomic_fetch_add(&self->d->calls_in_progress, 1u);
    begin = wf_now_us();
    WF_TEST_STATUS(PhyLoopback_harness_component_stop(), WF_TIMEOUT);
    WF_TEST_CHECK(wf_now_us() - begin >= 900000u);
    WF_TEST_CHECK(PhyLoopback_harness_component()->state == WF_STATE_RUNNING);
    WF_TEST_CHECK(PhyLoopback_is_running(self));
    WF_TEST_CHECK(PhyLoopback_harness_stop_drain_timeouts() == 1u);
    WF_TEST_CHECK(PhyLoopback_harness_stops_refused() == 0u);
    atomic_fetch_sub(&self->d->calls_in_progress, 1u);
    WF_TEST_STATUS(PhyLoopback_harness_component_stop(), WF_OK);
    WF_TEST_CHECK(PhyLoopback_harness_stop_drain_timeouts() == 1u);
}
"""


@pytest.fixture(scope="module")
def refusing(tmp_path_factory):
    need_runtime()
    return build(tmp_path_factory.mktemp("stop_refusing"), REF_MODEL, REF_USER, "host_linux", patch=refuse_every_stop)


def test_a_stop_refused_by_on_stop_is_reported_with_instance_and_cause(refusing):
    code, report = run_json(refusing, "--duration-ms", "100")
    assert code == 1 and report["ok"] is False
    result = report["processes"]["apu_main"]["result"]
    assert result["failed_step"] == "stop" and result["error"] == "io"
    assert result["failed_detail"] == "app: on_stop refused the stop (io)"
    problem = report["processes"]["apu_main"]["problem"]
    assert problem == "status failed at step stop (io): app: on_stop refused the stop (io)", problem
    app = report["summary"]["instances"]["app"]
    assert app["stops_refused"] == 1 and app["stop_drain_timeouts"] == 0
    # released all the same: a refused stop does not block the shutdown
    assert {i["state"] for i in report["summary"]["instances"].values()} == {"RELEASED"}
    log = report["processes"]["apu_main"]["log"] + report["processes"]["apu_main"]["stderr"]
    assert any("app: on_stop refused the stop (io); the instance stays started" in line for line in log), log
    text = wf("run", refusing, "--duration-ms", "100")
    assert "at step stop (io): app: on_stop refused the stop (io)" in text.stdout, text.stdout


def test_a_stop_drain_timeout_is_counted_and_logged(refusing):
    exe = refusing / "build" / "test_PhyLoopback"
    proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-4000:]
    assert "[  OK  ] PhyLoopback.stop_drain_timeout_is_reported" in out, out[-4000:]
    # the harness instance is called "uut"
    assert "uut: stop given up: 1 call(s) of the instance still running after 1000 ms" in out, out[-4000:]
