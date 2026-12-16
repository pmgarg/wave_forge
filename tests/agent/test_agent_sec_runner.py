"""WF-SEC-02 isolated tool runner: allow-list, confinement, minimal environment, limits, no network.

Most tests swap the allow-listed program for a short Python probe (``_probe``) so that what the runner gives a
program (environment, limits, network, working directory) can be observed from inside it; the isolation itself
is done by the launcher and does not depend on which program it starts.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from wf.agent import checks, runner


@pytest.fixture()
def sandbox(tmp_path: Path) -> Path:
    out = tmp_path / "proj" / "out" / "dep"
    out.mkdir(parents=True)
    return out


def _probe(monkeypatch, code: str) -> None:
    """Let the runner start ``python -c CODE`` under the name 'wf'."""
    monkeypatch.setattr(runner, "resolve_program", lambda program, args: [sys.executable, "-I", "-c", code])


def _run(monkeypatch, sandbox: Path, code: str, **kwargs) -> runner.RunResult:
    _probe(monkeypatch, code)
    kwargs.setdefault("timeout_s", 30)
    return runner.run("wf", ["run"], cwd=sandbox, confine=sandbox.parent, **kwargs)


def _isolation_or_skip(result: runner.RunResult) -> None:
    if result.isolation_failed:
        pytest.skip("this kernel refuses network namespaces; the fail-closed path is tested separately")


# -- allow-list and argument handling ------------------------------------------------------------------
@pytest.mark.parametrize("program,args", [("sh", ["-c", "id"]), ("bash", []), ("/bin/sh", []), ("python3", ["-c", "1"]),
                                          ("wf", ["generate", "x"]), ("wf", []), ("wf", ["build;rm"]), ("curl", []),
                                          ("", [])])
def test_programs_off_the_allow_list_are_refused(sandbox: Path, program: str, args: list) -> None:
    with pytest.raises(runner.RunnerError) as err:
        runner.run(program, args, cwd=sandbox, confine=sandbox.parent)
    assert err.value.code == "not_allowed"


def test_arguments_are_never_given_to_a_shell(monkeypatch, sandbox: Path) -> None:
    code = "import sys, json; print(json.dumps(sys.argv[1:]))"
    monkeypatch.setattr(runner, "resolve_program",
                        lambda program, args: [sys.executable, "-I", "-c", code, *args])
    hostile = ["run", "$(touch pwned)", "; touch pwned2", "`id`", "a b|c", "*"]
    result = runner.run("wf", hostile, cwd=sandbox, confine=sandbox.parent, timeout_s=30)
    _isolation_or_skip(result)
    assert json.loads(result.stdout) == hostile
    assert not list(sandbox.glob("pwned*"))
    with pytest.raises(runner.RunnerError) as err:
        runner.run("wf", ["run", "a\x00b"], cwd=sandbox, confine=sandbox.parent)
    assert err.value.code == "invalid_input"


# -- confinement ---------------------------------------------------------------------------------------
def test_paths_outside_the_project_are_refused(sandbox: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    for args in (["build", "/etc"], ["build", str(outside)], ["build", "../../.."], ["run", "x/../../../../etc"],
                 ["build", "--out=/etc/passwd"], ["build", "-I/usr/include"], ["build", "~/secrets"]):
        with pytest.raises(runner.RunnerError) as err:
            runner.run("wf", args, cwd=sandbox, confine=sandbox.parent)
        assert err.value.code == "path_rejected", args
    with pytest.raises(runner.RunnerError) as err:                  # working directory outside the root
        runner.run("wf", ["build", str(sandbox)], cwd=outside, confine=sandbox.parent)
    assert err.value.code == "path_rejected"
    link = sandbox.parent / "link"
    link.symlink_to(outside, target_is_directory=True)
    for cwd in (link, sandbox.parent / "missing"):
        with pytest.raises(runner.RunnerError) as err:
            runner.run("wf", ["build", str(sandbox)], cwd=cwd, confine=sandbox.parent)
        assert err.value.code == "path_rejected"
    with pytest.raises(runner.RunnerError) as err:                  # a symlink inside the root that leads out
        runner.run("wf", ["build", str(link / "x")], cwd=sandbox, confine=sandbox.parent)
    assert err.value.code == "path_rejected"
    (sandbox / "escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(runner.RunnerError) as err:                  # the same, named relative to the cwd
        runner.run("wf", ["build", "escape"], cwd=sandbox, confine=sandbox.parent)
    assert err.value.code == "path_rejected"


def test_paths_inside_the_project_and_read_roots_are_accepted(monkeypatch, sandbox: Path, tmp_path: Path) -> None:
    include = tmp_path / "include"
    include.mkdir()
    result = _run(monkeypatch, sandbox, "import os; print(os.getcwd())")
    _isolation_or_skip(result)
    assert result.stdout.decode().strip() == str(sandbox.resolve())
    runner.check_paths(sandbox, [str(sandbox), f"-I{include}", "rel/file.c", "--duration-ms", "2000"],
                       [sandbox.parent, include])


# -- environment ---------------------------------------------------------------------------------------
def test_secrets_in_the_environment_are_not_visible(monkeypatch, sandbox: Path) -> None:
    secrets = {"ANTHROPIC_API_KEY": "sk-ant-canary-0123456789", "OPENAI_API_KEY": "sk-canary-0123456789abcdef",
               "WF_AGENT_API_KEY": "canary-1", "GITHUB_TOKEN": "ghp_canary", "AWS_SECRET_ACCESS_KEY": "canary-2",
               "DB_PASSWORD": "canary-3", "HTTPS_PROXY": "http://user:canary-4@proxy:8080", "CC": "gcc"}
    for name, value in secrets.items():
        monkeypatch.setenv(name, value)
    result = _run(monkeypatch, sandbox, "import os, json; print(json.dumps(dict(os.environ)))")
    _isolation_or_skip(result)
    seen = json.loads(result.stdout)
    for name, value in secrets.items():
        if name == "CC":
            assert seen.get("CC") == "gcc", "a tool-chain variable is passed on"
            continue
        assert name not in seen and value not in json.dumps(seen), name
    assert seen["HOME"] == str(sandbox.resolve()) and seen["TMPDIR"] == str(sandbox.resolve())
    assert set(seen) <= set(runner.PASS_ENV) | {"PATH", "LANG", "LC_ALL", "HOME", "TMPDIR", "PYTHONDONTWRITEBYTECODE",
                                                "PYTHONPATH", "LC_CTYPE"}
    assert result.isolation["env_names"] == sorted(runner.minimal_env(sandbox.resolve(), "wf"))


def test_secret_named_tool_chain_variables_are_dropped(monkeypatch, sandbox: Path) -> None:
    monkeypatch.setattr(runner, "PASS_ENV", runner.PASS_ENV + ("SIGNING_KEY",))
    monkeypatch.setenv("SIGNING_KEY", "canary")
    assert "SIGNING_KEY" not in runner.minimal_env(sandbox, "wf")


# -- time and resource limits --------------------------------------------------------------------------
def test_a_timeout_kills_the_whole_process_group(monkeypatch, sandbox: Path) -> None:
    pid_file = sandbox / "child.pid"
    code = ("import subprocess, sys, time\n"
            f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n"
            "time.sleep(60)\n")
    started = time.monotonic()
    result = _run(monkeypatch, sandbox, code, timeout_s=2)
    _isolation_or_skip(result)
    assert result.timed_out is True and result.returncode is None
    assert time.monotonic() - started < 20
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        try:                                    # reaped by init; a zombie still answers kill(0)
            if Path(f"/proc/{child}/stat").read_text().split()[2] == "Z":
                break
        except OSError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the grandchild survived the time-out")


def test_no_process_outlives_a_run_that_ended_normally(monkeypatch, sandbox: Path) -> None:
    pid_file = sandbox / "daemon.pid"
    code = ("import subprocess, sys\n"
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            f"open({str(pid_file)!r}, 'w').write(str(p.pid))\n")
    result = _run(monkeypatch, sandbox, code)
    _isolation_or_skip(result)
    assert result.returncode == 0 and result.timed_out is False
    child = int(pid_file.read_text())
    for _ in range(50):
        try:
            state = Path(f"/proc/{child}/stat").read_text().split()[2]
        except OSError:
            break
        if state == "Z":
            break
        time.sleep(0.1)
    else:
        pytest.fail("a background process of the program survived the run")


def test_large_output_is_cut_to_its_tail(monkeypatch, sandbox: Path) -> None:
    code = "import sys; sys.stdout.write('a' * (3 << 20) + 'END')"
    result = _run(monkeypatch, sandbox, code)
    _isolation_or_skip(result)
    assert len(result.stdout) == runner.MAX_OUTPUT_BYTES and result.stdout.endswith(b"END")


def test_resource_limits_are_set(monkeypatch, sandbox: Path) -> None:
    code = ("import resource, json; print(json.dumps({n: resource.getrlimit(getattr(resource, n))[0] for n in "
            "('RLIMIT_CPU', 'RLIMIT_AS', 'RLIMIT_FSIZE', 'RLIMIT_NPROC', 'RLIMIT_NOFILE', 'RLIMIT_CORE')}))")
    limits = runner.Limits(cpu_s=7, as_bytes=2 << 30, fsize_bytes=1 << 20, nproc=64, nofile=128)
    result = _run(monkeypatch, sandbox, code, limits=limits)
    _isolation_or_skip(result)
    seen = json.loads(result.stdout)
    assert seen == {"RLIMIT_CPU": 7, "RLIMIT_AS": 2 << 30, "RLIMIT_FSIZE": 1 << 20, "RLIMIT_NPROC": 64,
                    "RLIMIT_NOFILE": 128, "RLIMIT_CORE": 0}
    assert runner.Limits().core_bytes == 0, "no core files by default"


def test_the_file_size_limit_stops_a_large_write(monkeypatch, sandbox: Path) -> None:
    code = ("import os, signal\nsignal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
            "f = open('big', 'wb')\n"
            "try:\n    f.write(b'x' * (4 << 20)); f.flush(); print('wrote')\n"
            "except OSError as e:\n    print('refused', e.errno)\n")
    result = _run(monkeypatch, sandbox, code, limits=runner.Limits(fsize_bytes=1 << 20))
    _isolation_or_skip(result)
    assert result.stdout.decode().startswith("refused")
    assert (sandbox / "big").stat().st_size <= 1 << 20


def test_the_cpu_limit_stops_a_busy_loop(monkeypatch, sandbox: Path) -> None:
    started = time.monotonic()
    result = _run(monkeypatch, sandbox, "while True: pass", limits=runner.Limits(cpu_s=1), timeout_s=30)
    _isolation_or_skip(result)
    assert result.timed_out is False and result.returncode is not None and result.returncode < 0
    assert time.monotonic() - started < 20


def test_the_address_space_limit_stops_a_large_allocation(monkeypatch, sandbox: Path) -> None:
    code = "try:\n    b = bytearray(1 << 31); print('allocated')\nexcept MemoryError:\n    print('refused')\n"
    result = _run(monkeypatch, sandbox, code, limits=runner.Limits(as_bytes=512 << 20))
    _isolation_or_skip(result)
    assert result.stdout.decode().strip() == "refused"


# -- network -------------------------------------------------------------------------------------------
NET_PROBE = ("import socket, json\n"
             "names = [n for _, n in socket.if_nameindex()]\n"
             "try:\n    s = socket.create_connection(('1.1.1.1', 53), timeout=3); s.close(); out = 'connected'\n"
             "except OSError as e:\n    out = 'refused %s' % e.errno\n"
             "lo = socket.socket(); lo.bind(('127.0.0.1', 0)); lo.listen(1)\n"
             "c = socket.create_connection(lo.getsockname(), timeout=3); c.close()\n"
             "print(json.dumps({'interfaces': names, 'egress': out, 'loopback': True}))\n")


def test_the_network_is_denied_but_loopback_works(monkeypatch, sandbox: Path) -> None:
    monkeypatch.delenv("WF_AGENT_RUNNER_NETWORK", raising=False)
    result = _run(monkeypatch, sandbox, NET_PROBE)
    _isolation_or_skip(result)
    seen = json.loads(result.stdout)
    assert seen["interfaces"] == ["lo"] and seen["egress"].startswith("refused") and seen["loopback"] is True
    assert result.isolation["network"] == "deny"


def test_network_policy_is_read_from_the_environment(monkeypatch) -> None:
    for value, expected in (("deny", "deny"), (" Allow ", "allow")):
        monkeypatch.setenv("WF_AGENT_RUNNER_NETWORK", value)
        assert runner.network_policy() == expected
    monkeypatch.setenv("WF_AGENT_RUNNER_NETWORK", "maybe")
    with pytest.raises(runner.RunnerError):
        runner.network_policy()


def test_isolation_failure_fails_closed(sandbox: Path, tmp_path: Path) -> None:
    """When the kernel refuses a network namespace, the launcher exits 126 and nothing runs."""
    import subprocess
    marker = sandbox / "ran"
    spec = {"argv": [sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"], "cwd": str(sandbox),
            "env": {"PATH": "/usr/bin:/bin"}, "limits": {}, "network": "deny"}
    shim = ("import os, runpy, sys\n"
            "def refuse(flags):\n    raise PermissionError(1, 'Operation not permitted')\n"
            "os.unshare = refuse\n"
            f"sys.argv = [{str(runner.LAUNCHER)!r}, sys.argv[1]]\n"
            f"runpy.run_path({str(runner.LAUNCHER)!r}, run_name='__main__')\n")
    proc = subprocess.run([sys.executable, "-I", "-c", shim, json.dumps(spec)], capture_output=True, timeout=30)
    result = runner.RunResult(proc.returncode, proc.stdout, proc.stderr, False)
    assert proc.returncode == runner.EXIT_ISOLATION and result.isolation_failed
    assert not marker.exists()


# -- the agent's tools go through the runner -----------------------------------------------------------
def _generated(project: Path) -> None:
    """What the job tools look for before they start `wf build` or `wf run` (no generator needed here)."""
    out = project.parent / "out" / "host_linux"
    out.mkdir(parents=True)
    (out / "wf-manifest.json").write_text("{}", encoding="utf-8")


def test_build_and_run_tools_use_the_runner(make_kernel, project: Path, monkeypatch) -> None:
    calls = []

    def fake(program, args, **kwargs):
        calls.append((program, args, kwargs))
        return runner.RunResult(0, b"{}", b"", False)

    k = make_kernel(allow_apply=True)
    _generated(project)
    monkeypatch.setattr(runner, "run", fake)
    for name, extra in (("build", {"strict": True}), ("run", {"duration_ms": 100})):
        out = k.call(name, {"deployment": "host_linux", **extra})
        if out.get("available") is False:
            pytest.skip(f"`wf {name}` is not installed in this checkout")
        assert out["ok"] is True
    out_dir = (project.parent / "out" / "host_linux")
    assert [(c[0], c[1][0]) for c in calls] == [("wf", "build"), ("wf", "run")]
    for _program, args, kwargs in calls:
        assert Path(kwargs["cwd"]) == out_dir and Path(kwargs["confine"]) == project.parent / "out"
        assert args[1] == str(out_dir)


def test_job_tool_reports_a_refusal_and_a_failed_isolation(make_kernel, project: Path, monkeypatch) -> None:
    k = make_kernel(allow_apply=True)
    _generated(project)

    def refuse(program, args, **kwargs):
        raise runner.RunnerError("path_rejected", "nope")

    monkeypatch.setattr(runner, "run", refuse)
    out = k.call("build", {"deployment": "host_linux"})
    if out.get("available") is False:
        pytest.skip("`wf build` is not installed in this checkout")
    assert out["ok"] is False and "refused by the tool runner: path_rejected" in out["reason"]
    monkeypatch.setattr(runner, "run", lambda *a, **k: runner.RunResult(
        runner.EXIT_ISOLATION, b"", b"wf-runner: isolation unavailable: no netns\n", False))
    out = k.call("build", {"deployment": "host_linux"})
    assert out["ok"] is False and "WF_AGENT_RUNNER_NETWORK=allow" in out["reason"]
    monkeypatch.setattr(runner, "run", lambda *a, **k: runner.RunResult(None, b"", b"", True))
    out = k.call("build", {"deployment": "host_linux"})
    assert out["ok"] is False and "did not finish" in out["reason"]


def test_cppcheck_runs_in_the_runner(tmp_path: Path, monkeypatch) -> None:
    if not runner.shutil.which("cppcheck"):
        pytest.skip("cppcheck is not installed")
    user = tmp_path / "user" / "Comp"
    user.mkdir(parents=True)
    source = user / "Comp.c"
    source.write_text("int f(void) { int a[2]; return a[3]; }\n", encoding="utf-8")
    seen = []
    real = runner.run

    def spy(program, args, **kwargs):
        seen.append((program, kwargs["cwd"], kwargs["confine"]))
        return real(program, args, **kwargs)

    monkeypatch.setattr(runner, "run", spy)
    findings, status = checks.run_cppcheck([source], user.parent, [user], 60, 20)
    if status == "isolation-unavailable":
        pytest.skip("this kernel refuses network namespaces")
    assert status == "ran" and seen == [("cppcheck", user.parent, user.parent)]
    assert any("arrayIndexOutOfBounds" in json.dumps(f.to_dict()) for f in findings)
    # A file outside the user directory and the include directories is refused, not checked.
    stray = tmp_path / "stray.c"
    stray.write_text("int g;\n", encoding="utf-8")
    assert checks.run_cppcheck([Path("../../stray.c")], user.parent, [], 60, 20)[1] == "failed"
