"""Build, run and test a generated output directory.

Shared by `wf build`, `wf run` and `wf test`. Everything here works from what
`wf generate` left in OUT: `wf-manifest.json` (user directory, model, deployment) and
`gen/wf-ir.json` (the resolved IR the native backend saved), so no model file is needed.

Exit codes (one table for every wf command, see EXIT_CODES):
  0  ok
  1  the run or a test failed (a functional failure of the waveform)
  2  the model, a pack, an argument or the output directory is not usable
  3  incomplete: a tool, tool chain or capability is missing, or nothing could be judged
  4  a generated file was edited by hand
  5  internal error of WaveForge
  6  the build failed in user or generated code (compile or link error)
  130 / 143  interrupted by SIGINT (Ctrl+C) / SIGTERM, after the processes were stopped
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import math
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from wf import artifacts
from wf.artifacts import MANIFEST_NAME
from wf.paths import runtime_dir

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_MISSING = 3
EXIT_CONFLICT = 4
EXIT_INTERNAL = 5
EXIT_BUILD = 6
EXIT_TOOL = EXIT_INTERNAL      # the older name
EXIT_CODES = {
    EXIT_OK: "ok",
    EXIT_FAILED: "the run or a test failed",
    EXIT_USAGE: "the model, a pack, an argument or the output directory is not usable",
    EXIT_MISSING: "incomplete: a tool, tool chain or capability is missing, or nothing could be judged",
    EXIT_CONFLICT: "a generated file was edited by hand",
    EXIT_INTERNAL: "internal error",
    EXIT_BUILD: "the build failed in user or generated code",
}

HOST_EXECUTIONS = ("native_process", "freertos_posix_sim", "verilated_process", "baremetal_host_sim")   # BAREMETAL
GEN_FLAGS = ["-std=c11", "-Wall", "-Wextra", "-Wpedantic", "-Werror"]
USER_FLAGS = ["-std=c11", "-Wall", "-Wextra"]
# PMR hook (REQ-07): C++ components, as in the generated CMakeLists.txt (no exceptions, no RTTI)
USER_CXX_FLAGS = ["-std=c++17", "-Wall", "-Wextra", "-fno-exceptions", "-fno-rtti"]
RESULT_PREFIX = "WF_RESULT "
TEST_RESULT_PREFIX = "WF_TEST_RESULT "
STOP_MARKER = "WF_STOP_REQUESTED"       # printed by a process that decided to stop (see wf_main.c)
LINGER_OPTION = "--linger-ms"
CONTROL_OPTION = "--control"   # WP-F: an RTOS-simulator process driven over the control link
# WP-F phase 3: the liveness times of the control link, set for every process of a `wf run --sca`
# through the environment (runtime wf_ctl.h: WF_CTL_LOSS_MS_DEFAULT, WF_CTL_ABANDON_MS).
CONTROL_TIMES = {"loss_ms": ("WF_CTL_LOSS_MS", 2000), "abandon_ms": ("WF_CTL_ABANDON_MS", 10000)}
CONTROL_MS_MAX = 86_400_000
LINGER_MS = 20000
TERMINATE_GRACE_S = 5.0                 # after the first SIGTERM: the process stops in order and cleans up
SECOND_TERM_GRACE_S = 2.0               # after the second one: the runtime ends the process without clean-up
LOSSY_POLICIES = ("drop_new", "drop_oldest", "keep_latest")
REPORT_LOG_BYTES = 256 * 1024           # per process and stream, in report.json
READ_LOG_BYTES = 64 * 1024 * 1024       # how much of a process log is looked at for the result line
MAX_DURATION_MS = 10 ** 12
MAX_TIMEOUT_S = 10 ** 7


class BuildsysError(Exception):
    """A problem the user can fix; `code` is the exit code to use."""

    def __init__(self, message: str, code: int = EXIT_INTERNAL):
        super().__init__(message)
        self.code = code


def emit(write) -> None:
    """Print a report with `write()`; a reader that closed the pipe (`wf run OUT | head`) is not an error."""
    try:
        write()
        sys.stdout.flush()
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, "w")   # keep the interpreter from complaining again at exit
        except OSError:
            pass


# --------------------------------------------------------------------------- signals and child processes

class Interrupted(BaseException):
    """SIGINT, SIGTERM or SIGHUP arrived; raised once, in the main thread."""

    def __init__(self, signum: int):
        super().__init__(signal.Signals(signum).name)
        self.signum = int(signum)

    @property
    def name(self) -> str:
        return signal.Signals(self.signum).name

    @property
    def exit_code(self) -> int:
        return 128 + self.signum


class _SignalState:
    def __init__(self) -> None:
        self.pending: int | None = None     # first signal seen
        self.count = 0
        self.deferred = 0                   # > 0: code polls `pending` instead of being interrupted


_SIGNALS = _SignalState()


def _on_signal(signum, _frame) -> None:
    _SIGNALS.count += 1
    if _SIGNALS.pending is None:
        _SIGNALS.pending = int(signum)
        if not _SIGNALS.deferred:
            raise Interrupted(signum)
    # Later signals do not interrupt the clean-up; a second one makes it skip the grace period.


@contextlib.contextmanager
def interruptible():
    """Turn SIGINT, SIGTERM and SIGHUP into one `Interrupted` (or a polled flag inside `run`).

    Used by the commands so that an interrupted `wf run`, `wf test` or `wf build` stops its
    child processes, removes what the run created and exits 130/143 without a traceback.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    _SIGNALS.pending, _SIGNALS.count = None, 0
    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        try:
            previous[sig] = signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass
    try:
        yield
    finally:
        for sig, old in previous.items():
            try:
                signal.signal(sig, old)
            except (ValueError, OSError, TypeError):
                pass


@contextlib.contextmanager
def _deferred_signals():
    _SIGNALS.deferred += 1
    try:
        yield
    finally:
        _SIGNALS.deferred -= 1


_PR_SET_PDEATHSIG = 1
_LIBC: object = None


def _libc():
    global _LIBC
    if _LIBC is None:
        try:
            _LIBC = ctypes.CDLL(None, use_errno=True)
        except OSError:
            _LIBC = False
    return _LIBC


def _child_setup(death_signal: int = signal.SIGTERM):
    """A preexec function: own process group, and `death_signal` when wf itself dies.

    The process group keeps a Ctrl+C on the terminal away from the children, so wf stops
    them in order; PR_SET_PDEATHSIG (Linux) covers the case that wf is killed and can stop
    nothing: the kernel then delivers the signal and the children shut down on their own.
    """
    libc = _libc() if sys.platform.startswith("linux") else False
    parent = os.getpid()

    def setup() -> None:
        try:
            os.setpgid(0, 0)
        except OSError:
            pass
        if libc:
            try:
                libc.prctl(_PR_SET_PDEATHSIG, int(death_signal), 0, 0, 0)
            except Exception:   # noqa: BLE001 - never fail the launch for this
                pass
            if os.getppid() != parent:      # the parent died before prctl took effect
                os.kill(os.getpid(), death_signal)
    return setup


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    """Signal a child and whatever it started (it leads its own process group)."""
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        try:
            proc.send_signal(sig)
        except (ProcessLookupError, OSError):
            pass


# --------------------------------------------------------------------------- output directory

@dataclass
class Output:
    out: Path
    manifest: dict
    ir: dict
    user_dir: Path

    @property
    def gen(self) -> Path:
        return self.out / "gen"

    @property
    def build(self) -> Path:
        return self.out / "build"

    @property
    def label(self) -> str:
        return f"{self.ir['model_id']} / {self.ir['deployment']}"


def load_output(out_dir: str | Path, user_dir: str | Path | None = None) -> Output:
    out = Path(out_dir).resolve()
    manifest_path = out / MANIFEST_NAME
    if out.exists() and not out.is_dir():
        raise BuildsysError(f"{out} is not a directory; give the output directory of `wf generate`", EXIT_USAGE)
    if not manifest_path.is_file():
        raise BuildsysError(f"{out}: no {MANIFEST_NAME}; run `wf generate MODEL --deployment D --out {out_dir}` first",
                            EXIT_MISSING)
    try:
        manifest = artifacts.read_manifest(out)
    except artifacts.ManifestError as exc:
        raise BuildsysError(f"cannot read manifest: {exc}", EXIT_USAGE) from exc
    ir_path = out / "gen" / "wf-ir.json"
    if not ir_path.is_file():
        raise BuildsysError(f"{out}: no gen/wf-ir.json; generate with the native backend "
                            "(`wf generate` without --backends, or --backends native,...)", EXIT_MISSING)
    try:
        ir = json.loads(ir_path.read_text())
    except (OSError, ValueError, RecursionError) as exc:
        raise BuildsysError(f"{ir_path}: cannot read the saved IR: {exc}; run `wf generate` again", EXIT_USAGE) from exc
    native = (manifest.get("backends") or {}).get("native") or {}
    if not isinstance(ir, dict) or ir.get("ir_digest") != native.get("ir_digest", manifest.get("ir_digest")):
        raise BuildsysError(f"{out}: gen/wf-ir.json does not match the manifest; run `wf generate` again", EXIT_USAGE)
    if user_dir:
        user = Path(user_dir).resolve()
    else:
        user = artifacts.manifest_user_dir(out, manifest)   # relative record first: the tree may have moved
    if not user.is_dir():
        raise BuildsysError(f"user code directory {user} does not exist; pass --user-dir", EXIT_MISSING)
    return Output(out=out, manifest=manifest, ir=ir, user_dir=user)


def _view(ir: dict) -> dict:
    from wf.generators.native import view   # the same naming and layout rules as the generator
    return view.build(ir)


# --------------------------------------------------------------------------- build plan

@dataclass
class Unit:
    """One invocation of a tool chain: the host build, a cross build, or a compile check."""
    name: str
    kind: str                       # "cmake" | "compile_check" | "skipped"
    domains: list[str]
    cc: str | None = None
    cxx: str | None = None
    cflags: list[str] = field(default_factory=list)
    build_dir: Path | None = None
    cmake_domain: str = ""          # value of WF_DOMAIN ("" = every domain)
    system: dict | None = None      # cross compilation: {"name": ..., "processor": ...}
    processes: list[dict] = field(default_factory=list)
    note: str = ""


