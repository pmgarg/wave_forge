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
import xml.etree.ElementTree as ET   # SCA-LAST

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


@pytest.mark.parametrize("model", [SHOWCASE_MODEL, REF_MODEL], ids=["sca_showcase", "ref_waveform"])
def test_split_demo_registers_through_the_dcd(model):
    """SCA-LAST: every DeviceManager of sca_split_demo finds the DomainManager through its DCD's
    domainmanager (resolve_initial_reference, bound under the domain's name), as sca_demo and sca_main do;
    no direct registerComponent call is left. Each DCD of the deployment has its reference."""
    files = plan_files(model, "host_split")
    demo = files["framework/demo/sca_split_demo.cpp"]
    assert '#include "wf_sca/DomainRegistration.hpp"' in demo
    assert "fw::bindDomainManager(g_domain)" in demo and "fw::registerWithDomainManager(*manager)" in demo
    assert "g_domain.registerComponent(" not in demo and "->registerComponent(" not in demo
    table = files["framework/src/DomainRegistration.cpp"]
    for name, text in files.items():
        if name.endswith(".dcd.xml") and "/" not in name:
            ref = ET.fromstring(text).find("domainmanager")
            assert ref.get("type") == "resolve_initial_reference"
            assert f'"{name}", "resolve_initial_reference", "{ref.get("name")}"}}' in table, name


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

def _build(tmp, model, deployment="host_split"):
    need_build_tools()
    out = tmp / "out"
    proc = wf("generate", model, "--deployment", deployment, "--out", out)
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
    # SCA-LAST: the DomainManager bound as an initial reference; both managers find it through their DCD
    assert has("InitialReferences.bind(") and any(t.endswith(", DomainManager) -> OK") for t in titles)
    found = [i for i, line in enumerate(lines) if "] DomainManager.registerComponent(DeviceManager" in line]
    assert len(found) == 2 and all(re.search(r"\) -> OK\s+OK$", lines[i]) for i in found), [lines[i] for i in found]
    assert all(re.fullmatch(r"domain \w+; found through its DCD's domainmanager \(resolve_initial_reference \w+\)",
                            lines[i + 1].strip()) for i in found), [lines[i + 1] for i in found]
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


# --------------------------------------------------------------------------- phase 3: create configures and
# connects the remote components; the control link's liveness times at run time

_SCALARS = ("u8", "u16", "u32", "u64", "i8", "i16", "i32", "i64", "bool", "f32", "f64")
_TABLE_LINE = re.compile(r"const [\w:]+ k_remote_value_(\d+) = ([^;]+);   // (\w+)\.(\w+)$", re.M)


def _remote_table(source):
    """{(instance, property): C++ literal} of the generated remote property table."""
    return {(m.group(3), m.group(4)): m.group(2) for m in _TABLE_LINE.finditer(source)}


