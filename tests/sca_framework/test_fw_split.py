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
import re   # SCA-REST hook
import signal
import subprocess
import sys
import time
import uuid

import pytest

from fw_support import REPO, CASES, CASE_IDS, REF_MODEL, SHOWCASE_MODEL, has_split_demo, load_ir, need_build_tools, plan_files, steps, wf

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


def _run(demo, rpu, *rpu_args, remote_log=None):
    """remote_log: a list that receives the remote process's output lines (phase 3)."""
    env = dict(os.environ, WF_RUN_ID=f"wpf-{uuid.uuid4().hex[:10]}")
    env.pop("WF_CTL_LOSS_MS", None)   # the defaults
    env.pop("WF_CTL_ABANDON_MS", None)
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
    if remote_log is not None:
        remote_log.extend(remote_out.splitlines())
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
    # a zero-length query: every property of kind query, the value written before among them
    assert any(t.startswith("RemoteResource(") and ").query() every property -> OK" in t for t in titles)
    assert any(").query() every property with room for 1 ->" in t for t in titles)
    assert any(").query() every property on rpu_main refused -> INVALID_OBJECT_REFERENCE" in t for t in titles)
    assert any("on rpu_main refused" in t for t in titles)
    assert any("shutdown of the remote run" in t for t in titles)
    assert any(t.startswith("DomainManager.unregisterComponent(DeviceManager") and "1 left" in t for t in titles)
    # the waveform ran across the domains: the facade created and started the local application, the
    # remote component was started through its proxy, and its counter moved (read over the link)
    for prefix in ("DomainManager.installApplication", "ApplicationFactory.create", "ApplicationManager.start",
                   "traffic across the domains", "ApplicationManager.stop", "ApplicationManager.releaseObject",
                   "DomainManager.uninstallApplication"):
        assert has(prefix), prefix
    # SCA-REST hook: every DeviceManager deploys the platform devices of its DCD (deployPlatformDevices): the
    # board aggregate once, and each CPU domain's executable device through its platform component factory,
    # the rpu one as child of the board of the other DCD (Composite_DEVICE_IOR across DeviceManagers)
    deployed = [re.match(r"DeviceManager\((\w+)\)\.deployPlatformDevices -> OK: registeredDevices (.+)$", t)
                for t in titles]
    deployed = {m.group(1): m.group(2).split(", ") for m in deployed if m}
    assert len(deployed) == 2, titles
    names = [n for devices in deployed.values() for n in devices]
    assert sum(n.endswith("_board_device") for n in names) == 1, deployed
    assert all(any(n.endswith("_executable_device") for n in devices) for devices in deployed.values()), deployed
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


# --------------------------------------------------------------------------- a process dies mid-run

def _sca_main_of(out):
    found = [p for p in (out / "build").rglob("wf_*_sca") if p.is_file() and os.access(p, os.X_OK)]
    assert len(found) == 1, found
    return found[0]


def _wait_for(path, text, timeout_s=60.0):
    limit = time.monotonic() + timeout_s
    while time.monotonic() < limit:
        if path.exists() and text in path.read_text(errors="replace"):
            return True
        time.sleep(0.02)
    return False


def _result(path):
    lines = [ln for ln in path.read_text(errors="replace").splitlines() if ln.startswith("WF_RESULT ")]
    assert len(lines) == 1, path.read_text(errors="replace")[-3000:]
    return json.loads(lines[0][len("WF_RESULT "):])


def _remove_shm(run_id):
    shm = "/dev/shm"
    if os.path.isdir(shm):
        for name in os.listdir(shm):
            if name.endswith("." + run_id):
                try:
                    os.unlink(os.path.join(shm, name))
                except OSError:
                    pass


def _long_run(rpu):
    """A run that does not end on its own: the component that ends it (the showcase's modem in the
    RTOS process, the reference waveform's app source in the Linux process) gets a huge total.
    (process, spec): process "rpu" or "facade"."""
    if "sca_showcase" in str(rpu):
        return "rpu", "modem.total_frames=100000000"
    return "facade", "app.total_pdus=100000000"


def _start_pair(tmp_path, built, times=None):
    """Both processes get the --set, as `wf run` gives it: create() configures the remote components with the
    assembly's values, and the facade then forwards the --set for a remote one through its proxy.
    times: {"WF_CTL_LOSS_MS": ..., "WF_CTL_ABANDON_MS": ...} for both processes (phase 3)."""
    demo, rpu, out = built
    run_id = f"wpfk{uuid.uuid4().hex[:10]}"
    env = dict(os.environ, WF_RUN_ID=run_id, **(times or {}))
    for name in ("WF_CTL_LOSS_MS", "WF_CTL_ABANDON_MS"):
        if not times or name not in times:
            env.pop(name, None)
    files = {name: tmp_path / f"{name}.out" for name in ("rpu", "facade")}
    handles = {name: open(path, "w") for name, path in files.items()}
    _, spec = _long_run(rpu)
    remote = subprocess.Popen([str(rpu), "--control", "--set", spec],
                              stdout=handles["rpu"], stderr=subprocess.STDOUT, env=env, cwd=tmp_path)
    facade = subprocess.Popen([str(_sca_main_of(out)), "--set", spec],
                              stdout=handles["facade"], stderr=subprocess.STDOUT, env=env, cwd=tmp_path)
    return run_id, remote, facade, files, handles