def plan_units(o: Output) -> list[Unit]:
    ir = o.ir
    domains = {d["id"]: d for d in ir["domains"]}
    procs_by_domain: dict[str, list[dict]] = {}
    for p in ir["processes"]:
        procs_by_domain.setdefault(p["domain"], []).append(p)

    host = [d for d in ir["domains"] if procs_by_domain.get(d["id"]) and d.get("execution") in HOST_EXECUTIONS]
    units: list[Unit] = []
    host_ccs = {d.get("toolchain", {}).get("cc") for d in host if d["kind"] != "fpga"}
    if host:
        software = [d for d in host if d["kind"] != "fpga"]
        if len(host_ccs) <= 1:
            tc = software[0].get("toolchain", {}) if software else host[0].get("toolchain", {})
            units.append(Unit(name="host", kind="cmake", domains=[d["id"] for d in host], cc=tc.get("cc"),
                              cxx=tc.get("cxx"), cflags=list(tc.get("cflags", [])), build_dir=o.build,
                              processes=[p for d in host for p in procs_by_domain[d["id"]]]))
        else:
            for d in host:
                tc = d.get("toolchain", {})
                units.append(Unit(name=d["id"], kind="cmake", domains=[d["id"]], cc=tc.get("cc"), cxx=tc.get("cxx"),
                                  cflags=list(tc.get("cflags", [])), build_dir=o.build / d["id"],
                                  cmake_domain=d["id"], processes=procs_by_domain[d["id"]]))
    for d in ir["domains"]:
        procs = procs_by_domain.get(d["id"])
        if not procs or d.get("execution") in HOST_EXECUTIONS:
            continue
        tc = d.get("toolchain", {})
        bdir = o.build / d["id"]   # target domains get one build tree each
        if d["kind"] == "linux":
            units.append(Unit(name=d["id"], kind="cmake", domains=[d["id"]], cc=tc.get("cc"), cxx=tc.get("cxx"),
                              cflags=list(tc.get("cflags", [])), build_dir=bdir, cmake_domain=d["id"],
                              system={"name": "Linux", "processor": d.get("arch", "")}, processes=procs))
        elif d["kind"] in ("rtos", "baremetal"):   # BAREMETAL: compile check of the bare-metal image too
            units.append(Unit(name=d["id"], kind="compile_check", domains=[d["id"]], cc=tc.get("cc"),
                              cxx=tc.get("cxx"), cflags=list(tc.get("cflags", [])), build_dir=bdir, processes=procs))
        else:
            units.append(Unit(name=d["id"], kind="skipped", domains=[d["id"]], processes=procs,
                              note="FPGA target: built by the vendor FPGA flow from gen/fpga, not by wf build"))
    return units


# --------------------------------------------------------------------------- build

@dataclass
class StepResult:
    unit: str
    kind: str
    status: str                     # "built" | "checked" | "skipped" | "failed"
    message: str
    products: list[str] = field(default_factory=list)
    log: str = ""
    diagnosis: dict | None = None   # for a failed step: first errors, where they are, hints
    log_file: str = ""

    def to_dict(self) -> dict:
        data = {"unit": self.unit, "kind": self.kind, "status": self.status, "message": self.message,
                "products": self.products}
        if self.diagnosis:
            data["diagnosis"] = self.diagnosis
        if self.log_file:
            data["log_file"] = self.log_file
        return data


def _run_tool(cmd: list[str], cwd: Path | None = None, env: dict | None = None, timeout: float | None = None):
    """Run a build tool to its end. If wf is interrupted or dies, the tool and its children go too."""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, errors="replace", preexec_fn=_child_setup())
    except FileNotFoundError as exc:
        raise BuildsysError(f"tool not found: {cmd[0]}", EXIT_MISSING) from exc
    try:
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _signal_group(proc, signal.SIGKILL)
            out, _ = proc.communicate()
            return 124, (out or "") + f"\n{cmd[0]}: timed out after {timeout} s\n"
        return proc.returncode, out
    finally:
        if proc.poll() is None:             # interrupted: take the whole tool tree down
            _signal_group(proc, signal.SIGTERM)
            try:
                proc.wait(timeout=3)
            except (subprocess.TimeoutExpired, BaseException):   # noqa: BLE001
                _signal_group(proc, signal.SIGKILL)
        if proc.stdout is not None:
            proc.stdout.close()


def _tail(text: str, lines: int = 40) -> str:
    rows = text.rstrip().splitlines()
    return "\n".join(rows[-lines:])


def expected_executable(o: Output, unit: Unit, proc: dict) -> Path | None:
    """Where the executable of a process is after a build, or None when it is not there."""
    name = f"wf_{proc['id']}"
    direct = unit.build_dir / name
    if direct.is_file():
        return direct
    for candidate in sorted(unit.build_dir.rglob(name)):
        if candidate.is_file() and os.access(candidate, os.X_OK) and "CMakeFiles" not in candidate.parts:
            return candidate
    return None


def _cmake_unit(o: Output, unit: Unit, strict: bool, jobs: int | None, say) -> StepResult:
    if not (o.gen / "CMakeLists.txt").is_file():
        only_fpga = all(p["kind"] == "fpga" for p in unit.processes)
        return StepResult(unit.name, unit.kind, "skipped",
                          ("this deployment has no software process: there is nothing for `wf build` to compile "
                           "(the FPGA part is in gen/fpga)") if only_fpga else
                          "gen/CMakeLists.txt is missing: generate with the native backend")
    for tool in ("cmake", "ninja"):
        if shutil.which(tool) is None:
            return StepResult(unit.name, unit.kind, "skipped", f"{tool} is not installed")
    if not unit.cc or shutil.which(unit.cc) is None:
        return StepResult(unit.name, unit.kind, "skipped",
                          f"tool chain '{unit.cc}' for domain(s) {', '.join(unit.domains)} is not installed")
    rt = runtime_dir()
    if not (rt / "CMakeLists.txt").is_file():
        return StepResult(unit.name, unit.kind, "skipped", f"the runtime library is not available at {rt}")
    cmd = ["cmake", "-S", str(o.gen), "-B", str(unit.build_dir), "-G", "Ninja",
           "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
           f"-DCMAKE_C_COMPILER={unit.cc}",
           f"-DWF_RUNTIME_DIR={rt}", f"-DWF_USER_DIR={o.user_dir}",
           f"-DWF_STRICT={'ON' if strict else 'OFF'}", f"-DWF_DOMAIN={unit.cmake_domain}"]
    if unit.cxx and shutil.which(unit.cxx):
        cmd.append(f"-DCMAKE_CXX_COMPILER={unit.cxx}")
    if unit.cflags:
        cmd.append(f"-DCMAKE_C_FLAGS={' '.join(unit.cflags)}")
    if unit.system:
        cmd += [f"-DCMAKE_SYSTEM_NAME={unit.system['name']}", f"-DCMAKE_SYSTEM_PROCESSOR={unit.system['processor']}",
                "-DWF_COMPONENT_TESTS=OFF"]
    say(f"[{unit.name}] configuring with {unit.cc} in {unit.build_dir}")
    code, log = _run_tool(cmd)
    if code != 0:
        return StepResult(unit.name, unit.kind, "failed", "cmake configure failed", log=log)
    build = ["cmake", "--build", str(unit.build_dir)]
    if jobs:
        build += ["-j", str(jobs)]
    say(f"[{unit.name}] building")
    code, blog = _run_tool(build)
    log += blog
    if code != 0:
        return StepResult(unit.name, unit.kind, "failed", "build failed", log=log)

    products, missing = [], []
    for proc in unit.processes:
        exe = expected_executable(o, unit, proc)
        if exe is not None:
            products.append(str(exe))
        elif proc["kind"] == "fpga":
            if (o.gen / "fpga" / "sim" / "CMakeLists.txt").is_file():
                missing.append(f"process {proc['id']}: the Verilated model in gen/fpga/sim did not produce wf_{proc['id']}")
            else:
                missing.append(f"process {proc['id']}: no Verilated model was generated (gen/fpga/sim is missing; "
                               "generate with the fpga backend)")
        elif proc["execution"] == "freertos_posix_sim":
            missing.append(f"process {proc['id']}: the FreeRTOS simulator platform is not available in the runtime "
                           "(third_party/freertos not fetched)")
        else:
            missing.append(f"process {proc['id']}: executable wf_{proc['id']} was not built")
    res = StepResult(unit.name, unit.kind, "built", f"{len(products)} executable(s)", products=products, log=log)
    if missing:
        res.status = "skipped" if products or all("not available" in m or "missing" in m for m in missing) else "failed"
        res.message = "; ".join(missing)
    return res


def _compile_check_unit(o: Output, unit: Unit, say) -> StepResult:
    if not unit.cc or shutil.which(unit.cc) is None:
        return StepResult(unit.name, unit.kind, "skipped",
                          f"tool chain '{unit.cc}' for domain(s) {', '.join(unit.domains)} is not installed")
    rt = runtime_dir()
    view = _view(o.ir)
    wanted = {p["id"] for p in unit.processes}
    procs = [p for p in view["processes"] if p["id"] in wanted]
    includes = [rt / "include", o.gen / "common"]
    jobs: list[tuple[Path, list[str], str]] = []      # (source, flags, group)
    for msg in view["messages"]:
        jobs.append((o.gen / "common" / f"{msg['name']}_codec.c", GEN_FLAGS, "generated"))
    jobs.append((o.gen / "common" / "wf_support.c", GEN_FLAGS, "generated"))
    if view["target_transports"]:
        jobs.append((o.gen / "target_stubs" / "wf_target_transports.c", GEN_FLAGS, "generated"))
    seen = set()
    for p in procs:
        includes.append(o.out / p["dir"])
        for v in p["variants"]:
            if (v["id"], v["impl"]) in seen:
                continue
            seen.add((v["id"], v["impl"]))
            includes += [o.out / v["dir"], o.user_dir / v["id"]]
            jobs.append((o.out / v["dir"] / f"{v['id']}_gen.c", GEN_FLAGS, "generated"))
            if v["language"] == "c":
                jobs.append((o.user_dir / v["user_source"], USER_FLAGS, "user"))
            elif v["language"] == "cpp":   # PMR hook (REQ-07): compiled with the domain's C++ compiler
                jobs.append((o.user_dir / v["user_source"], USER_CXX_FLAGS, "user"))
        jobs.append((o.out / p["dir"] / "assembly.c", GEN_FLAGS, "generated"))
        jobs.append((o.out / p["dir"] / "wf_main.c", GEN_FLAGS, "generated"))
    core = sorted(s for s in (rt / "src").glob("*.c") if s.name != "wf_heap_guard.c")
    for src in core:
        jobs.append((src, USER_FLAGS + [f"-I{rt / 'src'}"], "runtime"))
    if any(p["kind"] == "baremetal" for p in procs):    # BAREMETAL hook: the executive and its weak target port
        bm = rt / "platform" / "baremetal"
        for name in ("wf_osal_baremetal.c", "wf_bm_port_target.c", "wf_main_baremetal.c"):
            jobs.append((bm / name, USER_FLAGS + [f"-I{bm}"], "runtime"))

    obj_dir = unit.build_dir / "check"
    obj_dir.mkdir(parents=True, exist_ok=True)
    inc_flags = [f"-I{i}" for i in dict.fromkeys(includes)]
    say(f"[{unit.name}] compile check of {len(jobs)} source(s) with {unit.cc} {' '.join(unit.cflags)}")
    log, failed, counts = "", [], {"generated": 0, "user": 0, "runtime": 0}
    for index, (src, flags, group) in enumerate(jobs):
        if not src.is_file():
            failed.append(f"{src} (missing)")
            continue
        obj = obj_dir / f"{index:03d}_{src.stem}.o"
        compiler = unit.cc
        if src.suffix == ".cpp":   # PMR hook (REQ-07)
            compiler = unit.cxx
            if not compiler or shutil.which(compiler) is None:
                failed.append(f"{src.name} ({group}; C++ tool chain '{compiler}' is not installed)")
                continue
        code, out = _run_tool([compiler, *unit.cflags, *flags, *inc_flags, "-c", str(src), "-o", str(obj)])
        log += out
        if code != 0:
            failed.append(f"{src.name} ({group})")
        else:
            counts[group] += 1
    detail = f"{counts['generated']} generated, {counts['user']} user, {counts['runtime']} runtime core source(s)"
    if failed:
        return StepResult(unit.name, unit.kind, "failed", f"compile check failed for: {', '.join(failed)}", log=log)
    return StepResult(unit.name, unit.kind, "checked",
                      f"compile check only ({detail} compiled to objects with {unit.cc}); nothing was linked or run",
                      log=log)