def _literal(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return f"{value}u" if isinstance(value, int) and value >= 0 else str(value)


@pytest.mark.parametrize("model", [SHOWCASE_MODEL, REF_MODEL], ids=["sca_showcase", "ref_waveform"])
def test_remote_property_table_holds_the_assemblys_values(model):
    """create() configures the remote components as the local ones: the table remote_control.cpp gives it
    holds each configure-kind, readwrite, scalar property of the components of the RTOS-simulator
    process, with the SAD-effective value of the IR (not the PRF default)."""
    ir = load_ir(model, "host_split")
    remote = {i for p in ir["processes"] if p["execution"] == "freertos_posix_sim" for i in p["instances"]}
    expected = {}
    for inst in ir["instances"]:
        if inst["id"] not in remote:
            continue
        for prop in inst["properties"]:
            kinds = prop.get("kinds") or (["configure", "query"] if prop["access"] == "readwrite" else ["query"])
            if "configure" in kinds and prop["access"] == "readwrite" and prop["type"] in _SCALARS:
                expected[(inst["id"], prop["id"])] = prop["value"]
    files = plan_files(model, "host_split")
    table = _remote_table(files["framework/src/remote_control.cpp"])
    assert expected and set(table) == set(expected), (table, expected)
    for key, value in expected.items():
        if isinstance(value, (bool, int)):
            assert table[key] == _literal(value), (key, table[key], value)
    # the assembly overrides the PRF default of the property the demo checks after create
    demo = files["framework/demo/sca_split_demo.cpp"]
    (prop,) = re.findall(r"query\((\w+)\) after create", demo)
    ((inst, _),) = [k for k in table if k[1] == prop]
    (comp,) = [c for c in ir["components"] if c["id"] == next(i for i in ir["instances"] if i["id"] == inst)["component"]]
    default = next(p for p in comp["properties"] if p["id"] == prop).get("default")
    assert expected[(inst, prop)] != default, "the demo's property must have a SAD value other than its default"
    assert f"before == {table[(inst, prop)]}," in demo


def test_remote_property_table_is_empty_without_a_remote_process():
    files = plan_files(REF_MODEL, "host_linux")
    source = files["framework/src/remote_control.cpp"]
    assert "WF_SCA_REMOTE_PROPERTY_COUNT" not in source or "#define WF_SCA_REMOTE_PROPERTY_COUNT 0" in source
    assert not _remote_table(source)


def test_framework_routes_configure_and_connections_of_remote_components():
    files = plan_files(SHOWCASE_MODEL, "host_split")
    framework = files["framework/src/Framework.cpp"]
    for call in ("remoteConfigureFromTable(entry.identifier", "connectAcrossProcesses(*app, c, true)",
                 "connectAcrossProcesses(*app, c, false)", "connectedAcrossProcesses(", "remoteConnectionEnd("):
        assert call in framework, call
    # a failed remote configure ends create with CREATE_APPLICATION_ERROR, after the teardown
    header = files["framework/include/wf_sca/RemoteResource.hpp"]
    for name in ("connectUsesPorts", "disconnectPorts", "getProvidesPorts", "lastInvalidConnection"):
        assert name in header, name
    main = [t for p, t in files.items() if p.startswith("framework/main/") and p.endswith("_sca_main.cpp")]
    assert main and "forward_remote_override(" in main[0] and '"controlTimes"' in main[0]


def test_control_times_of_wf_run():
    """`wf run --sca`: the option, else the environment variable, else the runtime's default; the
    runtime's own rule for a value (decimal digits only, 1..86400000 ms)."""
    from wf import buildsys
    defaults = buildsys.control_times(environ={})
    assert defaults == {"loss_ms": 2000, "abandon_ms": 10000}
    assert buildsys.control_times(environ={"WF_CTL_LOSS_MS": "750", "WF_CTL_ABANDON_MS": ""}) == {
        "loss_ms": 750, "abandon_ms": 10000}
    assert buildsys.control_times(300, None, environ={"WF_CTL_LOSS_MS": "750", "WF_CTL_ABANDON_MS": "4000"}) == {
        "loss_ms": 300, "abandon_ms": 4000}
    assert buildsys.control_times(None, 86400000, environ={})["abandon_ms"] == 86400000
    for bad in ("0", "-1", "12x", " 5", "1.5", "86400001", "0000000001", "١٢٣"):
        with pytest.raises(buildsys.BuildsysError) as err:
            buildsys.control_times(environ={"WF_CTL_ABANDON_MS": bad})
        assert err.value.code == 2 and "WF_CTL_ABANDON_MS" in str(err.value), bad
    for bad in (0, -5, 86400001):
        with pytest.raises(buildsys.BuildsysError) as err:
            buildsys.control_times(bad, None, environ={})
        assert err.value.code == 2 and "--control-loss-ms" in str(err.value)
    import argparse
    assert buildsys.control_ms_arg("1") == 1 and buildsys.control_ms_arg("86400000") == 86400000
    for bad in ("0", "abc", "", "86400001", "+5"):
        with pytest.raises(argparse.ArgumentTypeError):
            buildsys.control_ms_arg(bad)


# --- built


def _demo_property(out):
    """(instance, property, SAD literal value) the split demo checks after create, from the generated sources."""
    gen = out / "gen" / "sca" / "framework"
    demo = (gen / "demo" / "sca_split_demo.cpp").read_text()
    table = _remote_table((gen / "src" / "remote_control.cpp").read_text())
    (prop,) = re.findall(r"query\((\w+)\) after create", demo)
    ((inst, _),) = [k for k in table if k[1] == prop]
    return inst, prop, table[(inst, prop)]


def test_create_applies_the_assembly_values_to_the_remote_component(built):
    """The remote process starts with another value (--set): ApplicationFactory.create configures the
    remote component over the control link with the assembly's value, as it does for the local ones.
    The same run checks the remote PortAccessor (connect/disconnect at every end, its refusals) and that
    the remote process runs with the default control-link times."""
    demo, rpu, out = built
    inst, prop, sad = _demo_property(out)
    other = int(sad.rstrip("u")) + 3
    log = []
    code, lines, result, remote_code, remote = _run(demo, rpu, "--set", f"{inst}.{prop}={other}", remote_log=log)
    listed = steps(lines)
    assert code == 0 and not [s for s in listed if not s[2]], "\n".join(lines[-50:])
    titles = [t for _, t, _ in listed]
    after = [re.match(rf"RemoteResource\({inst}\)\.query\({prop}\) after create -> OK, value (\S+) ", t)
             for t in titles]
    (value,) = [m.group(1) for m in after if m]
    assert value == sad.rstrip("u") and value != str(other)
    assert "(peer lost after 2000 ms, abandoned after 10000 ms)" in "\n".join(log)
    assert remote_code == 0 and remote["heap_violations"] == 0
    # connections with an end in the remote process: switched at every end over the control link
    source = (out / "gen" / "sca" / "framework" / "demo" / "sca_split_demo.cpp").read_text()
    if "#define WF_SPLIT_HAS_CONNECTION 1" in source:
        (cid,) = re.findall(r'const char \*id = "(\w+)";', source)
        assert any(t.startswith(f"ApplicationManager.disconnect({cid}) -> OK") for t in titles), titles
        assert any(t.startswith(f"ApplicationManager.connect({cid}) -> OK: at both ends") for t in titles)
        assert any(f").disconnectPorts / connectUsesPorts({cid}) -> OK / OK" in t for t in titles)
        assert any(re.search(r"\)\.getProvidesPorts\(\) -> OK: [1-9]\d* provides port\(s\)", t) for t in titles)
        assert any("connectUsesPorts(new id ->" in t and "refused -> INVALID_PORT, errorCode 1" in t for t in titles)
        assert any(t.endswith("errorCode: unknown port 3, provides port 3, empty id 2, not the peer 1, unknown "
                              "connection 2, uses port 3, null sequence 6") for t in titles), titles
        zero = [re.search(r"disconnectPorts\(\) zero length -> OK: (\d+) of (\d+) connection\(s\) cut at every end, "
                          r"(\d+) connected again", t) for t in titles]
        ((cut, touching, again),) = [m.groups() for m in zero if m]
        assert int(touching) >= 1 and cut == touching == again
    if "#define WF_SPLIT_HAS_INCOMING 1" in source:
        # the other direction: the local adapter refuses a new connection to the remote component's port
        assert any(re.match(r"Resource\(\w+\)\.connectUsesPorts\(new id -> \w+\.\w+ in rpu_main\) refused -> "
                            r"INVALID_PORT, errorCode [12]; \w+ still connected$", t) for t in titles), titles


def test_wf_run_sca_forwards_set_and_control_times(built):
    """`wf run --sca --set <remote>.<prop>=V --control-loss-ms --control-abandon-ms`: the remote component
    ends with V (create gives it the SAD's value, the facade then forwards the --set through its proxy),
    and both processes use the given times (the report, the facade's link report, the agent's log)."""
    demo, rpu, out = built
    inst, prop, sad = _demo_property(out)
    value = int(sad.rstrip("u")) + 1
    if "sca_showcase" in str(rpu):
        value = 37   # frames: a short run
    cmd = ["run", out, "--sca", "--json", "--set", f"{inst}.{prop}={value}", "--control-loss-ms", "1500",
               "--control-abandon-ms", "4000"]
    proc = wf(*cmd, timeout=300)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    report = json.loads(proc.stdout)
    assert report["ok"] and report["control"] == {"processes": ["rpu_main"], "loss_ms": 1500, "abandon_ms": 4000}
    remote = report["processes"]["rpu_main"]
    assert any("(peer lost after 1500 ms, abandoned after 4000 ms)" in ln for ln in remote["log"]), remote["log"]
    assert remote["result"]["instances"][inst]["properties"][prop] == value
    (facade,) = [p for pid, p in report["processes"].items() if p["result"] and "sca" in p["result"]]
    link = facade["result"]["sca"]["remote_processes"]["rpu_main"]
    assert link["loss_ms"] == 1500 and link["call_timeout_ms"] == 2000 and link["version_mismatch"] == 0


@pytest.mark.parametrize("args,env,text", [
    (["--sca", "--control-loss-ms", "0"], {}, "--control-loss-ms"),
    (["--sca", "--control-abandon-ms", "1e3"], {}, "--control-abandon-ms"),
    (["--control-loss-ms", "500"], {}, "--sca"),
    (["--sca"], {"WF_CTL_ABANDON_MS": "ten"}, "WF_CTL_ABANDON_MS"),
], ids=["zero", "not_a_number", "without_sca", "bad_environment"])
def test_wf_run_refuses_bad_control_times(built, args, env, text):
    """A usage error (exit 2) before any process starts."""
    _, _, out = built
    proc = subprocess.run([sys.executable, "-m", "wf", "run", str(out), *args], capture_output=True, text=True,
                          timeout=120, cwd=REPO, env=dict(os.environ, PYTHONPATH=str(REPO / "host"), **env))
    assert proc.returncode == 2, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert text in proc.stdout + proc.stderr


@pytest.mark.parametrize("name", ["WF_CTL_LOSS_MS", "WF_CTL_ABANDON_MS"])
def test_processes_refuse_a_bad_control_time_at_once(built, tmp_path, name):
    """Run by hand with a bad time: the remote process (--control) fails at the step `arguments`, the
    facade's process at `controlTimes`, both before they wait for a peer, with no heap violation."""
    _, rpu, out = built
    env = dict(os.environ, WF_RUN_ID=f"wpfb{uuid.uuid4().hex[:10]}", **{name: "12x"})
    for exe, args, step_name in ((rpu, ["--control"], "arguments"), (_sca_main_of(out), [], "controlTimes")):
        begin = time.monotonic()
        proc = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=60, env=env, cwd=tmp_path)
        assert time.monotonic() - begin < 5.0
        assert proc.returncode == 1, proc.stdout[-2000:]
        assert f'{name}="12x" is not a time in ms (1..86400000)' in proc.stdout + proc.stderr
        lines = [ln for ln in proc.stdout.splitlines() if ln.startswith("WF_RESULT ")]
        result = json.loads(lines[0][len("WF_RESULT "):])
        assert result["status"] == "failed" and result["failed_step"] == step_name and result["error"] == "invalid"
        assert result["heap_violations"] == 0
    _remove_shm(env["WF_RUN_ID"])


