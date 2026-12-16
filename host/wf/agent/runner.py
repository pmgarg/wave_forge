"""Isolated tool runner (WF-SEC-02): the only way the agent layer starts another program.

What a run gets, without root and without a container engine:

* **an allow-list of programs.** ``wf build``, ``wf run`` (this Python, ``-m wf``) and ``cppcheck``. Anything
  else is refused before a process exists. Arguments are a list passed to ``execve``: no shell ever sees them,
  and NUL bytes are refused.
* **a confined working directory and confined path arguments.** The working directory, and every argument
  that is an absolute path or contains ``..`` (also after an ``-I`` / ``--opt=`` prefix), must resolve inside
  the confinement root (the project's ``out/`` tree for build and run) or a declared read root.
* **a minimal environment.** ``PATH``, ``LANG``, ``HOME`` and ``TMPDIR`` (both the working directory),
  ``PYTHONPATH`` for ``wf`` and a short list of tool-chain variables. Nothing whose name looks like a secret
  (``*KEY*``, ``*TOKEN*``, ``*SECRET*``, ``*PASSWORD*``, ``*AUTH*``, ``*CREDENTIAL*``), and no ``WF_AGENT_*``.
* **a time limit** (the whole process group is killed) and **resource limits**: CPU seconds, address space,
  file size, process count (not enforced for root, a kernel rule), open files, no core files.
* **no network.** A new network namespace with only loopback (``unshare(CLONE_NEWNET)``, or with a user
  namespace when not root). When the kernel refuses, the run fails closed (exit 126, ``isolation_unavailable``)
  unless ``WF_AGENT_RUNNER_NETWORK=allow`` is set by the person running WaveForge.

Not done (needs root or a container engine): a private mount namespace with read-only mounts, seccomp filters,
cgroup memory accounting. See docs/review/wp/AGENT-SEC.md.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

LAUNCHER = Path(__file__).with_name("_sandbox_exec.py")
HOST_DIR = Path(__file__).resolve().parents[2]          # the directory that holds the wf package
EXIT_ISOLATION = 126
MAX_OUTPUT_BYTES = 1 << 20
SAFE_PATH = "/usr/local/bin:/usr/bin:/bin"
PASS_ENV = ("CC", "CXX", "AR", "CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "CMAKE_GENERATOR",
            "CMAKE_BUILD_PARALLEL_LEVEL", "PKG_CONFIG_PATH", "SOURCE_DATE_EPOCH", "TZ")
SECRET_NAME = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|SESSION)")
WF_JOB_COMMANDS = ("build", "run")


class RunnerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Limits:
    cpu_s: int = 600
    as_bytes: int = 4 << 30
    fsize_bytes: int = 1 << 30
    nproc: int = 4096
    nofile: int = 1024
    core_bytes: int = 0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class RunResult:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool
    isolation: dict = field(default_factory=dict)

    @property
    def isolation_failed(self) -> bool:
        return self.returncode == EXIT_ISOLATION and b"wf-runner: isolation unavailable" in self.stderr


def _tail(handle) -> bytes:
    size = handle.seek(0, os.SEEK_END)
    handle.seek(max(0, size - MAX_OUTPUT_BYTES))
    return handle.read()


def network_policy() -> str:
    value = os.environ.get("WF_AGENT_RUNNER_NETWORK", "deny").strip().lower()
    if value not in ("deny", "allow"):
        raise RunnerError("invalid_config", "WF_AGENT_RUNNER_NETWORK must be 'deny' or 'allow'")
    return value


def resolve_program(program: str, args: list[str]) -> list[str]:
    """The full argv for an allowed program, or ``RunnerError('not_allowed')``."""
    if program == "wf":
        if not args or args[0] not in WF_JOB_COMMANDS:
            raise RunnerError("not_allowed", f"only `wf {'` and `wf '.join(WF_JOB_COMMANDS)}` may be run")
        return [sys.executable, "-m", "wf", *args]
    if program == "cppcheck":
        exe = shutil.which("cppcheck")
        if not exe:
            raise RunnerError("not_available", "cppcheck is not installed")
        return [exe, *args]
    raise RunnerError("not_allowed", f"program {str(program)[:60]!r} is not on the runner's allow-list")


def minimal_env(cwd: Path, program: str) -> dict[str, str]:
    env = {"PATH": SAFE_PATH + os.pathsep + str(Path(sys.executable).parent), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
           "HOME": str(cwd), "TMPDIR": str(cwd), "PYTHONDONTWRITEBYTECODE": "1"}
    for name in PASS_ENV:
        value = os.environ.get(name)
        if value is not None and not SECRET_NAME.search(name):
            env[name] = value
    if program == "wf":
        env["PYTHONPATH"] = str(HOST_DIR)
    return env


def _inside(path: Path, roots: list[Path]) -> bool:
    return any(path == r or r in path.parents for r in roots)


_PREFIX = re.compile(r"^(-[A-Za-z]|--[A-Za-z0-9_-]+=)")


def check_paths(cwd: Path, args: list[str], roots: list[Path]) -> None:
    if not _inside(cwd, roots):
        raise RunnerError("path_rejected", "the working directory is outside the project")
    for arg in args:
        if not isinstance(arg, str) or "\x00" in arg:
            raise RunnerError("invalid_input", "arguments must be text without NUL bytes")
        candidate = _PREFIX.sub("", arg, count=1) if arg.startswith("-") else arg
        if not candidate:
            continue
        # A path argument: absolute, with "..", starting with "~", or naming something that exists (which may
        # be a symbolic link that leads out of the project).
        if candidate.startswith(("/", "~")) or ".." in Path(candidate).parts or os.path.lexists(cwd / candidate):
            target = (cwd / candidate).resolve() if not candidate.startswith("~") else None
            if target is None or not _inside(target, roots):
                raise RunnerError("path_rejected", f"argument {arg[:120]!r} points outside the project")


def run(program: str, args: list[str], *, cwd: str | Path, confine: str | Path,
        read_roots: list[str | Path] | None = None, timeout_s: float = 60, limits: Limits | None = None,
        network: str | None = None) -> RunResult:
    """Run one allowed program in the isolated runner. Raises ``RunnerError`` when the run is refused."""
    confine_root = Path(confine).resolve()
    roots = [confine_root] + [Path(r).resolve() for r in (read_roots or [])]
    work = Path(cwd)
    if work.is_symlink():
        raise RunnerError("path_rejected", "the working directory is a symbolic link")
    work = work.resolve()
    if not work.is_dir():
        raise RunnerError("path_rejected", "the working directory does not exist")
    if not _inside(work, [confine_root]):
        raise RunnerError("path_rejected", "the working directory is outside the confinement root")
    args = list(args)
    check_paths(work, args, roots)
    argv = resolve_program(program, args)
    limits = limits or Limits(cpu_s=max(1, int(timeout_s) + 5))
    net = network or network_policy()
    spec = {"argv": argv, "cwd": str(work), "env": minimal_env(work, program), "limits": limits.to_dict(),
            "network": net}
    launcher = [sys.executable, "-I", "-S", str(LAUNCHER), json.dumps(spec)]
    started = time.monotonic()
    timed_out = False
    # Output goes to unnamed temporary files, not pipes: a chatty program cannot fill the parent's memory,
    # and RLIMIT_FSIZE bounds what it can write there too. Only the tails are kept.
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        proc = subprocess.Popen(launcher, stdin=subprocess.DEVNULL, stdout=out_file, stderr=err_file,
                                cwd=str(work), env=spec["env"], start_new_session=True, close_fds=True, shell=False)
        try:
            proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            try:                            # the whole group: children the program started go too
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()
        out, err = _tail(out_file), _tail(err_file)
    return RunResult(returncode=None if timed_out else proc.returncode, stdout=out, stderr=err, timed_out=timed_out,
                     isolation={"network": net, "limits": limits.to_dict(), "cwd": str(work),
                                "env_names": sorted(spec["env"]), "duration_s": round(time.monotonic() - started, 3)})


__all__ = ["run", "Limits", "RunResult", "RunnerError", "resolve_program", "minimal_env", "check_paths",
           "network_policy", "EXIT_ISOLATION", "LAUNCHER"]
