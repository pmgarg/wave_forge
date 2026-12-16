"""Bare-metal target kind (review finding M6, plan item REQ-02): runtime, build and run.

- the runtime's bare-metal ctest targets (scheduler order, timers, full queue, nested wait,
  stop) and the portable runtime tests built for the superloop;
- `wf generate`, `wf build --strict`, `wf test --strict` of the `host_baremetal` deployment
  (the MAC on the host build of the bare-metal executive, linked to Linux over shm_ring);
- the zcu102_baremetal deployment: the bare-metal domain is compile-checked with arm-none-eabi;
- the target build of the executive compiles and links for Cortex-R5 without FreeRTOS.
Each test is skipped, with the reason, when a tool it needs is not installed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME = REPO / "runtime"
BM_DIR = REPO / "examples" / "ref_waveform" / "baremetal"
BM_MODEL = BM_DIR / "model.json"
BM_USER = BM_DIR / "user"
R5_FLAGS = ["-mcpu=cortex-r5", "-mfloat-abi=hard", "-mfpu=vfpv3-d16"]


def need_tools(*tools: str) -> None:
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"tool(s) not installed: {', '.join(missing)}")


def run(cmd, *, cwd=None, env=None, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True)


def wf(*args, timeout: float = 600) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + env.get("PYTHONPATH", "")
    return run([sys.executable, "-m", "wf", *args], cwd=REPO, env=env, timeout=timeout)


def out_text(proc: subprocess.CompletedProcess, lines: int = 60) -> str:
    return "\n".join(((proc.stdout or "") + (proc.stderr or "")).splitlines()[-lines:])


# --------------------------------------------------------------------------- runtime

def test_runtime_baremetal_ctest(tmp_path):
    need_tools("gcc", "cmake", "ninja", "ctest")
    build = tmp_path / "rt"
    proc = run(["cmake", "-S", RUNTIME, "-B", build, "-G", "Ninja", f"-DWF_FREERTOS_DIR={tmp_path / 'none'}"])
    assert proc.returncode == 0, out_text(proc)
    proc = run(["cmake", "--build", build, "-j", "2"])
    assert proc.returncode == 0, out_text(proc)
    assert "warning:" not in proc.stdout + proc.stderr, out_text(proc)
    proc = run(["ctest", "--output-on-failure", "-R", "baremetal", "--timeout", "300"], cwd=build)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out_text(proc, 200)
    passed = set(re.findall(r"Test\s+#\d+:\s+(\S+)\s+\.+\s+Passed", out))
    expected = {"test_baremetal", "test_signal_baremetal"} | {
        f"{t}_baremetal" for t in ("test_pool", "test_context", "test_conn", "test_ingress", "test_app", "test_sca",
                                   "test_time", "test_events", "test_ctl", "test_loan_tag")}
    assert expected <= passed, f"missing: {sorted(expected - passed)}"
    detail = run([build / "tests" / "test_baremetal"])
    assert detail.returncode == 0, out_text(detail)
    for name in ("test_scheduler_order", "test_run_to_completion", "test_queue_full", "test_timers",
                 "test_nested_wait", "test_no_threads", "test_stop", "test_event_wait", "test_overrun_coalesce",
                 "test_stop_from_handler", "test_task_table_full"):
        assert f"ok   {name}" in detail.stdout, detail.stdout


def test_target_build_compiles_and_links_for_cortex_r5(tmp_path):
    """The executive with its weak target port: no FreeRTOS kernel, no POSIX, one image."""
    need_tools("arm-none-eabi-gcc")
    bm = RUNTIME / "platform" / "baremetal"
    flags = [*R5_FLAGS, "-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror", "-O2",
             "-I", RUNTIME / "include", "-I", RUNTIME / "src", "-I", bm]
    sources = [s for s in sorted((RUNTIME / "src").glob("*.c")) if s.name != "wf_heap_guard.c"]
    sources += [bm / "wf_osal_baremetal.c", bm / "wf_bm_port_target.c", bm / "wf_main_baremetal.c",
                RUNTIME / "tests" / "test_baremetal.c"]
    objects = []
    for index, src in enumerate(sources):
        obj = tmp_path / f"{index:02d}_{src.stem}.o"
        own = src.parent == bm or src.name == "test_baremetal.c"
        proc = run(["arm-none-eabi-gcc", *(flags if own else [f for f in flags if f != "-Werror"]),
                    "-c", src, "-o", obj])
        assert proc.returncode == 0, f"{src.name}\n{out_text(proc)}"
        objects.append(obj)
    for obj in objects[-4:-1]:
        if shutil.which("arm-none-eabi-nm"):
            undefined = run(["arm-none-eabi-nm", "-u", obj]).stdout
            assert "pthread" not in undefined and "xTask" not in undefined and "clock_gettime" not in undefined, undefined
    image = tmp_path / "test_baremetal.elf"
    proc = run(["arm-none-eabi-gcc", *R5_FLAGS, "-specs=nosys.specs", *objects, "-o", image])
    if proc.returncode != 0 and "nosys.specs" in proc.stderr:
        pytest.skip("the arm-none-eabi tool chain has no newlib nosys.specs: compiled, not linked")
    assert proc.returncode == 0, out_text(proc)
    if shutil.which("arm-none-eabi-nm"):
        symbols = run(["arm-none-eabi-nm", image]).stdout
        assert "wf_bm_poll" in symbols and "wf_context_step_" in symbols
        assert not re.search(r"\b(xTaskCreate|vTaskStartScheduler|pthread_create)\b", symbols)


# --------------------------------------------------------------------------- the example deployment

@pytest.fixture(scope="module")
def host_baremetal(tmp_path_factory):
    need_tools("gcc", "cmake", "ninja")
    tmp = tmp_path_factory.mktemp("host_baremetal")
    out, user = tmp / "out", tmp / "user"
    shutil.copytree(BM_USER, user)
    proc = wf("generate", BM_MODEL, "--deployment", "host_baremetal", "--out", out, "--user-dir", user)
    assert proc.returncode == 0, out_text(proc)
    return out


def test_generate_host_baremetal(host_baremetal):
    out = host_baremetal
    cmake = (out / "gen" / "CMakeLists.txt").read_text()
    assert "wf_platform_baremetal_sim" in cmake
    assert (out / "gen" / "processes" / "rpu_bm_main" / "wf_main.c").is_file()


def test_build_and_test_host_baremetal_strict(host_baremetal):
    out = host_baremetal
    proc = wf("build", out, "--strict", "-j", "2")
    assert proc.returncode == 0, out_text(proc)
    assert (out / "build" / "wf_apu_main").is_file() and (out / "build" / "wf_rpu_bm_main").is_file()
    proc = wf("test", out, "--strict", "--json")
    assert proc.returncode == 0, out_text(proc)
    report = json.loads(proc.stdout)
    assert report["component_tests"]["failed"] == 0
    assert report["component_tests"]["passed"] == 3
    assert report["system"]["ok"] is True
    run_report = report["system"]["run"]
    assert run_report["processes"]["rpu_bm_main"]["execution"] == "baremetal_host_sim"
    assert all(p["ok"] for p in run_report["processes"].values())
    assert run_report["summary"]["instances"]["mac"]["process"] == "rpu_bm_main"
    for cid, conn in run_report["summary"]["connections"].items():
        assert set(conn["sides"]) == {"tx", "rx"}, f"{cid} should cross a process boundary"
        assert conn["sent"] == conn["delivered"] == 2000
    props = {i: v["properties"] for i, v in run_report["summary"]["instances"].items()}
    assert props["app"]["pdus_ok"] == props["app"]["total_pdus"] == 2000
    text = json.dumps(report)
    assert '"heap_violations": 0' in text or "heap_violations" not in text
    human = wf("test", out, "--strict")
    assert human.returncode == 0 and "heap violations      0" in human.stdout, out_text(human)


def test_zcu102_baremetal_cross_build(tmp_path):
    need_tools("arm-none-eabi-gcc")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(BM_USER, user)
    proc = wf("generate", BM_MODEL, "--deployment", "zcu102_baremetal", "--out", out, "--user-dir", user)
    assert proc.returncode == 0, out_text(proc)
    proc = wf("build", out, "-j", "2", "--json")
    assert proc.returncode in (0, 3), out_text(proc)
    report = json.loads(proc.stdout)
    units = {u["unit"]: u for u in report["units"]}
    assert units["rpu_bm"]["kind"] == "compile_check"
    assert units["rpu_bm"]["status"] == "checked", units["rpu_bm"]
    assert "compile check only" in units["rpu_bm"]["message"]
    log = Path(units["rpu_bm"]["log_file"]).read_text() if units["rpu_bm"].get("log_file") else ""
    assert "error" not in log.lower(), log[-3000:]
    checked = (out / "build" / "rpu_bm" / "check")
    names = {p.name.split("_", 1)[1] for p in checked.glob("*.o")}
    assert {"wf_osal_baremetal.o", "wf_bm_port_target.o", "wf_main_baremetal.o"} <= names, sorted(names)


def _dtd_dir() -> Path | None:
    official = os.environ.get("WF_SCA_OFFICIAL_DIR")
    candidates = [Path(official) / "dtd", Path(official)] if official else []
    if os.environ.get("WF_SCA_DTD_DIR"):
        candidates.append(Path(os.environ["WF_SCA_DTD_DIR"]))
    candidates += [REPO / "third_party" / "sca41-official" / "dtd"]
    return next((c for c in candidates if (c / "softpkg.4.1.dtd").is_file()), None)


def test_sca_descriptors_of_the_baremetal_deployment_are_dtd_valid(host_baremetal):
    """The SCA backend describes the bare-metal node too; its descriptors stay valid (rule 8)."""
    etree = pytest.importorskip("lxml.etree")
    import io
    directory = _dtd_dir()
    if directory is None:
        pytest.skip("no SCA 4.1 DTD directory (third_party/sca41-official/dtd or WF_SCA_OFFICIAL_DIR)")
    checked = 0
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    for path in sorted((host_baremetal / "gen" / "sca").glob("*.xml")):
        root = etree.fromstring(path.read_bytes(), parser)
        dtd_file = directory / f"{root.tag}.4.1.dtd"
        if not dtd_file.is_file():
            continue
        text = "\n".join(line for line in dtd_file.read_text(encoding="utf-8", errors="replace").splitlines()
                         if not re.match(r"\s*(\S+\.4\.1\.dtd\s+)?(UNCLASSIFIED|Distribution Statement)", line))
        dtd = etree.DTD(io.StringIO(text + "\n"))
        assert dtd.validate(root), f"{path.name}: {[str(e) for e in dtd.error_log][:5]}"
        checked += 1
    assert checked >= 3, "expected the SAD, the DCD and the SPDs of the deployment"


# --------------------------------------------------------------------------- SCA control of the bare-metal node

@pytest.fixture(scope="module")
def built_bm(host_baremetal):
    proc = wf("build", host_baremetal, "--strict", "-j", "2")
    assert proc.returncode == 0, out_text(proc)
    build = host_baremetal / "build"
    demo = [p for p in build.rglob("sca_split_demo") if p.is_file() and os.access(p, os.X_OK)]
    assert len(demo) == 1, demo
    return host_baremetal, demo[0], build / "wf_rpu_bm_main"


def test_control_agent_is_generated_for_the_baremetal_process(host_baremetal):
    main = (host_baremetal / "gen" / "processes" / "rpu_bm_main" / "wf_main.c").read_text()
    assert '"--control"' in main and "wf_ctl_agent_poll" in main and '"rpu_bm"' in main
    linux = (host_baremetal / "gen" / "processes" / "apu_main" / "wf_main.c").read_text()
    assert '"--control"' not in linux


def test_split_demo_drives_the_baremetal_component(built_bm):
    """The SCA facade of the Linux side registers the bare-metal node's DeviceManager and drives its
    component through RemoteResource over the control link (shm_ring)."""
    _, demo, rpu = built_bm
    env = dict(os.environ, WF_RUN_ID=f"bm-{os.getpid()}-{time.time_ns() % 10**9}")
    remote = subprocess.Popen([str(rpu), "--control"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              env=env, cwd=rpu.parent)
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
    assert proc.returncode == 0 and len(results) == 1, "\n".join(lines[-40:])
    result = json.loads(results[0].split(" ", 1)[1])
    assert result["status"] == "ok" and result["failed"] == 0 and result["heap_violations"] == 0
    assert result["device_managers"] == 2 and result["remote_processes"] == 1
    text = "\n".join(lines)
    assert "registration over the control link: process rpu_bm_main, domain rpu_bm" in text
    assert "RemoteResource(" in text and "through its proxy" in text
    remote_results = [ln for ln in remote_out.splitlines() if ln.startswith("WF_RESULT ")]
    assert remote.returncode == 0 and len(remote_results) == 1, remote_out[-3000:]
    rres = json.loads(remote_results[0].split(" ", 1)[1])
    assert rres["status"] == "ok" and rres["heap_violations"] == 0 and rres["heap_guard"] is True
    assert rres["instances"]["mac"]["state"] == "RELEASED"


def test_split_demo_fails_cleanly_without_the_baremetal_node(built_bm):
    _, demo, _ = built_bm
    env = dict(os.environ, WF_RUN_ID=f"bm-none-{os.getpid()}-{time.time_ns() % 10**9}")
    proc = subprocess.run([str(demo)], capture_output=True, text=True, timeout=120, env=env, cwd=demo.parent)
    assert proc.returncode == 1
    results = [ln for ln in (proc.stdout + proc.stderr).splitlines() if ln.startswith("SCA_SPLIT_DEMO_RESULT ")]
    assert len(results) == 1 and json.loads(results[0].split(" ", 1)[1])["status"] == "failed"


def test_wf_run_sca_controls_the_baremetal_process(built_bm):
    out, _, _ = built_bm
    proc = wf("run", out, "--sca", "--json", timeout=300)
    assert proc.returncode == 0, out_text(proc)
    report = json.loads(proc.stdout)
    assert report["ok"]
    remote = report["processes"]["rpu_bm_main"]
    assert remote["sca_control"] is True and remote["ok"] and remote["exit_code"] == 0
    assert remote["result"]["heap_violations"] == 0
    assert all(i["state"] == "RELEASED" for i in remote["result"]["instances"].values())
    facade = next(p for p in report["processes"].values() if p["result"] and "sca" in p["result"])
    calls = facade["result"]["sca"]["adapter_calls"]
    assert calls["mac"] == {"adapter": True, "remote": True, "initialize": 1, "start": 1, "stop": 1, "release": 1}


# --------------------------------------------------------------------------- three domains: Linux, bare metal, FPGA

def test_host_baremetal_full_with_verilated_phy(tmp_path):
    """The MAC on the bare-metal simulator talks AXI4-Stream (Verilated bridge) to the PHY in the PL model."""
    need_tools("gcc", "g++", "cmake", "ninja", "verilator")
    out, user = tmp_path / "out", tmp_path / "user"
    shutil.copytree(BM_USER, user)
    proc = wf("generate", BM_MODEL, "--deployment", "host_baremetal_full", "--out", out, "--user-dir", user)
    assert proc.returncode == 0, out_text(proc)
    proc = wf("test", out, "--strict", "--json", "-j", "2", timeout=1200)
    assert proc.returncode == 0, out_text(proc, 120)
    report = json.loads(proc.stdout)
    run_report = report["system"]["run"]
    procs = run_report["processes"]
    assert procs["rpu_bm_main"]["execution"] == "baremetal_host_sim"
    assert procs["pl_sim"]["execution"] == "verilated_process"
    assert all(p["ok"] for p in procs.values())
    conns = run_report["summary"]["connections"]
    assert conns["c_mac_phy"]["sent"] == conns["c_mac_phy"]["delivered"] == 2000
    assert conns["c_phy_mac"]["sent"] == conns["c_phy_mac"]["delivered"] == 2000
    props = {i: v["properties"] for i, v in run_report["summary"]["instances"].items()}
    assert props["app"]["pdus_ok"] == props["app"]["total_pdus"] == 2000