def _pair_model(tmp):
    """The reference waveform with a PhyLoopback for the RTOS simulator (its Linux C logic, which is
    portable) and a deployment `host_split_pair` that puts mac and phy in rpu_main: their connections
    are local queues inside the remote process."""
    import shutil
    src = REF_MODEL.parent
    root = tmp / "model"
    shutil.copytree(src / "user", root / "user")
    phy = root / "user" / "PhyLoopback"
    shutil.copyfile(phy / "PhyLoopback_linux_c.c", phy / "PhyLoopback_rtos_c.c")
    doc = json.loads(REF_MODEL.read_text())
    (comp,) = [c for c in doc["components"] if c["id"] == "PhyLoopback"]
    linux = next(i for i in comp["implementations"] if i["id"] == "linux_c")
    comp["implementations"].append({
        "id": "rtos_c", "target_kind": "rtos", "language": "c", "memory_profile": "STATIC_ONLY",
        "contexts": [{"id": c["id"], "priority": 6, "stack_bytes": 8192} for c in linux["contexts"]],
        "timers": [], "handlers": list(linux["handlers"])})
    (base,) = [d for d in doc["deployments"] if d["id"] == "host_split"]
    pair = json.loads(json.dumps(base))
    pair["id"] = "host_split_pair"
    pair["description"] = "test: MAC and PHY on the RTOS simulator"
    for placement in pair["placements"]:
        if placement["instance"] == "phy":
            placement.update(domain="rpu", implementation="rtos_c")
    rpu = {p["instance"] for p in pair["placements"] if p["domain"] == "rpu"}
    ends = {c["id"]: {c["from"].split(".")[0], c["to"].split(".")[0]} for c in doc["assembly"]["connections"]}
    for binding in pair["bindings"]:
        if ends[binding["connection"]] <= rpu:
            binding["transport"] = "local_queue"
    assert sum(b["transport"] == "local_queue" for b in pair["bindings"]) == 2
    doc["deployments"].append(pair)
    (root / "model.json").write_text(json.dumps(doc, indent=2))
    return root / "model.json"