_COMPILER_ERROR = re.compile(r"^(?P<file>[^\s:][^:\n]*):(?P<line>\d+)(?::\d+)?: (?:fatal )?error: (?P<text>.*)$")
_LINKER_ERROR = re.compile(r"undefined reference to [`'](?P<symbol>[^']+)'|multiple definition of [`'](?P<dup>[^']+)'")
_CMAKE_ERROR = re.compile(r"^CMake Error")


def diagnose_build(o: Output, log: str, limit: int = 12) -> dict:
    """The first errors of a build log and where they are: your code, generated code, or elsewhere."""
    lines, where = [], set()
    gen, user, rt = str(o.gen) + os.sep, str(o.user_dir) + os.sep, str(runtime_dir()) + os.sep
    rows = log.splitlines()
    for index, row in enumerate(rows):
        m = _COMPILER_ERROR.match(row.strip())
        if m:
            path = os.path.abspath(m.group("file")) if os.path.isabs(m.group("file")) else m.group("file")
            if path.startswith(user):
                where.add("user")
            elif path.startswith(gen):
                where.add("generated")
            elif path.startswith(rt):
                where.add("runtime")
            else:
                where.add("generated" if "/gen/" in path else "other")
        elif _LINKER_ERROR.search(row):
            where.add("link")
        elif _CMAKE_ERROR.match(row):
            where.add("cmake")
            row = " ".join(r.strip() for r in rows[index:index + 3] if r.strip())
        else:
            continue
        if len(lines) < limit:
            lines.append(row.strip())
    hints = []
    if "user" in where:
        hints.append(f"the error is in your code under {o.user_dir}: fix it there")
    if "generated" in where:
        hints.append("the error is in generated code under gen/: do not edit it. Usually the model and your code "
                     "disagree (run `wf generate` and read its user code lines); if the model alone causes it, "
                     "that is a defect of the generator and worth a report")
    if "link" in where:
        hints.append("the linker misses or finds twice a function: a hook the model requires is not defined in "
                     "your code, or is defined in two files (`wf generate` lists missing hooks)")
    if "cmake" in where:
        hints.append("CMake refused the generated project: usually two ids of the model that become the same "
                     "target or file name")
    if "runtime" in where:
        hints.append("the error is in the WaveForge runtime: that is a defect of the installation, not of your model")
    return {"errors": lines, "where": sorted(where), "hints": hints}


def check_hooks(o: Output) -> list[dict]:
    """Model evolution check: user sources that lack hooks the current model calls.

    The same comparison as `wf generate` prints, from the IR saved in the output directory.
    """
    try:
        from wf.generators import native
        arts = native.plan(o.ir)
    except Exception:   # noqa: BLE001 - an IR of another tool version: the compiler will speak instead
        return []
    reports = artifacts.check_user_code(arts, o.user_dir)
    for rep in reports:
        rep.pop("new_hooks_text", None)
        hint = artifacts.new_hooks_path(rep["path"])
        if rep["missing_hooks"] and (o.out / hint).is_file():
            rep["new_hooks_file"] = hint
    return reports


def build(o: Output, strict: bool = False, jobs: int | None = None, say=None,
          hook_check: bool = True) -> tuple[int, list[StepResult]]:
    """Build every unit of the output directory. Returns (exit code, results)."""
    say = say or (lambda text: print(text, file=sys.stderr))
    results: list[StepResult] = []
    reports = check_hooks(o) if hook_check else []
    if any(rep["missing_hooks"] for rep in reports):
        # Stop before the compiler: the linker would only say "undefined reference".
        text = "\n".join(artifacts.format_user_code_report(reports, o.out))
        missing = sum(len(rep["missing_hooks"]) for rep in reports)
        res = StepResult("user code", "hooks", "failed",
                         f"{missing} hook(s) that the model requires are not defined in your code "
                         "(nothing was compiled; --no-hook-check skips this check)", log=text + "\n")
        res.diagnosis = {"errors": text.splitlines(), "where": ["hooks"],
                         "hints": ["add the hooks (their template text is in the file named above), or run "
                                   "`wf generate` again if the model changed since"]}
        results.append(res)
    else:
        for line in artifacts.format_user_code_report(reports, o.out):
            say(f"note: {line}")
        for unit in plan_units(o):
            if unit.kind == "cmake":
                res = _cmake_unit(o, unit, strict, jobs, say)
            elif unit.kind == "compile_check":
                res = _compile_check_unit(o, unit, say)
            else:
                res = StepResult(unit.name, unit.kind, "skipped", unit.note)
            if res.status == "failed":
                res.diagnosis = diagnose_build(o, res.log)
            results.append(res)
            (unit.build_dir or o.build).mkdir(parents=True, exist_ok=True)
            log_path = (unit.build_dir or o.build) / f"wf-build-{unit.name}.log"
            log_path.write_text(res.log)
            res.log_file = str(log_path)
    if any(r.status == "failed" for r in results):
        code = EXIT_BUILD
    elif any(r.status == "skipped" and r.kind != "skipped" for r in results):
        code = EXIT_MISSING
    else:
        code = EXIT_OK
    state = {"strict": strict, "exit_code": code, "units": [r.to_dict() for r in results]}
    o.build.mkdir(parents=True, exist_ok=True)
    (o.build / "wf-build.json").write_text(json.dumps(state, indent=2) + "\n")
    return code, results


def print_build(results: list[StepResult], stream=None) -> None:
    stream = stream or sys.stderr
    for r in results:
        print(f"  {r.unit:10} {r.status:8} {r.message}", file=stream)
        if r.status != "failed":
            continue
        diag = r.diagnosis or {}
        if diag.get("errors"):
            for line in diag["errors"]:
                print(f"      {line}", file=stream)
        elif r.log:
            print(_tail(r.log, 25), file=stream)
        for hint in diag.get("hints", []):
            print(f"    hint: {hint}", file=stream)
        if r.log_file:
            print(f"    full log: {r.log_file}", file=stream)


# --------------------------------------------------------------------------- run

def host_runnable(o: Output) -> str | None:
    """None when every process of the deployment runs on this machine, else the reason."""
    targets = [p["id"] for p in o.ir["processes"] if p["execution"] not in HOST_EXECUTIONS]
    if targets:
        return (f"deployment '{o.ir['deployment']}' targets board '{o.ir['board']['id']}': "
                f"process(es) {', '.join(targets)} run on hardware, not on this host")
    return None


def _find_executables(o: Output) -> tuple[dict[str, Path], list[str]]:
    found, missing = {}, []
    for unit in plan_units(o):
        if unit.kind != "cmake":
            continue
        for proc in unit.processes:
            exe = expected_executable(o, unit, proc) if unit.build_dir.is_dir() else None
            if exe is None:
                missing.append(proc["id"])
            else:
                found[proc["id"]] = exe
    return found, missing


def _sca_executables(o: Output, exes: dict[str, Path]) -> dict[str, Path]:
    """B1, `wf run --sca`: wf_<process>_sca (gen/sca/framework, built by `wf build` with the sca backend) in
    place of wf_<process> for each process that has one. The other processes run as they are."""
    replaced = dict(exes)
    for pid in exes:
        found = [p for p in sorted(o.build.rglob(f"wf_{pid}_sca")) if p.is_file() and os.access(p, os.X_OK)]
        if found:
            replaced[pid] = found[0]
    if replaced == exes:
        raise BuildsysError(f"--sca: no process has an SCA entry point (wf_<process>_sca) in {o.build}; generate "
                            "with --backends native,sca for a deployment with a Linux process and run `wf build`",
                            EXIT_MISSING)
    return replaced


def _controlled_processes(o: Output, plain: dict[str, Path], exes: dict[str, Path]) -> set[str]:
    """WP-F, `wf run --sca`: the RTOS-simulator processes that a wf_<process>_sca of a Linux process drives
    over the control link. They run with --control: they set up and wait, and the facade's
    ApplicationFactory and ApplicationManager initialise, start, stop and release their components."""
    procs = {p["id"]: p for p in o.ir["processes"]}
    facade = [pid for pid in exes if exes[pid] != plain[pid]
              and procs[pid].get("kind") == "linux" and procs[pid].get("execution") == "native_process"]
    if not facade:
        return set()
    controlled = set()
    # XCVR-LAST: create() drives only the application components of a remote process, not its
    # devices (wf.generators.sca.framework.split). A process that hosts devices only (the
    # transceiver of examples/transceiver_loopback host_split) runs on its own, as its platform
    # node would; with --control it would wait for a link the facade never opens.
    kinds = {i["id"]: i.get("kind") for i in o.ir["instances"]}
    for pid, proc in procs.items():
        if (pid in exes and exes[pid] == plain[pid] and proc.get("instances")
                and any(kinds.get(i) == "application" for i in proc["instances"])
                and proc.get("execution") in ("freertos_posix_sim", "baremetal_host_sim")):   # BAREMETAL: also bare metal
            try:
                if exes[pid].stat().st_size <= 256 * 1024 * 1024 and CONTROL_OPTION.encode() in exes[pid].read_bytes():
                    controlled.add(pid)
            except OSError:
                pass
    return controlled


