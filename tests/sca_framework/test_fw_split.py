"""WP-F: multi-node control plane (APU <-> R5), host simulation.

Generation: which deployments get the control-link proxies and `sca_split_demo`, and which
processes get the control agent (`--control`). Build and run: `wf generate` + `wf build --strict`
of `host_split`, then the RTOS-simulator process with `--control` and `sca_split_demo` under one
WF_RUN_ID: the DomainManager has two DeviceManagers, and the facade drives the remote component
through `RemoteResource` (initialize, configure, query, start, stop) with no heap violation in
either process.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
import uuid

import pytest

from fw_support import CASES, CASE_IDS, REF_MODEL, SHOWCASE_MODEL, has_split_demo, load_ir, need_build_tools, plan_files, steps, wf

SPLIT_FILES = ("framework/include/wf_sca/RemoteResource.hpp", "framework/src/RemoteResource.cpp",
               "framework/demo/sca_split_demo.cpp")


# --------------------------------------------------------------------------- generation

@pytest.mark.parametrize("label,model,deployment", CASES, ids=CASE_IDS)
def test_split_files_only_for_a_linux_plus_rtos_simulator_deployment(label, model, deployment):
    files = plan_files(model, deployment)
    ir = load_ir(model, deployment)
    present = [f for f in SPLIT_FILES if f in files]
    if has_split_demo(ir):
        assert present == list(SPLIT_FILES)
        cmake = files["framework/CMakeLists.txt"]
        assert "add_executable(sca_split_demo" in cmake and "wf_link_strict(sca_split_demo)" in cmake
        assert "src/RemoteResource.cpp" in cmake
    else:
        assert present == []
        assert "sca_split_demo" not in files.get("framework/CMakeLists.txt", "")


def test_showcase_split_demo_text():
    files = plan_files(SHOWCASE_MODEL, "host_split")
    demo = files["framework/demo/sca_split_demo.cpp"]
    assert "@" not in demo.replace("@brief", "")   # every placeholder filled in
    # the demo uses the library's proxies (wf_sca/RemoteControl.hpp), created by attachRemoteProcesses
    assert 'fw::remoteProxy("modem")' in demo and "fw::attachRemoteProcesses(" in demo
    assert '{"rpu_main", "rpu"},' in files["framework/src/remote_control.cpp"]
    # a configurable scalar property of the remote component, written with a new value
    assert "total_frames" in demo and "ulong_value" in demo
    header = files["framework/include/wf_sca/RemoteResource.hpp"]
    for iface in ("CF::LifeCycle", "CF::ControllableInterface", "CF::PropertySet", "CF::TestableInterface"):
        assert iface in header
    assert "hardware-dependent" in header


def _native_files(model, deployment):
    from wf.generators import native
    arts = native.plan(load_ir(model, deployment)) if hasattr(native, "plan") else None
    if arts is None:
        pytest.skip("the native backend has no plan() entry")
    return {a.path: a.content for a in arts}


@pytest.mark.parametrize("deployment,agent", [("host_split", True), ("host_linux", False), ("zcu102", False)])
def test_control_agent_only_in_rtos_simulator_processes(deployment, agent):
    files = _native_files(REF_MODEL, deployment)
    mains = {p: t for p, t in files.items() if p.endswith("/wf_main.c")}
    assert mains
    for path, text in mains.items():
        has = "WP-F hook" in text
        assert has == (agent and "/rpu_main/" in path), path
        if has:
            assert '"--control"' in text and "wf_ctl_agent_poll" in text and '"rpu"' in text


# --------------------------------------------------------------------------- build and run

def _build(tmp, model):
    need_build_tools()
    out = tmp / "out"
    proc = wf("generate", model, "--deployment", "host_split", "--out", out)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    proc = wf("build", out, "--strict", "--jobs", "2")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-6000:]
    build = out / "build"
    demo = [p for p in build.rglob("sca_split_demo") if p.is_file() and os.access(p, os.X_OK)]
    rpu = [p for p in build.rglob("wf_rpu_main") if p.is_file() and os.access(p, os.X_OK)]
    assert len(demo) == 1 and len(rpu) == 1, (demo, rpu)
    return demo[0], rpu[0], out


def _run(demo, rpu, *rpu_args):
    env = dict(os.environ, WF_RUN_ID=f"wpf-{uuid.uuid4().hex[:10]}")
    remote = subprocess.Popen([str(rpu), "--control", *rpu_args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, env=env, cwd=rpu.parent)
    try:
        time.sleep(0.2)
        proc = subprocess.run([str(demo)], capture_output=True, text=True, timeout=120, env=env, cwd=demo.parent)
        remote_out, _ = remote.communicate(timeout=60)
    finally:
        if remote.poll() is None:
            remote.kill()
            remote.communicate()
    lines = (proc.stdout + proc.stderr).splitlines()
    results = [ln for ln in lines if ln.startswith("SCA_SPLIT_DEMO_RESULT ")]
    assert len(results) == 1, "\n".join(lines[-40:])
    remote_results = [ln for ln in remote_out.splitlines() if ln.startswith("WF_RESULT ")]
    assert len(remote_results) == 1, remote_out[-3000:]
    return (proc.returncode, lines, json.loads(results[0][len("SCA_SPLIT_DEMO_RESULT "):]), remote.returncode,
            json.loads(remote_results[0][len("WF_RESULT "):]))


@pytest.fixture(scope="module", params=[SHOWCASE_MODEL, REF_MODEL], ids=["sca_showcase", "ref_waveform"])
def built(request, tmp_path_factory):
    return _build(tmp_path_factory.mktemp(f"split_{request.param.parent.name}"), request.param)


def test_split_demo_drives_the_remote_component(built):
    demo, rpu, _ = built
    code, lines, result, remote_code, remote = _run(demo, rpu)
    listed = steps(lines)
    failed = [s for s in listed if not s[2]]
    assert code == 0 and not failed, "\n".join(lines[-40:])
    assert result["status"] == "ok" and result["failed"] == 0 and result["heap_violations"] == 0
    assert result["heap_guard"] is True and result["device_managers"] == 2
    titles = [t for _, t, _ in listed]

    def has(prefix):
        return any(t.startswith(prefix) for t in titles)

    assert any(t.startswith("DomainManager has 2 DeviceManagers") for t in titles)
    assert any("registerComponent(DeviceManager" in t and "over the control link" in t for t in titles)
    assert has("registration over the control link: process rpu_main, domain rpu")
    for op in ("configure(", "query(", "runTest("):
        assert any(t.startswith("RemoteResource(") and f").{op}" in t for t in titles), op
    # the facade's own calls reach the remote component through its proxy (one call each)
    assert has("ApplicationFactory.create initialized ") and any("through its RemoteResource proxy" in t
                                                                 for t in titles)
    assert any(t.startswith("ApplicationManager.start -> OK") and "RUNNING in rpu_main (one call" in t for t in titles)
    assert any(t.startswith("ApplicationManager.stop -> OK: every component stopped") for t in titles)
    assert any(t.startswith("ApplicationManager.releaseObject -> OK") and "released through its proxy" in t
               for t in titles)
    assert any("refused" in t and "configure(no_such_property)" in t for t in titles)
    assert any("on rpu_main refused" in t for t in titles)
    assert any("shutdown of the remote run" in t for t in titles)
    assert any(t.startswith("DomainManager.unregisterComponent(DeviceManager") and "1 left" in t for t in titles)
    # the waveform ran across the domains: the facade created and started the local application, the
    # remote component was started through its proxy, and its counter moved (read over the link)
    for prefix in ("DomainManager.installApplication", "ApplicationFactory.create", "ApplicationManager.start",
                   "traffic across the domains", "ApplicationManager.stop", "ApplicationManager.releaseObject",
                   "DomainManager.uninstallApplication"):
        assert has(prefix), prefix
    # the remote process: ended in order by the framework, no heap violation, the value written
    assert remote_code == 0 and remote["status"] == "ok" and remote["heap_violations"] == 0
    assert remote["heap_guard"] is True
    (inst,) = remote["instances"].values()
    assert inst["state"] == "RELEASED"
    queried = [t for t in titles if ").query(" in t and "(was" in t]
    assert queried and "value" in queried[0]
    if "modem" in remote["instances"]:   # the showcase: every frame of the new total came back
        props = remote["instances"]["modem"]["properties"]
        assert props["total_frames"] == 401 and props["frames_ok"] == 401, props


def test_split_demo_fails_cleanly_without_the_remote_process(built):
    """No agent answers: the control link times out, the demo says so and exits 1 (no hang)."""
    demo, _, _ = built
    env = dict(os.environ, WF_RUN_ID=f"wpf-none-{uuid.uuid4().hex[:8]}")
    proc = subprocess.run([str(demo)], capture_output=True, text=True, timeout=120, env=env, cwd=demo.parent)
    lines = (proc.stdout + proc.stderr).splitlines()
    assert proc.returncode == 1
    result = [ln for ln in lines if ln.startswith("SCA_SPLIT_DEMO_RESULT ")]
    assert len(result) == 1 and json.loads(result[0].split(" ", 1)[1])["status"] == "failed"


# --------------------------------------------------------------------------- phase 2: the facade routes

@pytest.mark.parametrize("deployment,count", [("host_split", 1), ("host_linux", 0)])
def test_remote_control_is_generated_for_every_deployment(deployment, count):
    """RemoteControl.hpp / remote_control.cpp are part of the library: stubs without a remote process."""
    files = plan_files(REF_MODEL, deployment)
    source = files["framework/src/remote_control.cpp"]
    assert f"#define WF_SCA_REMOTE_PROCESSES {count}" in source
    assert "src/remote_control.cpp" in files["framework/CMakeLists.txt"]
    framework = files["framework/src/Framework.cpp"]
    # create() initializes, start/stop and releaseObject go through the proxies when attached
    for call in ("remoteLifecycle(entry.identifier, LifecycleOp::INITIALIZE)", "startAcrossProcesses(",
                 "stopAcrossProcesses(", "releaseRemoteComponents("):
        assert call in framework, call
    main = [t for p, t in files.items() if p.startswith("framework/main/") and p.endswith("_sca_main.cpp")]
    if main:
        assert "fw::attachRemoteProcesses(" in main[0] and "fw::waitAcrossProcesses(" in main[0]


def test_wf_run_sca_drives_the_remote_process_through_the_facade(built):
    """`wf run --sca` on host_split: the Linux process runs as wf_<process>_sca, the RTOS-simulator process
    with --control; one ApplicationManager.start starts both, and the remote components' proxy calls
    are reported with the adapter calls."""
    demo, rpu, out = built
    proc = wf("run", out, "--sca", "--json", timeout=300)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["ok"]
    procs = report["processes"]
    remote = procs["rpu_main"]
    # it ends on the facade's SHUTDOWN; wf run's SIGTERM after the facade's exit may still reach it
    assert remote["sca_control"] is True and remote["ok"] and remote["exit_code"] == 0
    assert any("the framework drives the components" in ln for ln in remote["log"])
    rres = remote["result"]
    assert rres["status"] == "ok" and rres["heap_violations"] == 0
    assert all(i["state"] == "RELEASED" for i in rres["instances"].values())
    (facade_pid,) = [pid for pid, p in procs.items() if p["result"] and "sca" in p["result"]]
    facade = procs[facade_pid]
    assert facade["sca_control"] is False and facade["result"]["status"] == "ok"
    assert facade["result"]["heap_violations"] == 0
    calls = facade["result"]["sca"]["adapter_calls"]
    for instance in rres["instances"]:
        assert calls[instance] == {"adapter": True, "remote": True, "initialize": 1, "start": 1, "stop": 1,
                                   "release": 1}, calls
    local = [k for k, v in calls.items() if not v.get("remote")]
    assert local and all(calls[k]["start"] == 1 and calls[k]["stop"] == 1 for k in local), calls