def _end_pair(run_id, procs, handles):
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    for handle in handles.values():
        handle.close()
    _remove_shm(run_id)


SHORT_TIMES = {"WF_CTL_LOSS_MS": "1000", "WF_CTL_ABANDON_MS": "2500"}


@pytest.mark.parametrize("times", [None, SHORT_TIMES], ids=["default_times", "short_times"])
def test_facade_fails_cleanly_when_the_remote_process_dies(built, tmp_path, times):
    """The RTOS-simulator process is killed while the waveform runs: the facade's process notices it
    (no heartbeat on the control link) within seconds, fails the run at the step `wait`, still stops and
    releases its own components, and reports the lost link; no heap violation."""
    run_id, remote, facade, files, handles = _start_pair(tmp_path, built, times)
    try:
        assert _wait_for(files["facade"], "SCA ApplicationManager.start: ok"), files["facade"].read_text()[-3000:]
        time.sleep(0.3)
        remote.kill()
        remote.wait()
        begin = time.monotonic()
        code = facade.wait(timeout=60)
        elapsed = time.monotonic() - begin
    finally:
        _end_pair(run_id, (remote, facade), handles)
    log = files["facade"].read_text(errors="replace")
    assert code == 1, log[-3000:]
    # the heartbeat (WF_CTL_LOSS_MS, 2 s by default) or one call timeout (at least 2 s), not a hang
    assert elapsed < (15.0 if times is None else 5.0), elapsed
    result = _result(files["facade"])
    assert result["status"] == "failed" and result["failed_step"] == "wait" and result["error"] == "unavailable"
    assert result["heap_guard"] is True and result["heap_violations"] == 0
    assert "remote process is gone" in result["sca"]["reason"]
    (link,) = result["sca"]["remote_processes"].values()
    assert link["lost"] is True and link["peer_state"] == "peer_lost"
    assert link["loss_ms"] == (2000 if times is None else int(times["WF_CTL_LOSS_MS"]))
    assert link["call_timeout_ms"] == max(link["loss_ms"], 2000)
    if _long_run(built[1])[0] == "rpu":
        # the showcase: the facade's own components stopped and released in order. (The reference
        # waveform's app source refuses a stop from outside before its last PDU came back: its
        # on_stop gives the verdict, so it stays RUNNING by design.)
        assert all(inst["state"] == "RELEASED" for inst in result["instances"].values())


@pytest.mark.parametrize("times", [None, SHORT_TIMES], ids=["default_times", "short_times"])
def test_remote_process_ends_its_run_when_the_facade_dies(built, tmp_path, times):
    """The facade's process is killed while the waveform runs: the remote agent sees the framework's
    heartbeat stop, ends the run after WF_CTL_ABANDON_MS (10 s by default, or the environment's), stops and
    releases its components itself and reports the failure; no heap violation."""
    run_id, remote, facade, files, handles = _start_pair(tmp_path, built, times)
    try:
        assert _wait_for(files["facade"], "SCA ApplicationManager.start: ok"), files["facade"].read_text()[-3000:]
        time.sleep(0.3)
        facade.kill()
        facade.wait()
        begin = time.monotonic()
        code = remote.wait(timeout=60)
        elapsed = time.monotonic() - begin
    finally:
        _end_pair(run_id, (remote, facade), handles)
    log = files["rpu"].read_text(errors="replace")
    assert code == 1, log[-3000:]
    if times is None:
        assert 9.0 <= elapsed < 30.0, elapsed   # WF_CTL_ABANDON_MS = 10 s after the last beat
        assert "(peer lost after 2000 ms, abandoned after 10000 ms)" in log
    else:   # 2.5 s after the last beat, well before the default
        assert 2.2 <= elapsed < 8.0, elapsed
        assert "(peer lost after 1000 ms, abandoned after 2500 ms)" in log
    assert "the framework's process is gone" in log
    result = _result(files["rpu"])
    assert result["status"] == "failed" and result["failed_step"] == "wait" and result["error"] == "unavailable"
    assert result["heap_guard"] is True and result["heap_violations"] == 0
    assert all(inst["state"] == "RELEASED" for inst in result["instances"].values())