def _parse_result(stdout: str) -> tuple[dict | None, str | None]:
    lines = [ln for ln in stdout.splitlines() if ln.startswith(RESULT_PREFIX)]
    if not lines:
        return None, "no WF_RESULT line"
    if len(lines) > 1:
        return None, f"{len(lines)} WF_RESULT lines (exactly one expected)"
    try:
        obj = json.loads(lines[0][len(RESULT_PREFIX):])
    except ValueError as exc:
        return None, f"WF_RESULT is not valid JSON: {exc}"
    if not isinstance(obj, dict):
        return None, "WF_RESULT is not a JSON object"
    return obj, None


def _cleanup_shm(run_id: str) -> list[str]:
    removed = []
    shm = Path("/dev/shm")
    if shm.is_dir():
        try:
            entries = list(shm.iterdir())
        except OSError:
            entries = []
        for entry in entries:
            if run_id in entry.name:
                try:
                    entry.unlink()
                    removed.append(entry.name)
                except OSError:
                    pass
    return sorted(removed)


def leaked_shm(removed: list[str], ended_by_force, exit_codes: list) -> list[str]:
    """R25 (review 02): the shared-memory objects that are a leak of the processes, not of the stop.

    The runtime removes the objects it owns in release(), also on SIGINT/SIGTERM (wf_runtime_init
    turns them into an orderly stop) and when wf dies (PR_SET_PDEATHSIG sends SIGTERM). Objects can
    therefore only stay behind when a process did not run that clean-up: it was killed (SIGKILL),
    ended by a second SIGTERM, or died from a signal (exit code < 0). When every process exited
    through its own code (exit code >= 0, by itself or after wf's first SIGTERM), everything wf had
    to remove is a leak, and the run fails instead of hiding it in leftover_shm_removed.
    """
    if ended_by_force or any(code is None or code < 0 for code in exit_codes):
        return []
    return sorted(removed)


def _cleanup_sockets(ir: dict, run_id: str, run_dir: Path) -> list[str]:
    """Socket files of this run: in the run directory and in directories the model configures."""
    removed = []
    places = {run_dir}
    for conn in ir.get("connections", []):
        directory = ((conn.get("transport") or {}).get("config") or {}).get("directory")
        if isinstance(directory, str) and directory:
            places.add(Path(directory))
    for place in places:
        try:
            entries = list(place.iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if stat.S_ISSOCK(entry.lstat().st_mode) and (place == run_dir or run_id in entry.name):
                    entry.unlink()
                    removed.append(str(entry))
            except OSError:
                pass
    return sorted(removed)


def _merge_summary(ir: dict, reports: dict[str, dict]) -> dict:
    instances: dict[str, dict] = {}
    connections: dict[str, dict] = {}
    contexts: dict[str, dict] = {}
    links: dict[str, dict] = {}   # R20: peer liveness, "<process>:<connection id>"
    connection_test = None
    component_test = None
    violations = 0
    guard = []
    for pid, rep in reports.items():
        res = rep.get("result") or {}
        test = res.get("connection_test")
        if isinstance(test, dict) and (connection_test is None or "passed" in test):
            connection_test = {**test, "process": pid}     # the process with the sending end ran the test
        test = res.get("component_test")
        if isinstance(test, dict) and (component_test is None or test.get("here")):
            component_test = {**test, "process": pid}      # the process that holds the instance ran the test
        violations += int(res.get("heap_violations", 0) or 0)
        if res:
            guard.append(bool(res.get("heap_guard")))
        for iid, inst in (res.get("instances") or {}).items():
            instances[iid] = {**inst, "process": pid}
        for name, ctx in (res.get("contexts") or {}).items():
            contexts[f"{pid}:{name}"] = ctx
        for lid, lnk in (res.get("links") or {}).items():
            if isinstance(lnk, dict):
                links[f"{pid}:{lid}"] = {**lnk, "process": pid, "connection": lid}
        for cid, conn in (res.get("connections") or {}).items():
            merged = connections.setdefault(cid, {"sent": 0, "delivered": 0, "full": 0, "dropped": 0,
                                                  "deadline_miss": 0, "sides": {}})
            role = conn.get("role", "local")
            merged["sides"][role] = {"process": pid, **{k: v for k, v in conn.items() if k != "role"}}
            merged["dropped"] += int(conn.get("dropped", 0) or 0)
            merged["deadline_miss"] += int(conn.get("deadline_miss", 0) or 0)
            if role in ("local", "tx"):
                merged["sent"] = int(conn.get("sent", 0) or 0)
                merged["full"] = int(conn.get("full", 0) or 0)
                if "refused" in conn:       # sends refused while the connection was disconnected
                    merged["refused"] = int(conn["refused"] or 0)
                if "connected" in conn:
                    merged["connected"] = bool(conn["connected"])
            if role in ("local", "rx"):
                merged["delivered"] = int(conn.get("delivered", 0) or 0)
            # "abandoned": frames a process had taken on and could not pass on when it stopped
            # (the Verilated FPGA bridge reconciles its links at stop and then reports failed).
            for extra in ("malformed", "version_mismatch", "seq_gaps", "seq_backwards", "errors", "abandoned"):
                if extra in conn:
                    merged[extra] = merged.get(extra, 0) + int(conn[extra] or 0)
    for conn in ir["connections"]:
        if conn["id"] in connections:
            merged = connections[conn["id"]]
            merged["scope"] = conn["scope"]
            merged["transport"] = conn["transport"]["id"]
            merged["overflow"] = conn.get("overflow", "return_full")
            merged["lossy"] = merged["overflow"] in LOSSY_POLICIES
    for merged in connections.values():
        balance = _link_balance(merged)
        if balance is not None:
            merged["reconciliation"] = balance
    dropped_lossy = sum(c["dropped"] for c in connections.values() if c.get("lossy"))
    dropped = sum(c["dropped"] for c in connections.values())
    guard_on = bool(guard) and all(guard)
    return {
        # Without the heap guard nothing was measured: null, not a zero that reads like a result.
        "heap_violations": violations if guard_on else None,
        "heap_guard": guard_on,
        "dropped": dropped,
        "dropped_lossy": dropped_lossy,               # on links whose policy allows loss: reported, not judged
        "dropped_reliable": dropped - dropped_lossy,  # on return_full links: these fail the run
        "messages_moved": sum(max(c["sent"], c["delivered"]) for c in connections.values()),
        "model_connections": len(ir["connections"]),
        "deadline_miss": sum(c["deadline_miss"] for c in connections.values()),
        "abandoned_at_stop": sum(c.get("abandoned", 0) for c in connections.values()),
        "instances": instances,
        "connections": connections,
        "contexts": contexts,
        "links": links,
        # R20: a peer whose heartbeat stopped while it was attached (killed or hung). Detection only.
        "peer_lost": sum(int(lnk.get("peer_lost", 0) or 0) for lnk in links.values()),
        **({"connection_test": connection_test} if connection_test is not None else {}),
        **({"component_test": component_test} if component_test is not None else {}),
    }


def _link_balance(merged: dict) -> dict | None:
    """Sender's count against receiver's count on a link whose two ends are in different processes.

    gap = sent (by the sending process) - delivered (by the receiving process) - dropped (either side)
          - rejected (send errors, malformed and version-mismatched frames, frames abandoned at stop).
    Each process counts only its own end, so this comparison is the only place where a message
    that one process sent and the other never saw shows up. None when the two ends are not
    both reported by different processes (local links, or a process without a result).
    """
    tx, rx = merged["sides"].get("tx"), merged["sides"].get("rx")
    if not tx or not rx or tx.get("process") == rx.get("process"):
        return None

    def n(side: dict, key: str) -> int:
        try:
            return int(side.get(key, 0) or 0)
        except (TypeError, ValueError):
            return 0
    sent, delivered = n(tx, "sent"), n(rx, "delivered")
    dropped = n(tx, "dropped") + n(rx, "dropped")
    rejected = (n(tx, "errors") + n(tx, "abandoned") + n(rx, "malformed") + n(rx, "version_mismatch")
                + n(rx, "abandoned"))
    return {"sender": tx.get("process"), "receiver": rx.get("process"), "sent": sent, "delivered": delivered,
            "dropped": dropped, "rejected": rejected, "gap": sent - delivered - dropped - rejected}


def judge_link_balances(summary: dict, clean_stop: bool) -> None:
    """Classify the gap of every cross-process link (F-03 of review 05) and total it in the summary.

    - gap 0: "balanced".
    - The run did not end cleanly (a timer stop with --duration-ms, a timeout, an interrupt, a
      process that failed or was killed): the processes stopped independently, so messages can be
      in a queue or a ring at that moment. "in_flight_at_stop", reported only.
    - Clean stop (a component requested it, every process ended ok): "unaccounted". On a
      return_full link this fails the run (acceptance "no_drops"); on a lossy link it is reported.
      On lossy links the figure is approximate: a drop_new sender counts its drops outside "sent".
    """
    summary["clean_stop"] = clean_stop
    in_flight = unaccounted_reliable = unaccounted_lossy = lost_with_peer = 0
    # R20: connections on which one end saw its peer lost; their gap is explained by that loss.
    peer_lost_on = {lnk.get("connection") for lnk in (summary.get("links") or {}).values()
                    if int(lnk.get("peer_lost", 0) or 0) > 0}
    for cid, conn in summary["connections"].items():
        bal = conn.get("reconciliation")
        if bal is None:
            continue
        gap = bal["gap"]
        if gap == 0:
            bal["status"] = "balanced"
        elif cid in peer_lost_on:
            bal["status"] = "peer_lost"
            lost_with_peer += abs(gap)
        elif not clean_stop:
            bal["status"] = "in_flight_at_stop"
            in_flight += gap
        else:
            bal["status"] = "unaccounted"
            if conn.get("lossy"):
                unaccounted_lossy += abs(gap)
            else:
                unaccounted_reliable += abs(gap)
    summary["in_flight_at_stop"] = in_flight
    summary["lost_with_peer"] = lost_with_peer               # R20: gap on links whose peer was lost
    summary["unaccounted_reliable"] = unaccounted_reliable   # return_full links, clean stop: fails the run
    summary["unaccounted_lossy"] = unaccounted_lossy         # lossy links: reported only


def nothing_moved(summary: dict) -> bool:
    """True when the model has connections and no message crossed any of them."""
    return bool(summary.get("model_connections")) and not summary.get("messages_moved")


def acceptance_of(report: dict) -> dict:
    """The one acceptance rule of `wf run` and `wf test`.

    A run is accepted when every process reported status ok and exit code 0, no message was
    dropped on a connection whose overflow policy is return_full, and no heap violation was
    counted. Drops on connections declared lossy (drop_new, drop_oldest, keep_latest) are
    reported and do not fail the run. "no drop" also covers the messages that one process sent
    on a return_full link to another process and that the other process neither delivered nor
    counted as dropped or rejected, after a clean stop (`judge_link_balances`).
    """
    summary = report["summary"]
    return {
        "processes_ok": all(p["ok"] for p in report["processes"].values()),
        "no_drops": summary["dropped_reliable"] == 0 and not summary.get("unaccounted_reliable"),
        "no_heap_violations": not summary["heap_violations"],
    }


_OVERRIDE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)=(.+)$", re.S)
_INT_RANGES = {"u8": (0, 2**8 - 1), "u16": (0, 2**16 - 1), "u32": (0, 2**32 - 1), "u64": (0, 2**64 - 1),
               "i8": (-2**7, 2**7 - 1), "i16": (-2**15, 2**15 - 1), "i32": (-2**31, 2**31 - 1),
               "i64": (-2**63, 2**63 - 1)}