def test_connection_made_at_run_time_inside_the_remote_process(tmp_path):
    """Two components in the remote process (the reference waveform's mac and phy, host_split_pair): a
    proxy's connectUsesPorts with a new connection id points a uses port at a provides port of the same
    process (the reference from the other proxy's getProvidesPorts); the model's connection is refused
    meanwhile (the port carries the run-time one), and comes back after disconnectPorts."""
    model = _pair_model(tmp_path)
    demo, rpu, out = _build(tmp_path, model, "host_split_pair")
    source = (out / "gen" / "sca" / "framework" / "demo" / "sca_split_demo.cpp").read_text()
    assert "#define WF_SPLIT_HAS_RUNTIME_PAIR 1" in source
    code, lines, result, remote_code, remote = _run(demo, rpu)
    listed = steps(lines)
    assert code == 0 and not [s for s in listed if not s[2]], "\n".join(lines[-50:])
    assert result["heap_violations"] == 0 and remote_code == 0 and remote["heap_violations"] == 0
    titles = [t for _, t, _ in listed]
    made = [re.match(r"RemoteResource\((\w+)\)\.connectUsesPorts\(wf_demo_runtime: (\S+) -> (\S+), both in rpu_main\) "
                     r"-> OK, again OK; ApplicationManager\.connect\((\w+)\) meanwhile -> INVALID_PORT", t)
            for t in titles]
    ((uses, from_port, to_port, model_conn),) = [m.groups() for m in made if m]
    assert from_port.startswith(uses + ".") and from_port != to_port
    assert any(t == f"RemoteResource({uses}).disconnectPorts(wf_demo_runtime) -> OK; ApplicationManager.connect("
                    f"{model_conn}) -> OK" for t in titles), titles
    assert all(inst["state"] == "RELEASED" for inst in remote["instances"].values())
