"""Shared helpers and constants of the native backend tests.

Deliberately not a conftest.py: when the whole repository is tested in one pytest run,
`conftest` is whichever package's conftest was imported first, so helpers are imported
from this uniquely named module instead.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO / "host") not in sys.path:      # tests import wf in process as well as through the CLI
    sys.path.insert(0, str(REPO / "host"))
RUNTIME = REPO / "runtime"
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
REF_USER = REPO / "examples" / "ref_waveform" / "user"
SHOW_MODEL = REPO / "examples" / "sca_showcase" / "model.json"
SHOW_USER = REPO / "examples" / "sca_showcase" / "user"
RELAY_MODEL = Path(__file__).resolve().parent / "fixtures" / "relay" / "model.json"
RELAY_USER = Path(__file__).resolve().parent / "fixtures" / "relay" / "user"
GEN_FLAGS = ["-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]


def wf(*args, check: bool = False, timeout: float = 600, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the wf command line in a fresh interpreter."""
    full_env = dict(os.environ if env is None else env)
    full_env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + full_env.get("PYTHONPATH", "")
    proc = subprocess.run([sys.executable, "-m", "wf", *map(str, args)], capture_output=True, text=True,
                          timeout=timeout, env=full_env, cwd=REPO)
    if check and proc.returncode != 0:
        raise AssertionError(f"wf {' '.join(map(str, args))} failed with {proc.returncode}\n{proc.stdout}\n{proc.stderr}")
    return proc


def generate(model: Path, deployment: str, out: Path, user_dir: Path, *extra,
             backends: str = "native") -> subprocess.CompletedProcess:
    return wf("generate", model, "--deployment", deployment, "--out", out, "--user-dir", user_dir,
              "--backends", backends, *extra, check=True)


def plan_ir(model: Path, deployment: str) -> dict:
    return json.loads(wf("plan", model, "--deployment", deployment, check=True).stdout)


def need_tools(*tools: str) -> None:
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"tool(s) not installed: {', '.join(missing)}")


def need_runtime() -> None:
    """End-to-end tests need the runtime library; its package marks readiness with BUILD_READY."""
    if not (RUNTIME / "BUILD_READY").is_file():
        pytest.skip("runtime/BUILD_READY is absent: the runtime library is not ready, nothing can be linked or run")
    need_tools("gcc", "cmake", "ninja")


def need_freertos() -> None:
    need_runtime()
    if not (RUNTIME / "FREERTOS_READY").is_file():
        pytest.skip("runtime/FREERTOS_READY is absent: the FreeRTOS simulator platform is not ready")


def tree_digest(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def run_json(out: Path, *extra, timeout: float = 120) -> tuple[int, dict]:
    proc = wf("run", out, "--json", *extra, timeout=timeout)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError as exc:
        raise AssertionError(f"wf run printed no JSON report (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}") from exc


def compile_jobs(out: Path, user: Path, ir: dict) -> list[tuple[Path, list[Path]]]:
    """Every generated and user source of an output directory with its include directories.

    The directory layout comes from the generator's own view model, the same one the
    generated CMakeLists.txt is rendered from.
    """
    from wf.generators.native import view
    m = view.build(ir)
    rt, common, tests = RUNTIME / "include", out / "gen" / "common", out / "gen" / "tests"
    jobs: list[tuple[Path, list[Path]]] = [(src, [rt, common]) for src in sorted(common.glob("*.c"))]
    stubs = out / "gen" / "target_stubs"
    jobs += [(src, [rt, common, stubs]) for src in sorted(stubs.glob("*.c"))]
    if (tests / "wf_test.c").is_file():
        jobs.append((tests / "wf_test.c", [rt, common, tests]))
    for v in m["variants"]:
        inc = [rt, common, out / v["dir"], user / v["id"]]
        jobs.append((out / v["dir"] / f"{v['id']}_gen.c", inc))
        jobs.append((user / v["user_source"], inc))
        if v["testable"]:
            test_inc = inc + [tests, out / v["test_dir"]]
            jobs += [(src, test_inc) for src in sorted((out / v["test_dir"]).glob("*.c"))]
            if (user / v["user_test"]).is_file():
                jobs.append((user / v["user_test"], test_inc))
    for p in m["processes"]:
        inc = [rt, common, out / p["dir"]]
        for v in p["variants"]:
            inc += [out / v["dir"], user / v["id"]]
        jobs += [(src, inc) for src in sorted((out / p["dir"]).glob("*.c"))]
    return jobs