_INT_TEXT = re.compile(r"^([+-]?)(0[xX][0-9a-fA-F]+|[0-9]+)$")
_REAL_TEXT = re.compile(r"^[+-]?((\d+\.?\d*|\.\d+)([eE][+-]?\d+)?|0[xX]([0-9a-fA-F]+\.?[0-9a-fA-F]*|\.[0-9a-fA-F]+)([pP][+-]?\d+)?)$")
_FLT_MAX = 3.4028234663852886e38


def value_problem(prop: dict, text: str) -> str | None:
    """Why `text` is not a value of the property type, or None. The same rules as the process applies."""
    kind = prop.get("type")
    if kind in _INT_RANGES:
        low, high = _INT_RANGES[kind]
        m = _INT_TEXT.match(text)
        if not m or (low == 0 and m.group(1)):
            return f"'{text}' is not {'an unsigned' if low == 0 else 'a signed'} integer (decimal, or hex with 0x)"
        digits = m.group(2)
        # Decimal, or hexadecimal with an explicit 0x. A leading 0 is not octal: "010" is ten.
        value = int(digits, 16) if digits[:2].lower() == "0x" else int(digits, 10)
        if m.group(1) == "-":
            value = -value
        if not low <= value <= high:
            return f"{text} is outside the range of {kind} ({low} to {high})"
        return None
    if kind == "bool":
        return None if text in ("true", "false", "1", "0") else f"'{text}' is not a bool (true, false, 1 or 0)"
    if kind in ("f32", "f64"):
        if not _REAL_TEXT.match(text):
            return f"'{text}' is not a finite number"
        try:
            value = float.fromhex(text) if "x" in text.lower() else float(text)
        except (ValueError, OverflowError):
            return f"'{text}' is not a finite number"
        if not math.isfinite(value) or (kind == "f32" and abs(value) > _FLT_MAX):
            return f"{text} is outside the range of {kind}"
        return None
    if kind == "string" and not text.startswith('"'):
        limit = prop.get("max_length")
        if isinstance(limit, int) and len(text.encode("utf-8", "replace")) > limit:
            return f"the text is longer than max_length {limit}"
    return None     # struct, sequence and quoted text: checked by the process that owns the instance


def check_overrides(ir: dict, overrides: list[str] | None) -> None:
    """Reject a --set that cannot work before any process is started.

    Every process gets every --set and ignores the ones for instances it does not host, so
    a misspelt name or a value of the wrong type would otherwise fail in one process while
    the others wait for it. Whether the component accepts a well-formed value (on_configure)
    is still decided by the process that owns the instance.
    """
    instances = {i["id"]: i for i in ir["instances"]}
    for spec in overrides or []:
        m = _OVERRIDE.match(spec)
        if not m:
            raise BuildsysError(f"--set {spec}: expected <instance>.<property>=<value>", EXIT_USAGE)
        iid, pid, text = m.groups()
        if iid not in instances:
            raise BuildsysError(f"--set {spec}: no instance '{iid}' in deployment '{ir['deployment']}' "
                                f"(instances: {', '.join(sorted(instances))})", EXIT_USAGE)
        inst = instances[iid]
        prop = next((q for q in inst["properties"] if q["id"] == pid), None)
        if prop is None:
            names = ", ".join(q["id"] for q in inst["properties"] if q["access"] == "readwrite")
            raise BuildsysError(f"--set {spec}: instance '{iid}' has no property '{pid}' (read-write: {names})",
                                EXIT_USAGE)
        if prop["access"] != "readwrite":
            raise BuildsysError(f"--set {spec}: property '{pid}' of '{iid}' is read-only", EXIT_USAGE)
        if "configure" not in prop.get("kinds", ["configure"]):
            raise BuildsysError(f"--set {spec}: property '{pid}' of '{iid}' is not of kind 'configure' "
                                f"(kinds: {', '.join(prop['kinds'])}); only configure properties can be set",
                                EXIT_USAGE)
        problem = value_problem(prop, text)
        if problem:
            raise BuildsysError(f"--set {spec}: {problem} (property '{pid}' of '{iid}' has type {prop.get('type')})",
                                EXIT_USAGE)


def check_run_options(duration_ms, timeout_s) -> None:
    """Range checks for callers that do not come through the command line parser."""
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 0 <= duration_ms <= MAX_DURATION_MS:
        raise BuildsysError(f"--duration-ms {duration_ms}: expected a whole number of milliseconds from 0 "
                            f"(no limit) to {MAX_DURATION_MS}", EXIT_USAGE)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) \
            or not 0 < timeout_s <= MAX_TIMEOUT_S:
        raise BuildsysError(f"--timeout-s {timeout_s}: expected a number of seconds greater than 0", EXIT_USAGE)


def duration_ms_arg(text: str) -> int:
    """argparse type of --duration-ms."""
    import argparse
    try:
        value = int(text, 10)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number of milliseconds") from None
    if not 0 <= value <= MAX_DURATION_MS:
        raise argparse.ArgumentTypeError(f"{text} is out of range (0 = no limit, at most {MAX_DURATION_MS} ms)")
    return value


def control_ms_arg(text: str) -> int:
    """argparse type of --control-loss-ms / --control-abandon-ms (WP-F)."""
    import argparse
    value = _control_ms(text)
    if value is None:
        raise argparse.ArgumentTypeError(f"'{text}' is not a whole number of milliseconds in 1..{CONTROL_MS_MAX}")
    return value


def _control_ms(text) -> int | None:
    """The value the runtime's wf_ctl_parse_ms accepts (decimal digits only, 1..CONTROL_MS_MAX), or None."""
    text = str(text)
    if not text.isascii() or not text.isdigit() or len(text) > 9:
        return None
    value = int(text, 10)
    return value if 1 <= value <= CONTROL_MS_MAX else None


def control_times(loss_ms: int | None = None, abandon_ms: int | None = None, environ=None) -> dict[str, int]:
    """WP-F: the liveness times a `wf run --sca` gives its processes: the option, else the
    environment variable, else the runtime's default. BuildsysError (usage) for a bad value."""
    environ = os.environ if environ is None else environ
    out = {}
    for key, given in (("loss_ms", loss_ms), ("abandon_ms", abandon_ms)):
        name, default = CONTROL_TIMES[key]
        option = "--control-" + key.replace("_ms", "-ms")
        if given is not None:
            if _control_ms(given) is None:
                raise BuildsysError(f"{option} {given}: not a whole number of milliseconds in 1..{CONTROL_MS_MAX}",
                                    EXIT_USAGE)
            out[key] = int(given)
        elif environ.get(name):
            value = _control_ms(environ[name])
            if value is None:
                raise BuildsysError(f"{name}={environ[name]!r} in the environment: not a whole number of "
                                    f"milliseconds in 1..{CONTROL_MS_MAX}", EXIT_USAGE)
            out[key] = value
        else:
            out[key] = default
    return out


def timeout_s_arg(text: str) -> float:
    """argparse type of --timeout-s."""
    import argparse
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a number of seconds") from None
    if not math.isfinite(value) or not 0 < value <= MAX_TIMEOUT_S:
        raise argparse.ArgumentTypeError(f"{text} is out of range (a number of seconds greater than 0)")
    return value


class _Tail:
    """Follows a growing log file and tells when a marker line appeared."""

    def __init__(self, path: Path, marker: str):
        self.path, self.marker = path, marker.encode()
        self.offset = 0
        self.carry = b"\n"          # the start of the file is the start of a line
        self.seen = False

    def poll(self) -> bool:
        if self.seen:
            return True
        try:
            with open(self.path, "rb") as stream:
                stream.seek(self.offset)
                data = stream.read(1 << 20)
        except OSError:
            return False
        if not data:
            return False
        self.offset += len(data)
        buf = self.carry + data
        if b"\n" + self.marker + b"\n" in buf:
            self.seen = True
            return True
        cut = buf.rfind(b"\n")
        rest = buf[cut:] if cut >= 0 else b""
        self.carry = rest if 0 < len(rest) <= len(self.marker) + 1 else b"-"
        return False


