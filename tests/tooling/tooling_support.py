"""Helpers of the tooling tests (wf generate / build / run / test as a user drives them).

Not a conftest.py on purpose: see tests/native/native_support.py.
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
if str(REPO / "host") not in sys.path:
    sys.path.insert(0, str(REPO / "host"))
RUNTIME = REPO / "runtime"
REF_MODEL = REPO / "examples" / "ref_waveform" / "model.json"
REF_USER = REPO / "examples" / "ref_waveform" / "user"
RELAY_MODEL = REPO / "tests" / "native" / "fixtures" / "relay" / "model.json"
RELAY_USER = REPO / "tests" / "native" / "fixtures" / "relay" / "user"
TACNET = REPO / "docs" / "review" / "assets" / "01" / "tacnet"


def wf_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "host") + os.pathsep + env.get("PYTHONPATH", "")
    env.update(extra or {})
    return env


def wf(*args, timeout: float = 900, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    """Run the wf command line in a fresh interpreter."""
    return subprocess.run([sys.executable, "-m", "wf", *map(str, args)], capture_output=True, text=True,
                          timeout=timeout, env=wf_env(env), cwd=cwd or REPO)


def wf_popen(*args, cwd: Path | None = None, **kwargs) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", "wf", *map(str, args)], env=wf_env(), cwd=cwd or REPO,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs)


def generate(model: Path, deployment: str, out: Path, user: Path | None = None, *extra,
             backends: str | None = "native") -> subprocess.CompletedProcess:
    args = ["generate", model, "--deployment", deployment, "--out", out]
    if user is not None:
        args += ["--user-dir", user]
    if backends:
        args += ["--backends", backends]
    return wf(*args, *extra)


def need_tools(*tools: str) -> None:
    missing = [t for t in tools if shutil.which(t) is None]
    if missing:
        pytest.skip(f"tool(s) not installed: {', '.join(missing)}")


def need_runtime() -> None:
    if not (RUNTIME / "BUILD_READY").is_file():
        pytest.skip("runtime/BUILD_READY is absent: nothing can be linked or run")
    need_tools("gcc", "cmake", "ninja")


def need_freertos() -> None:
    need_runtime()
    if not (RUNTIME / "FREERTOS_READY").is_file():
        pytest.skip("runtime/FREERTOS_READY is absent: the FreeRTOS simulator platform is not ready")


def tacnet_copy(tmp: Path) -> tuple[Path, Path]:
    """A private copy of the reviewer's TacNet waveform: (model file, user directory)."""
    root = tmp / "tacnet"
    shutil.copytree(TACNET, root)

    def queued(model: dict) -> None:
        # The review copy binds one connection to `direct`, which the resolver refuses since
        # (rule E-LINK-04, review finding F-01). The tooling tests are not about that.
        for dep in model["deployments"]:
            for binding in dep["bindings"]:
                if binding["transport"] == "direct":
                    binding["transport"] = "local_queue"
    edit_model(root / "model.json", queued)
    return root / "model.json", root / "user"


def edit_model(path: Path, change) -> None:
    model = json.loads(path.read_text())
    change(model)
    path.write_text(json.dumps(model, indent=1) + "\n")


def tree_state(root: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