def test_wf_run_sca_reports_a_remote_process_killed_mid_run(built):
    """`wf run --sca` on host_split, the RTOS-simulator process killed mid-run: the run fails, the facade's
    process still ends in order within the stop grace (not killed), with no heap violation."""
    demo, rpu, out = built
    _, spec = _long_run(rpu)   # wf run gives --set to every process; the one that hosts the instance applies it
    cmd = [sys.executable, "-m", "wf", "run", str(out), "--sca", "--json", "--timeout-s", "120", "--set", spec]
    env = dict(os.environ, PYTHONPATH=str(REPO / "host"))
    runner = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    killed = False
    try:
        limit = time.monotonic() + 60
        while not killed and time.monotonic() < limit and runner.poll() is None:
            for pid in _pids_of(rpu):
                time.sleep(1.5)   # the facade attaches and starts the application meanwhile
                os.kill(pid, signal.SIGKILL)
                killed = True
                break
            time.sleep(0.05)
        stdout, stderr = runner.communicate(timeout=120)
    finally:
        if runner.poll() is None:
            runner.kill()
            runner.communicate()
    assert killed, "the RTOS-simulator process never appeared"
    report = json.loads(stdout)
    assert report["ok"] is False
    remote = report["processes"]["rpu_main"]
    assert remote["ok"] is False and remote["sca_control"] is True
    (facade_pid,) = [pid for pid, p in report["processes"].items() if pid != "rpu_main" and p["primary"]]
    facade = report["processes"][facade_pid]
    assert facade["stopped_by"] != "kill" and "did not stop" not in str(facade["problem"]), facade["problem"]
    result = facade["result"]
    assert result is not None and result["status"] == "failed" and result["heap_violations"] == 0, result


def _pids_of(exe):
    """Processes running the executable `exe` (Linux /proc)."""
    found = []
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                if os.readlink(f"/proc/{entry}/exe") == str(exe):
                    found.append(int(entry))
            except OSError:
                pass
    return found


def test_wf_run_sca_on_three_processes(tmp_path):
    """The reference waveform's host_full: the Linux process under the facade, the RTOS-simulator
    process driven over the control link, the FPGA simulation process as it is."""
    import shutil
    if shutil.which("verilator") is None:
        pytest.skip("host_full needs verilator for its FPGA simulation process")
    need_build_tools()
    out = tmp_path / "out"
    proc = wf("generate", REF_MODEL, "--deployment", "host_full", "--out", out)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    proc = wf("build", out, "--strict", "--jobs", "2")
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-6000:]
    proc = wf("run", out, "--sca", "--json", timeout=300)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["ok"]
    procs = report["processes"]
    assert procs["rpu_main"]["sca_control"] is True and procs["rpu_main"]["result"]["status"] == "ok"
    assert [pid for pid, p in procs.items() if p["sca_control"]] == ["rpu_main"]
    facade = procs["apu_main"]["result"]
    assert facade["status"] == "ok" and facade["heap_violations"] == 0
    assert facade["sca"]["adapter_calls"]["mac"] == {"adapter": True, "remote": True, "initialize": 1, "start": 1,
                                                    "stop": 1, "release": 1}
    assert facade["sca"]["remote_processes"]["rpu_main"]["lost"] is False


def test_facade_refuses_a_remote_process_without_control(built, tmp_path):
    """The RTOS-simulator process runs as usual (no --control): the data links come up, but no agent
    answers on the control link, so the facade's process fails at attachRemoteProcesses (after the peer
    wait) and ends in order, with no heap violation."""
    demo, rpu, out = built
    run_id = f"wpfn{uuid.uuid4().hex[:10]}"
    env = dict(os.environ, WF_RUN_ID=run_id)
    remote = subprocess.Popen([str(rpu), "--duration-ms", "60000", "--quiet"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env=env, cwd=tmp_path)
    try:
        proc = subprocess.run([str(_sca_main_of(out)), "--quiet"], capture_output=True, text=True, timeout=120,
                              env=env, cwd=tmp_path)
    finally:
        remote.kill()
        remote.wait()
        _remove_shm(run_id)
    assert proc.returncode == 1, proc.stdout[-3000:] + proc.stderr[-3000:]
    lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("WF_RESULT ")]
    assert len(lines) == 1, proc.stdout[-3000:]
    result = json.loads(lines[0][len("WF_RESULT "):])
    assert result["status"] == "failed" and result["failed_step"] == "attachRemoteProcesses"
    assert result["error"] == "timeout" and "--control" in result["sca"]["reason"]
    assert result["heap_violations"] == 0
    (link,) = result["sca"]["remote_processes"].values()
    assert link["sent"] == 0