def _read_log(path: Path) -> tuple[str, int]:
    """(text of the end of a log file, bytes skipped at its start)."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as stream:
            skipped = max(0, size - READ_LOG_BYTES)
            stream.seek(skipped)
            data = stream.read()
    except OSError:
        return "", 0
    return data.decode("utf-8", errors="replace"), skipped


def _capped_lines(lines: list[str], path: Path, count: int = 50) -> tuple[list[str], bool]:
    """The last `count` lines, at most REPORT_LOG_BYTES of them; the full text stays in `path`.

    Returns (lines, True when the byte limit cut something: a marker line then says so).
    """
    kept: list[str] = []
    used = 0
    cut = False
    for line in reversed(lines[-count:]):
        raw = line.encode("utf-8", "replace")
        if used + len(raw) + 1 > REPORT_LOG_BYTES:
            room = REPORT_LOG_BYTES - used - 128
            if room > 0:
                kept.append(f"[line cut: {len(raw)} bytes] ... " + raw[-room:].decode("utf-8", "ignore"))
            cut = True
            break
        kept.append(line)
        used += len(raw) + 1
    kept.reverse()
    if cut:
        kept.insert(0, f"[output truncated: more than {REPORT_LOG_BYTES // 1024} KiB; the full log is in {path}]")
    return kept, cut


def _supports_linger(exe: Path) -> bool:
    """Whether an executable knows the orderly-stop option.

    Asked of the executable itself, not of its source: an output directory that was
    generated again and not yet rebuilt, or built by an older WaveForge, must still run.
    """
    try:
        if exe.stat().st_size > 256 * 1024 * 1024:
            return False
        return LINGER_OPTION.encode() in exe.read_bytes()
    except OSError:
        return False


def run(o: Output, duration_ms: int = 0, timeout_s: float = 60.0, overrides: list[str] | None = None,
        quiet: bool = True, cycle_connection: str | None = None,
        cycle_component: str | None = None, sca: bool = False,
        control_loss_ms: int | None = None, control_abandon_ms: int | None = None) -> tuple[int, dict]:
    """Launch every process of a host deployment and aggregate the WF_RESULT lines.

    Stop order. A process whose component requested stop (or whose duration elapsed) prints
    WF_STOP_REQUESTED and keeps running; wf then stops the other processes first and that
    process last, so what the others still had to send is received and counted, and no
    message is dropped only because the receiver left early.

    Interrupts. SIGINT, SIGTERM and SIGHUP stop every process, the shared memory objects and
    sockets of the run are removed, the partial report is returned with exit code 128 + signal.
    """
    reason = host_runnable(o)
    if reason:
        raise BuildsysError(reason + "; `wf run` only runs host deployments", EXIT_MISSING)
    check_run_options(duration_ms, timeout_s)
    check_overrides(o.ir, overrides)
    if not sca and (control_loss_ms is not None or control_abandon_ms is not None):   # WP-F hook
        raise BuildsysError("--control-loss-ms / --control-abandon-ms apply to the control link of "
                            "`wf run --sca` only", EXIT_USAGE)
    times = control_times(control_loss_ms, control_abandon_ms) if sca else {}   # WP-F hook
    if cycle_connection is not None and cycle_connection not in {c["id"] for c in o.ir["connections"]}:
        raise BuildsysError(f"--cycle-connection {cycle_connection}: no such connection in deployment "
                            f"'{o.ir['deployment']}' (connections: "
                            f"{', '.join(c['id'] for c in o.ir['connections'])})", EXIT_USAGE)
    native = [i["id"] for i in o.ir["instances"]
              if next((p for p in o.ir["processes"] if i["id"] in p["instances"]), {}).get("kind") != "fpga"]
    if cycle_component is not None and cycle_component not in native:
        raise BuildsysError(f"--cycle-component {cycle_component}: no such software instance in deployment "
                            f"'{o.ir['deployment']}' (instances: {', '.join(native)})", EXIT_USAGE)
    exes, missing = _find_executables(o)
    if missing:
        raise BuildsysError(f"no executable for process(es) {', '.join(missing)} in {o.build}; "
                            "run `wf build` (it reports why a process cannot be built)", EXIT_MISSING)
    controlled: set[str] = set()
    if sca:   # B1: the process(es) that have one run under the SCA framework facade (wf_<process>_sca)
        plain = exes
        exes = _sca_executables(o, exes)
        controlled = _controlled_processes(o, plain, exes)   # WP-F hook

    ir = o.ir
    kinds = {i["id"]: i["kind"] for i in ir["instances"]}
    procs = {p["id"]: p for p in ir["processes"]}
    primary = [p["id"] for p in ir["processes"] if any(kinds[i] == "application" for i in p["instances"])
               and p["kind"] != "fpga"] or list(procs)
    run_id = "r" + secrets.token_hex(6)
    run_dir = o.out / "run" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, WF_RUN_ID=run_id)
    for key, value in times.items():   # WP-F hook: the control link's liveness times, for every process
        env[CONTROL_TIMES[key][0]] = str(value)
    args: list[str] = []
    if duration_ms:
        args += ["--duration-ms", str(int(duration_ms))]
    for spec in overrides or []:
        args += ["--set", spec]
    if cycle_connection is not None:
        # Every process gets it; the one with the sending end disconnects, checks and reconnects.
        args += ["--cycle-connection", cycle_connection]
    if cycle_component is not None:
        # Every process gets it; the one that holds the instance stops and starts it.
        args += ["--cycle-component", cycle_component]
    if quiet:
        args.append("--quiet")

    children: dict[str, subprocess.Popen] = {}
    files = {}
    tails: dict[str, _Tail] = {}
    started = time.monotonic()
    timed_out = False
    interrupted: int | None = None
    requesters: list[str] = []          # processes that announced their stop, in order
    terminated: set[str] = set()
    forced: set[str] = set()            # needed a second SIGTERM
    killed: set[str] = set()
    removed: list[str] = []

    def alive(pids) -> list[str]:
        return [pid for pid in pids if pid in children and children[pid].poll() is None]

    def terminate(pids, grace_s: float) -> None:
        """SIGTERM, then wait for the exit; a second interrupt cuts the wait short."""
        targets = alive(pids)
        for pid in targets:
            _signal_group(children[pid], signal.SIGTERM)
            if pid not in requesters:
                terminated.add(pid)
        limit = time.monotonic() + grace_s
        while alive(targets) and time.monotonic() < limit and _SIGNALS.count < 2:
            time.sleep(0.002)

    with _deferred_signals():
        try:
            try:
                # Receivers of links wait for their peers, so the start order does not matter.
                for pid in sorted(procs, key=lambda p: (p in primary, p)):
                    out_f = open(run_dir / f"{pid}.stdout", "wb")
                    err_f = open(run_dir / f"{pid}.stderr", "wb")
                    files[pid] = (out_f, err_f)
                    extra = [LINGER_OPTION, str(LINGER_MS)] if _supports_linger(exes[pid]) else []
                    if extra:
                        tails[pid] = _Tail(run_dir / f"{pid}.stdout", STOP_MARKER)
                    if pid in controlled:   # WP-F hook: started and stopped by the facade's process
                        extra.append(CONTROL_OPTION)
                    children[pid] = subprocess.Popen([str(exes[pid]), *args, *extra], stdout=out_f, stderr=err_f,
                                                     env=env, cwd=run_dir, stdin=subprocess.DEVNULL,
                                                     preexec_fn=_child_setup())
                deadline = started + timeout_s
                while True:
                    if _SIGNALS.pending is not None:
                        interrupted = _SIGNALS.pending
                        break
                    for pid, tail in tails.items():
                        if pid not in requesters and tail.poll():
                            requesters.append(pid)
                    if requesters:
                        break          # a process decided to stop: begin the orderly stop
                    if any(children[p].poll() is not None for p in primary):
                        break          # an application process finished: the run is over
                    if all(c.poll() is not None for c in children.values()):
                        break
                    if any(c.poll() not in (None, 0) for c in children.values()):
                        break          # a process failed: the others would only wait for it
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    time.sleep(0.002)
            except KeyboardInterrupt:   # no handler installed (library use): the same as SIGINT
                interrupted = signal.SIGINT
            # Orderly stop: everyone who did not ask for the stop goes first, while the
            # requesters still receive; then the requesters. After a time-out or an interrupt
            # there is no order to keep.
            try:
                if requesters and interrupted is None and not timed_out:
                    terminate([pid for pid in children if pid not in requesters], TERMINATE_GRACE_S)
                    for pid, tail in tails.items():      # late announcements still count as "self"
                        if pid not in requesters and tail.poll():
                            requesters.append(pid)
                            terminated.discard(pid)
                terminate(list(children), TERMINATE_GRACE_S)
                # A process that is still there did not react to the stop request. The runtime
                # ends it on a second SIGTERM that comes a second or more after the first (it
                # then leaves its shared memory behind, which is removed below); SIGKILL is
                # the last resort, in the finally clause.
                hung = alive(children)
                if hung:
                    forced.update(hung)
                    for pid in hung:
                        _signal_group(children[pid], signal.SIGTERM)
                    limit = time.monotonic() + SECOND_TERM_GRACE_S
                    while alive(hung) and time.monotonic() < limit and _SIGNALS.count < 3:
                        time.sleep(0.002)
            except KeyboardInterrupt:
                interrupted = interrupted or signal.SIGINT
            if interrupted is None and _SIGNALS.pending is not None:
                interrupted = _SIGNALS.pending
        finally:
            # Whatever happened above: no process and no endpoint of this run stays behind.
            for pid, child in children.items():
                if child.poll() is None:
                    _signal_group(child, signal.SIGKILL)
                    killed.add(pid)
                try:
                    child.wait(timeout=5)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    pass
            for out_f, err_f in files.values():
                out_f.close()
                err_f.close()
            removed = _cleanup_shm(run_id)
            removed_sockets = _cleanup_sockets(ir, run_id, run_dir)
    elapsed = time.monotonic() - started

    reports: dict[str, dict] = {}
    all_ok = not timed_out and interrupted is None
    for pid in sorted(procs):
        stdout_path, stderr_path = run_dir / f"{pid}.stdout", run_dir / f"{pid}.stderr"
        stdout, skipped = _read_log(stdout_path)
        stderr, _ = _read_log(stderr_path)
        result, problem = _parse_result(stdout)
        code = children[pid].returncode if pid in children else None
        is_fpga = procs[pid]["kind"] == "fpga"
        if result is not None:
            ok = result.get("status") == "ok" and int(result.get("heap_violations", 0) or 0) == 0 and code == 0
            if not ok and problem is None:
                if result.get("status") != "ok" and result.get("result") == "failed" and "failed_step" not in result:
                    why = [ln.split("run result failed:", 1)[1].strip() for ln in stdout.splitlines()
                           if "run result failed:" in ln]
                    if result.get("result_reason"):
                        why.append(str(result["result_reason"]))
                    problem = "a component declared the run failed" + (f": {why[-1]}" if why and why[-1] else "")
                elif result.get("status") != "ok":
                    problem = f"status {result.get('status')}" + (
                        f" at step {result['failed_step']} ({result.get('error')})" if "failed_step" in result else "")
                    if result.get("failed_detail"):    # STOP-BUG: which instance, and refused or given up
                        problem += f": {result['failed_detail']}"
                elif int(result.get("heap_violations", 0) or 0) != 0:
                    problem = f"{result['heap_violations']} heap violation(s) in strict contexts"
                else:
                    problem = f"exit code {code}"
            if not result.get("heap_guard"):
                result = {**result, "heap_violations": None}    # not measured
        elif is_fpga and pid in terminated and pid not in killed and code in (0, -signal.SIGTERM):
            ok, problem = True, None    # a simulation model without a result line, stopped by wf run
        else:
            ok = False
        if pid in killed:
            ok, problem = False, "did not stop after SIGTERM and was killed"
        elif pid in forced:
            ok, problem = False, (f"did not stop within {TERMINATE_GRACE_S:g} s after SIGTERM and was ended by a "
                                  "second one, without its own clean-up")
        lines = stdout.splitlines()
        log, log_cut = _capped_lines([ln for ln in lines if not ln.startswith(RESULT_PREFIX) and ln != STOP_MARKER],
                                     stdout_path)
        err, err_cut = _capped_lines(stderr.splitlines(), stderr_path)
        reports[pid] = {
            "ok": ok, "exit_code": code, "kind": procs[pid]["kind"], "execution": procs[pid]["execution"],
            "primary": pid in primary,
            "sca_control": pid in controlled,   # WP-F: driven over the control link by a wf_<process>_sca
            "stopped_by": "kill" if pid in killed else "sigterm" if pid in terminated or pid in forced else "self",
            "stop_requested": pid in requesters,
            "problem": problem, "result": result,
            "log": log, "stderr": err, "log_truncated": bool(log_cut or err_cut or skipped),
            "stdout_file": str(stdout_path), "stderr_file": str(stderr_path),
        }
        all_ok = all_ok and ok
    summary = _merge_summary(ir, reports)
    # A clean stop: a component asked for it, no timer, timeout or signal ended the run, and every
    # process ended ok. Only then must both ends of a link agree (see judge_link_balances).
    judge_link_balances(summary, clean_stop=bool(requesters) and not duration_ms and not timed_out
                        and interrupted is None and not killed and not forced
                        and all(r["ok"] for r in reports.values()))
    report = {
        "ok": False, "model": ir["model_id"], "deployment": ir["deployment"], "run_id": run_id,
        "elapsed_s": round(elapsed, 3), "timed_out": timed_out, "timeout_s": timeout_s,
        "interrupted": signal.Signals(interrupted).name if interrupted is not None else None,
        "duration_ms": duration_ms, "overrides": list(overrides or []),
        "stop_requested_by": list(requesters),
        "processes": reports, "summary": summary, "leftover_shm_removed": removed,
        "leftover_sockets_removed": removed_sockets,
        # R25 (FIX-TOOLS): what wf had to remove although every process ended through its own clean-up.
        "shm_leaked": leaked_shm(removed, killed or forced,
                                 [children[p].returncode if p in children else None for p in procs]),
        "nothing_moved": nothing_moved(summary),
    }
    if controlled:   # WP-F hook: the liveness times of the control link(s)
        report["control"] = {"processes": sorted(controlled), **times}
    report["acceptance"] = acceptance_of(report)
    report["ok"] = all_ok and all(report["acceptance"].values()) and not report["shm_leaked"]
    try:
        (run_dir / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    except OSError:
        pass
    if interrupted is not None:
        return 128 + int(interrupted), report
    return (EXIT_OK if report["ok"] else EXIT_FAILED), report


def heap_text(summary: dict) -> str:
    if summary.get("heap_guard"):
        return f"heap guard on, heap violations {summary['heap_violations']}"
    return "heap guard off: heap use not measured (build with --strict to measure it)"


def print_run(report: dict, stream=None) -> None:
    stream = stream or sys.stdout
    state = "ok" if report["ok"] else "FAILED"
    if report.get("interrupted"):
        state = f"INTERRUPTED by {report['interrupted']} (partial report)"
    print(f"run {report['run_id']}: {report['model']} / {report['deployment']}: "
          f"{state} in {report['elapsed_s']} s"
          + (" (timed out)" if report["timed_out"] else ""), file=stream)
    for pid, rep in report["processes"].items():
        line = f"  process {pid:12} {'ok' if rep['ok'] else 'FAILED':6} exit {rep['exit_code']}, stopped by {rep['stopped_by']}"
        if rep["problem"]:
            line += f": {rep['problem']}"
        print(line, file=stream)
        # DEMO-AUDIT: a run under SCA (wf run --sca) says so in the text report too, not only in --json.
        sca = (rep.get("result") or {}).get("sca") if isinstance(rep.get("result"), dict) else None
        if isinstance(sca, dict) and sca.get("adapter_calls"):
            calls = sca["adapter_calls"]
            names = [f"{iid} (remote)" if isinstance(c, dict) and c.get("remote") else iid for iid, c in calls.items()]
            once = all(isinstance(c, dict) and all(c.get(k) == 1 for k in ("initialize", "start", "stop", "release"))
                       for c in calls.values())
            print(f"      under SCA: {sca.get('entry', 'framework facade')}, application {sca.get('application', '?')}; "
                  f"{', '.join(names)}: " + ("initialize, start, stop and release once each" if once
                                             else "adapter calls in --json, key \"sca\""), file=stream)
        if not rep["ok"]:
            for text in (rep["log"] + rep["stderr"])[-12:]:
                print(f"      {text[:2000]}", file=stream)
    if report.get("shm_leaked"):       # R25: a leak of the processes is a failure, not a silent clean-up
        print(f"  SHARED MEMORY LEAK: every process ended through its own clean-up, yet wf had to remove "
              f"{', '.join(report['shm_leaked'])}", file=stream)
    elif report.get("leftover_shm_removed"):
        print(f"  removed shared memory left by processes that were stopped without their clean-up: "
              f"{', '.join(report['leftover_shm_removed'])}", file=stream)
    s = report["summary"]
    # DEMO-AUDIT: the name columns are as wide as the longest name, so long connection ids stay aligned.
    iw = max([11] + [len(i) for i in s["instances"]])
    cw = max([12] + [len(c) for c in s["connections"]])
    for iid, inst in s["instances"].items():
        props = ", ".join(f"{k}={json.dumps(v)}" for k, v in (inst.get("properties") or {}).items())
        print(f"  instance {iid:{iw}} {inst.get('state', '?'):11} {props}"
              + (f"; while stopped: {inst['refused_while_stopped']} message(s) refused"
                 if inst.get("refused_while_stopped") else ""), file=stream)
    for cid, conn in s["connections"].items():
        print(f"  connection {cid:{cw}} sent {conn['sent']}, delivered {conn['delivered']}, full {conn['full']}, "
              f"dropped {conn['dropped']}{' (' + conn['overflow'] + ': allowed)' if conn['dropped'] and conn.get('lossy') else ''}, "
              f"deadline misses {conn['deadline_miss']}"
              + (f", refused while disconnected {conn['refused']}" if conn.get("refused") else "")
              + (f", ABANDONED at stop {conn['abandoned']}" if conn.get("abandoned") else "")
              + _balance_text(conn), file=stream)
    test = s.get("connection_test")
    if test:
        if "passed" in test:
            print(f"  connection test {test.get('connection', '?')}: {'passed' if test['passed'] else 'FAILED'}: "
                  f"{test.get('sent_before', 0)} sent, disconnected, {test.get('refused', 0)} send(s) refused and "
                  f"{test.get('sent_while_disconnected', 0)} sent, reconnected, {test.get('sent_after', 0)} sent "
                  f"(process {test.get('process', '?')})", file=stream)
        else:
            print(f"  connection test {test.get('connection', '?')}: FAILED: no process of this run holds the "
                  "sending end of the connection", file=stream)
    test = s.get("component_test")
    if test:
        if test.get("here"):
            print(f"  component test {test.get('instance', '?')}: {'passed' if test.get('passed') else 'FAILED'}: "
                  f"{test.get('rounds', 0)} round(s), {test.get('stops', 0)} stop(s) and start(s), "
                  f"{test.get('stops_refused', 0)} stop(s) refused by on_stop (instance kept working), "
                  f"{test.get('refused_while_stopped', 0)} call(s) kept out while stopped, "
                  f"{test.get('calls_while_stopped', 0)} reached user code (process {test.get('process', '?')})",
                  file=stream)
        else:
            print(f"  component test {test.get('instance', '?')}: FAILED: no process of this run holds the instance",
                  file=stream)
    # A priority or CPU affinity of the model that the system did not apply is said, not ignored.
    late = [ctx.get("sched", name) for name, ctx in s["contexts"].items() if ctx.get("sched_as_requested") is False]
    if late:
        print(f"  scheduling: {len(late)} of {len(s['contexts'])} context(s) did not get the priority or affinity "
              f"the model requests, for example {late[0]} (every context: --json, key \"sched\")", file=stream)
    if s["dropped"]:
        print(f"  dropped: {s['dropped_reliable']} on return_full connections (these fail the run), "
              f"{s['dropped_lossy']} on connections whose overflow policy allows loss (reported only)", file=stream)
    if s.get("unaccounted_reliable"):
        bad = [f"{cid} ({c['reconciliation']['sender']} sent {c['reconciliation']['sent']}, "
               f"{c['reconciliation']['receiver']} delivered {c['reconciliation']['delivered']}, "
               f"dropped {c['reconciliation']['dropped']}, rejected {c['reconciliation']['rejected']})"
               for cid, c in s["connections"].items()
               if (c.get("reconciliation") or {}).get("status") == "unaccounted" and not c.get("lossy")]
        print(f"  unaccounted: {s['unaccounted_reliable']} message(s) on return_full connections between processes "
              f"were sent and neither delivered nor counted as dropped after a clean stop (this fails the run): "
              + "; ".join(bad), file=stream)
    lost = [f"{lnk.get('connection', key)} (process {lnk.get('process', '?')} lost {lnk.get('peer', '?')}: "
            f"no heartbeat for more than {lnk.get('timeout_ms', '?')} ms)"
            for key, lnk in (s.get("links") or {}).items() if int(lnk.get("peer_lost", 0) or 0) > 0]
    if lost:
        print(f"  peer lost: {len(lost)} link(s): " + "; ".join(lost)
              + " (liveness is detection of a dead or hung process, not security)", file=stream)
    if report.get("nothing_moved"):
        print("  no message crossed any connection: this run shows that the processes start and stop, nothing more",
              file=stream)
    print(f"  {heap_text(s)}", file=stream)


def _balance_text(conn: dict) -> str:
    bal = conn.get("reconciliation")
    if not bal or bal.get("status") in (None, "balanced"):
        return ""
    if bal["status"] == "in_flight_at_stop":
        return f", in flight at stop {bal['gap']} ({bal['sender']} sent, {bal['receiver']} had not delivered)"
    return (f", UNACCOUNTED {bal['gap']} ({bal['sender']} sent, {bal['receiver']} neither delivered nor dropped"
            + (": reported, the overflow policy allows loss)" if conn.get("lossy") else ")"))


# --------------------------------------------------------------------------- component tests (ctest)

_CTEST_LINE = re.compile(r"^\s*\d+/\d+\s+Test\s+#(\d+):\s+(\S+)\s+\.+\s*(.*?)\s+[\d.]+\s+sec")
_CTEST_OUT = re.compile(r"^(\d+): (.*)$")


def run_ctest(o: Output, timeout_s: float = 300.0) -> dict:
    """Run the generated component tests of every CMake build tree."""
    tests: dict[str, dict] = {}
    ran_any = False
    notes = []
    for unit in plan_units(o):
        if unit.kind != "cmake" or unit.system is not None:
            continue
        if not (unit.build_dir / "CMakeCache.txt").is_file():
            notes.append(f"{unit.name}: not built")
            continue
        if shutil.which("ctest") is None:
            notes.append("ctest is not installed")
            continue
        code, out = _run_tool(["ctest", "-V", "--timeout", "120"], cwd=unit.build_dir, timeout=timeout_s)
        (unit.build_dir / "wf-ctest.log").write_text(out)
        ran_any = True
        by_number: dict[str, str] = {}
        output: dict[str, list[str]] = {}
        for line in out.splitlines():
            m = _CTEST_LINE.match(line)
            if m:
                number, name, verdict = m.groups()
                by_number[number] = name
                tests[name] = {"status": "passed" if verdict.strip() == "Passed" else "failed",
                               "verdict": verdict.strip().lstrip("*"), "result": None}
                continue
            m = _CTEST_OUT.match(line)
            if m:
                output.setdefault(m.group(1), []).append(m.group(2))
        for number, name in by_number.items():
            lines = output.get(number, [])
            for text in lines:
                if text.startswith(TEST_RESULT_PREFIX):
                    try:
                        tests[name]["result"] = json.loads(text[len(TEST_RESULT_PREFIX):])
                    except ValueError:
                        pass
            result = tests[name]["result"] or {}
            if tests[name]["status"] != "passed" and tests[name]["verdict"] == "Failed" \
                    and result.get("status") == "ok":
                # Every check passed and no heap violation was counted, yet the executable
                # returned 1: a component declared its run failed (<Component>_report_result),
                # which the runtime turns into the exit status. A component test moves no
                # traffic that such a verdict could be about, so it does not fail the test.
                tests[name]["status"] = "passed"
                tests[name]["note"] = ("the component declared the run failed during its tests; ignored here "
                                       "(a component test has no run to judge)")
            if tests[name]["status"] != "passed":
                tests[name]["output"] = [t for t in lines if "FAIL" in t or "check failed" in t][-20:] or lines[-20:]
    failed = sorted(n for n, t in tests.items() if t["status"] != "passed")
    measured = [t["result"] for t in tests.values() if (t["result"] or {}).get("heap_guard")]
    for t in tests.values():
        if t["result"] is not None and not t["result"].get("heap_guard"):
            t["result"]["heap_violations"] = None       # the heap guard was not linked: not measured
    return {"ran": ran_any, "tests": tests, "passed": len(tests) - len(failed), "failed": len(failed),
            "failed_names": failed, "notes": notes,
            "heap_guard": bool(measured),
            "heap_violations": sum(int(r.get("heap_violations", 0) or 0) for r in measured) if measured else None}


# --------------------------------------------------------------------------- test = build + ctest + run

def test(o: Output, strict: bool = False, jobs: int | None = None, duration_ms: int = 0, timeout_s: float = 60.0,
         overrides: list[str] | None = None, say=None, hook_check: bool = True) -> tuple[int, dict]:
    say = say or (lambda text: print(text, file=sys.stderr))
    check_run_options(duration_ms, timeout_s)
    check_overrides(o.ir, overrides)        # a bad --set must not cost a whole build first
    build_code, results = build(o, strict=strict, jobs=jobs, say=say, hook_check=hook_check)
    report: dict = {
        "model": o.ir["model_id"], "deployment": o.ir["deployment"], "strict": strict,
        "build": {"exit_code": build_code, "units": [r.to_dict() for r in results]},
        "component_tests": None, "system": None, "notes": [], "interrupted": None,
    }
    if build_code == EXIT_BUILD:
        report["ok"] = False
        report["exit_code"] = EXIT_BUILD
        report["executed"] = {"component_tests": 0, "system_run": False}
        report["heap_violations"] = None
        report["verdict"] = "FAIL"
        report["build"]["log_tail"] = {r.unit: "\n".join((r.diagnosis or {}).get("errors") or []) or _tail(r.log, 30)
                                       for r in results if r.status == "failed"}
        report["build"]["hints"] = [h for r in results if r.status == "failed"
                                    for h in (r.diagnosis or {}).get("hints", [])]
        return EXIT_BUILD, report

    say("running component tests (ctest)")
    ctest = run_ctest(o)
    report["component_tests"] = ctest

    reason = host_runnable(o)
    system_code = EXIT_OK
    if reason:
        report["notes"].append(reason + ": the system run is skipped")
    else:
        _, missing = _find_executables(o)
        if missing:
            report["notes"].append(f"system run skipped: no executable for process(es) {', '.join(missing)}")
            system_code = EXIT_MISSING
        else:
            say("running the deployment")
            system_code, run_report = run(o, duration_ms=duration_ms, timeout_s=timeout_s, overrides=overrides)
            # One rule for `wf run` and `wf test`: the run report carries the acceptance.
            report["system"] = {"ok": run_report["ok"], "acceptance": run_report["acceptance"], "run": run_report}
            report["interrupted"] = run_report.get("interrupted")
            if not report["interrupted"]:
                system_code = EXIT_OK if run_report["ok"] else EXIT_FAILED
                if run_report["ok"] and run_report.get("nothing_moved"):
                    report["notes"].append("no message crossed any connection in the system run: the processes "
                                           "started and stopped, nothing was judged")

    failed = ctest["failed"] > 0 or system_code == EXIT_FAILED
    measured = [v for v in (ctest["heap_violations"],
                            report["system"]["run"]["summary"]["heap_violations"] if report["system"] else None)
                if v is not None]
    report["heap_violations"] = sum(measured) if measured else None     # None: the heap guard was not linked
    nothing = bool(report["system"]) and report["system"]["run"].get("nothing_moved") and not failed
    report["ok"] = (not failed and build_code == EXIT_OK and system_code == EXIT_OK
                    and not report["heap_violations"] and not nothing and not report["interrupted"])
    if report["interrupted"]:
        code = system_code                      # 128 + signal
    elif failed or report["heap_violations"]:
        code = EXIT_FAILED
    elif build_code == EXIT_MISSING or system_code == EXIT_MISSING or nothing:
        code = EXIT_MISSING
    else:
        code = EXIT_OK
    report["exit_code"] = code
    # What was really executed: a target deployment is only built, and that is not a pass.
    report["executed"] = {"component_tests": len(ctest["tests"]), "system_run": report["system"] is not None}
    report["nothing_moved"] = bool(nothing)
    report["verdict"] = _verdict(report)
    return code, report


def _verdict(report: dict) -> str:
    code = report.get("exit_code")
    if report.get("interrupted"):
        return f"INTERRUPTED ({report['interrupted']}; the processes were stopped, nothing is judged)"
    if code == EXIT_MISSING and report.get("nothing_moved"):
        return ("INCOMPLETE (the deployment ran, but no message crossed any connection: "
                "there is nothing to judge yet)")
    if code == EXIT_MISSING:
        return "INCOMPLETE (a capability is missing; nothing that ran failed)"
    if code != EXIT_OK:
        return "FAIL"
    executed = report.get("executed") or {}
    if not executed.get("component_tests") and not executed.get("system_run"):
        return "BUILD ONLY (the build succeeded; nothing was executed on this host)"
    if not executed.get("system_run"):
        return "PASS (component tests only; the deployment itself was not run)"
    return "PASS"


def print_test(report: dict, stream=None) -> None:
    stream = stream or sys.stdout
    rows: list[tuple[str, str, str]] = []
    for unit in report["build"]["units"]:
        rows.append((f"build {unit['unit']}", unit["status"], unit["message"]))
    ctest = report.get("component_tests")
    if ctest is not None:
        if not ctest["tests"]:
            rows.append(("component tests", "none", "; ".join(ctest["notes"]) or "no component tests in this build"))
        else:
            rows.append(("component tests", "passed" if not ctest["failed"] else "FAILED",
                         f"{ctest['passed']} passed, {ctest['failed']} failed"))
        for name, t in sorted(ctest["tests"].items()):
            res = t.get("result") or {}
            heap = (f"heap violations {res.get('heap_violations', '?')}" if res.get("heap_guard")
                    else "heap guard off: not measured")
            detail = (f"{res.get('tests', '?')} tests ({res.get('user_tests', 0)} yours), {res.get('checks', '?')} checks, "
                      f"{res.get('failed', '?')} failed, {heap}"
                      if res else t.get("verdict", ""))
            rows.append((f"  {name}", t["status"], detail + (f"; note: {t['note']}" if t.get("note") else "")))
    system = report.get("system")
    if system is not None:
        run_report = system["run"]
        acc = system["acceptance"]
        summary = run_report["summary"]
        status = ", ".join(f"{iid}.{k}={json.dumps(v)}"
                           for iid, inst in summary["instances"].items()
                           for k, v in (inst.get("properties") or {}).items())
        dropped = f"dropped {summary['dropped_reliable']}"
        if summary.get("unaccounted_reliable"):
            dropped += f", UNACCOUNTED between processes {summary['unaccounted_reliable']}"
        if summary["dropped_lossy"]:
            dropped += f" (and {summary['dropped_lossy']} on lossy connections: allowed by their overflow policy)"
        state = "passed" if system["ok"] else "FAILED"
        if run_report.get("interrupted"):
            state = "stopped"
        elif system["ok"] and run_report.get("nothing_moved"):
            state = "no data"
        rows.append(("system acceptance", state,
                     f"processes {'ok' if acc['processes_ok'] else 'FAILED'}, {dropped}, "
                     f"deadline misses {summary['deadline_miss']} (host timing, informational), "
                     f"{run_report['elapsed_s']} s"
                     + (", timed out" if run_report.get("timed_out") else "")))
        rows.append(("  properties", "", status))
        for pid, rep in run_report["processes"].items():
            if not rep["ok"]:
                rows.append((f"  process {pid}", "failed", rep["problem"] or ""))
        if run_report.get("shm_leaked"):      # R25
            rows.append(("  shared memory", "LEAK", "left behind although every process ran its clean-up: "
                         + ", ".join(run_report["shm_leaked"])))
    executed = report.get("executed") or {}
    if not executed.get("component_tests") and not executed.get("system_run"):
        rows.append(("heap violations", "n/a", "nothing was executed"))
    elif report.get("heap_violations") is not None:
        rows.append(("heap violations", str(report["heap_violations"]),
                     "heap guard armed: allocator calls from strict contexts after start-up are counted"))
    else:
        rows.append(("heap check", "not done", "heap guard off: heap use was not measured (use --strict)"))
    width = max(len(r[0]) for r in rows)
    print(f"WaveForge test summary: {report['model']} / {report['deployment']}"
          f"{' (strict)' if report['strict'] else ''}", file=stream)
    for name, status, detail in rows:
        print(f"  {name:{width}}  {status:8}  {detail}", file=stream)
    for note in report.get("notes", []):
        print(f"  note: {note}", file=stream)
    if ctest is not None and ctest["failed"]:
        for name in ctest["failed_names"]:
            for line in ctest["tests"][name].get("output", []):
                print(f"      {name}: {line}", file=stream)
    for unit, tail in (report["build"].get("log_tail") or {}).items():
        print(f"---- first errors of {unit} ----\n{tail}", file=stream)
    for hint in report["build"].get("hints") or []:
        print(f"hint: {hint}", file=stream)
    print(f"RESULT: {report.get('verdict', 'FAIL')}", file=stream)
