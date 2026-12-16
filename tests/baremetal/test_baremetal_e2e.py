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
    expected = {"test_baremetal"} | {f"{t}_baremetal" for t in ("test_pool", "test_context", "test_conn",
                                                                 "test_ingress", "test_app", "test_sca", "test_time")}
    assert expected <= passed, f"missing: {sorted(expected - passed)}"
    detail = run([build / "tests" / "test_baremetal"])
    assert detail.returncode == 0, out_text(detail)
    for name in ("test_scheduler_order", "test_run_to_completion", "test_queue_full", "test_timers",
                 "test_nested_wait", "test_no_threads", "test_stop"):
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
    steps = {s["unit"]: s for s in report.get("steps", [])}
    assert steps["rpu_bm"]["status"] == "checked", steps["rpu_bm"]
    assert "compile check only" in steps["rpu_bm"]["message"]
