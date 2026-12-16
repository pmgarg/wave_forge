"""R25 (review 02): `wf run` removes shared memory left behind, but a leak of the processes is not hidden.

The runtime removes the objects it owns itself (release(), also on SIGINT/SIGTERM). These tests
interrupt a run and check, from wf's own report, that wf had nothing to remove; and they check that
an object left behind by a run whose processes all ended through their clean-up fails the run.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tooling_support import RELAY_MODEL, RELAY_USER, generate, need_runtime, wf, wf_popen
from wf.buildsys import leaked_shm

LONG = ("--set", "src.count=400000000", "--timeout-s", "300")


@pytest.fixture(scope="module")
def relay_split(tmp_path_factory):
    """Two Linux processes joined by a shared-memory ring (and a Unix socket back)."""
    need_runtime()
    tmp = tmp_path_factory.mktemp("relay_shm")
    shutil.copytree(RELAY_USER, tmp / "user")
    out = tmp / "out"
    proc = generate(RELAY_MODEL, "split", out, tmp / "user")
    assert proc.returncode == 0, proc.stderr
    proc = wf("build", out, "--strict")
    assert proc.returncode == 0, proc.stderr[-6000:]
    return out


def test_leak_rule() -> None:
    assert leaked_shm(["a"], set(), [0, 0]) == ["a"]
    assert leaked_shm([], set(), [0, 0]) == []
    assert leaked_shm(["a"], {"p"}, [0, 0]) == []          # killed or force-ended: no clean-up ran
    assert leaked_shm(["a"], set(), [0, -9]) == []          # died from a signal
    assert leaked_shm(["a"], set(), [0, 1]) == ["a"]        # exited through its own code: it had to clean up
    assert leaked_shm(["a"], set(), [0, None]) == []        # never started


def _start(out: Path, *extra: str, command: str = "run"):
    """Start `wf run` (or `wf test`); return (process, run id) once the run's shared-memory ring exists."""
    known = {p.name for p in (out / "run").iterdir()} if (out / "run").is_dir() else set()
    tool = wf_popen(command, out, *extra)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        assert tool.poll() is None, f"wf run ended early:\n{tool.stdout.read()}\n{tool.stderr.read()}"
        new = sorted({p.name for p in (out / "run").iterdir()} - known) if (out / "run").is_dir() else []
        if new and any(new[0] in name for name in os.listdir("/dev/shm")):
            return tool, new[0]
        time.sleep(0.02)
    tool.kill()
    pytest.fail("the shared-memory ring of the run did not appear")


@pytest.mark.parametrize("sig, code", [(signal.SIGINT, 130), (signal.SIGTERM, 143)])
def test_interrupted_run_leaves_nothing_for_wf_to_remove(relay_split, sig, code) -> None:
    tool, run_id = _start(relay_split, *LONG)
    time.sleep(0.5)
    tool.send_signal(sig)
    _, stderr = tool.communicate(timeout=120)
    assert tool.returncode == code, stderr
    report = json.loads((relay_split / "run" / run_id / "report.json").read_text())
    assert report["interrupted"] == sig.name
    # Every process ended through its own code after wf's SIGTERM (the application reports the
    # unfinished run with exit code 1), so the runtime's clean-up ran in each of them.
    assert all(p["exit_code"] >= 0 and p["stopped_by"] == "sigterm" for p in report["processes"].values()), \
        {k: (p["exit_code"], p["stopped_by"]) for k, p in report["processes"].items()}
    # The processes removed their own objects: wf found nothing left and nothing is counted as a leak.
    assert report["leftover_shm_removed"] == [] and report["shm_leaked"] == []
    assert [n for n in os.listdir("/dev/shm") if run_id in n] == []


def test_an_object_left_by_cleanly_ended_processes_fails_the_run(relay_split) -> None:
    tool, run_id = _start(relay_split, *LONG, "--duration-ms", "3000")
    planted = f"wf_{run_id}_leaked_by_test"
    fd = os.open(f"/dev/shm/{planted}", os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    os.close(fd)
    stdout, stderr = tool.communicate(timeout=120)
    report = json.loads((relay_split / "run" / run_id / "report.json").read_text())
    assert all(p["exit_code"] >= 0 for p in report["processes"].values()), stdout
    assert report["shm_leaked"] == [planted] and report["leftover_shm_removed"] == [planted]
    assert report["ok"] is False and tool.returncode == 1
    assert "SHARED MEMORY LEAK" in stdout and planted in stdout
    assert not os.path.exists(f"/dev/shm/{planted}")        # still removed


def test_wf_test_fails_and_names_the_leak(relay_split) -> None:
    tool, run_id = _start(relay_split, "--strict", *LONG, "--duration-ms", "3000", command="test")
    planted = f"wf_{run_id}_leaked_by_test"
    os.close(os.open(f"/dev/shm/{planted}", os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600))
    stdout, stderr = tool.communicate(timeout=300)
    assert tool.returncode != 0, stdout
    assert "shared memory" in stdout and "LEAK" in stdout and planted in stdout, stdout
    assert not os.path.exists(f"/dev/shm/{planted}")


def test_a_killed_process_is_not_called_a_leak(relay_split) -> None:
    """SIGKILL to one process: its objects stay behind, wf removes them, and that is not a leak."""
    tool, run_id = _start(relay_split, *LONG, "--duration-ms", "4000")
    kids = subprocess.run(["pgrep", "-P", str(tool.pid)], capture_output=True, text=True).stdout.split()
    assert kids
    os.kill(int(kids[0]), signal.SIGKILL)
    stdout, _ = tool.communicate(timeout=120)
    report = json.loads((relay_split / "run" / run_id / "report.json").read_text())
    assert report["shm_leaked"] == [] and report["ok"] is False
    assert "SHARED MEMORY LEAK" not in stdout
    assert [n for n in os.listdir("/dev/shm") if run_id in n] == []
