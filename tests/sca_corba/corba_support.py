"""Helpers of the sca_corba tests: tool detection, generation, the build, running a server.

The CORBA tests need omniORB (pkg-config modules omniORB4 and omniDynamic4), omniidl, cmake
and a C++ compiler. When one is missing the tests that need it are skipped and say which
tool it was. Debian/Ubuntu: `apt-get install -y libomniorb4-dev omniidl omniorb-nameserver omniorb`.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from wf import compiler
from wf.paths import repo_root, runtime_dir

REF_MODEL = repo_root() / "examples" / "ref_waveform" / "model.json"
SHOWCASE_MODEL = repo_root() / "examples" / "sca_showcase" / "model.json"
NATIVE_MODEL = repo_root() / "tests" / "sca" / "fixtures" / "native_model.json"
REF_DEPLOYMENTS = ("host_linux", "host_split", "host_full", "zcu102")

_IR_CACHE: dict[tuple[str, str], dict] = {}


def load_ir(deployment: str, model: Path = REF_MODEL) -> dict:
    key = (str(model), deployment)
    if key not in _IR_CACHE:
        ir, diags = compiler.compile_file(model, deployment)
        assert ir is not None, [d.format() for d in diags.items]
        _IR_CACHE[key] = ir
    return copy.deepcopy(_IR_CACHE[key])


def omniidl_command() -> list[str] | None:
    """The command that runs omniidl here, or None.

    omniidl is a Python program with a compiled module built for one Python 3 version; when
    `python3` on the machine is another version it only starts with the matching interpreter.
    """
    exe = shutil.which("omniidl")
    if exe is None:
        return None
    candidates = [[exe]] + [[py, exe] for name in ("python3.12", "python3.11", "python3.10", "python3.13",
                                                   "python3.14", "python3.9", "python3.8")
                            if (py := shutil.which(name))]
    for cmd in candidates:
        try:
            if subprocess.run(cmd + ["-V"], capture_output=True, timeout=60).returncode == 0:
                return cmd
        except OSError:
            continue
    return None


def have_omniorb() -> bool:
    pkg = shutil.which("pkg-config")
    return pkg is not None and subprocess.run([pkg, "--exists", "omniORB4", "omniDynamic4"]).returncode == 0


def missing_build_tools() -> str:
    """Empty when the CORBA programs can be built here, else the reason to skip."""
    if shutil.which("cmake") is None:
        return "cmake is not installed"
    if shutil.which("g++") is None and shutil.which("c++") is None:
        return "no C++ compiler"
    if not have_omniorb():
        return "omniORB is not installed (pkg-config modules omniORB4, omniDynamic4; package libomniorb4-dev)"
    if omniidl_command() is None:
        return "omniidl is not installed or does not run (package omniidl)"
    if not (runtime_dir() / "CMakeLists.txt").is_file():
        return "the runtime has no CMakeLists.txt in this checkout"
    return ""


def generate(model: Path, deployment: str, out: Path, user: Path | None = None,
             backends: str | None = None) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "wf", "generate", str(model), "--deployment", deployment, "--out", str(out)]
    if user is not None:
        cmd += ["--user-dir", str(user)]
    if backends:
        cmd += ["--backends", backends]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


def configure(out: Path, build: Path, user: Path, strict: bool = True, extra: list[str] | None = None):
    cmd = ["cmake", "-S", str(out / "gen" / "sca_corba"), "-B", str(build),
           f"-DWF_RUNTIME_DIR={runtime_dir().as_posix()}", f"-DWF_USER_DIR={user.as_posix()}",
           f"-DWF_STRICT={'ON' if strict else 'OFF'}"]
    if shutil.which("ninja"):
        cmd += ["-G", "Ninja"]
    return subprocess.run(cmd + (extra or []), capture_output=True, text=True, timeout=600)


def build_targets(build: Path, targets: list[str]) -> subprocess.CompletedProcess:
    jobs = str(max(2, min(8, os.cpu_count() or 2)))
    return subprocess.run(["cmake", "--build", str(build), "-j", jobs, "--target", *targets],
                          capture_output=True, text=True, timeout=1800)


class Server:
    """One run of a generated CORBA server in its own directory."""

    def __init__(self, exe: Path, workdir: Path, args: list[str] | None = None):
        workdir.mkdir(parents=True, exist_ok=True)
        self.workdir = workdir
        self.ior_file = workdir / "server.ior"
        self.log = workdir / "server.log"
        self._out = open(self.log, "w")
        env = dict(os.environ, WF_RUN_ID=f"corba{os.getpid()}_{workdir.name}")
        self.proc = subprocess.Popen([str(exe), "--ior-file", str(self.ior_file), *(args or [])],
                                     stdout=self._out, stderr=subprocess.STDOUT, cwd=workdir, env=env)

    def wait_ready(self, timeout: float = 20.0) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.ior_file.is_file():
                return
            assert self.proc.poll() is None, "the server ended during start-up:\n" + self.output()
            time.sleep(0.02)
        raise AssertionError("the server did not publish its references:\n" + self.output())

    def wait_exit(self, timeout: float = 20.0) -> int:
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise AssertionError("the server did not end:\n" + self.output()) from None

    def output(self) -> str:
        if not self._out.closed:
            self._out.flush()
        return self.log.read_text(errors="replace")

    def result(self) -> dict:
        lines = [line for line in self.output().splitlines() if line.startswith("WF_RESULT ")]
        assert len(lines) == 1, "expected one WF_RESULT line:\n" + self.output()
        return json.loads(lines[0][len("WF_RESULT "):])

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self._out.close()


def run_client(exe: Path, server: Server, args: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe), "--ior-file", str(server.ior_file), *args], capture_output=True, text=True,
                          timeout=timeout, cwd=server.workdir)


def steps(stdout: str) -> dict[str, tuple[str, str]]:
    """Step log of the client: name -> (verdict, detail)."""
    found = {}
    for line in stdout.splitlines():
        m = re.match(r"^\[\s*\d+\] (.*?)\s+(ok|FAILED)(?:  (.*))?$", line)
        if m:
            found[m.group(1).strip()] = (m.group(2), (m.group(3) or "").strip())
    return found
